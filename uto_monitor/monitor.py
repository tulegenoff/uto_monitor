"""Негізгі мониторинг циклі.

Бір айналым:
  1. discover  — барлық дереккөздерден сілтемелер жинау (параллель);
  2. prefilter — жүктемей-ақ сүзу: қайталанатын, жарамсыз, бұрын жіберілген / тексерілген;
  3. check     — мақаланы жүктеп тексеру: күні, аралығы, қоқыс па, ҰТО кілт сөзі бар ма;
  4. send      — Telegram-ға жіберу; сәтті жіберілгені ғана "жіберілді" деп сақталады;
  5. save      — JSON файлдарды жаңарту.
"""
import logging
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout, wait
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import requests
from requests.adapters import HTTPAdapter

from .config import (
    CHECKED_URLS_FILE, MAX_ARTICLES_PER_RUN, MAX_DISCOVER_SECONDS, MAX_RUN_SECONDS, MAX_WORKERS,
    MIN_CLEAN_TEXT_LEN, NEWS_DATA_FILE, RSS_MIN_TEXT_LEN, SENT_NEWS_FILE, SOURCES_FILE, TZ,
    load_monitor_config,
)
from .dates import in_range, is_too_old, normalize_dt
from .filters import is_basic_junk, rule_based_filter
from .sources import Article, Candidate, discover_links, fetch_article
from .storage import (
    is_already_sent, load_checked_urls, load_news_data, load_sent_news, mark_as_sent, mark_checked,
    save_checked_urls, save_news_data, save_sent_news,
)
from .telegram import send_telegram_alert
from .urls import host_of, is_bad_url


@dataclass
class RunContext:
    """Бір айналымның баптаулары мен күйі."""
    since: datetime
    until: datetime
    keyword: str  # қосымша --keyword сүзгісі (кіші әріппен)
    site: str  # --site сүзгісі (кіші әріппен)
    stop_url_parts: list[str]
    sent: dict  # sent_news.json
    checked: dict  # checked_urls.json; --date / --keyword іздеуінде бос және сақталмайды
    stats: Counter = field(default_factory=Counter)


def run_monitor(hours: int = 24, date_str: str = "", keyword: str = "", site: str = "") -> None:
    start = time.monotonic()
    sources, stop_url_parts = load_monitor_config(SOURCES_FILE)
    since, until = _compute_time_window(hours, date_str)
    keyword, site = keyword.strip().lower(), site.strip().lower()
    logging.info(
        "Іздеу басталды: аралық=%s .. %s, discover_sec=%d, max_sec=%d, keyword=%r, site=%r",
        since.strftime("%Y-%m-%d %H:%M"), until.strftime("%Y-%m-%d %H:%M"),
        MAX_DISCOVER_SECONDS, MAX_RUN_SECONDS, keyword, site,
    )

    # Тексерілген сілтемелер кэші тек кәдімгі (сағаттық) іздеуде қолданылады: --date немесе
    # --keyword арқылы іздегенде бұрын өткізілген мақалалар да қайта тексерілуі керек.
    use_checked = not date_str and not keyword
    ctx = RunContext(
        since=since, until=until, keyword=keyword, site=site, stop_url_parts=stop_url_parts,
        sent=load_sent_news(SENT_NEWS_FILE),
        checked=load_checked_urls(CHECKED_URLS_FILE) if use_checked else {},
    )
    checked_before = len(ctx.checked)
    new_records = []
    timed_out = False

    session = _make_session()
    pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)
    try:
        candidates = _discover(pool, session, sources, ctx, start)
        to_fetch = _prefilter(candidates, ctx)
        logging.info("Жүктелетін мақала саны: %d", len(to_fetch))

        # Мақалалар параллель жүктеледі, нәтижелер көздердің ретімен өңделеді
        futures = [(cand, pool.submit(fetch_article, session, cand.url, cand.title or cand.url)) for cand in to_fetch]
        for cand, fut in futures:
            if len(new_records) >= MAX_ARTICLES_PER_RUN:
                logging.info("Бір айналым лимитіне (%d) жетті.", MAX_ARTICLES_PER_RUN)
                break
            try:
                article = fut.result(timeout=max(0.0, start + MAX_RUN_SECONDS - time.monotonic()))
            except FutureTimeout:
                timed_out = True
                logging.info("Жалпы уақыт шектеуіне (%d сек) жетті — іздеу қауіпсіз аяқталады.", MAX_RUN_SECONDS)
                break
            except Exception as exc:
                logging.debug("Мақаланы жүктеу қатесі (%s): %s", cand.url[:70], exc)
                continue

            record = _check_article(cand, article, ctx)
            if record is None:
                continue
            if is_already_sent(ctx.sent, record["url"], title=record["title"], summary=record["summary"]):
                ctx.stats["already_sent"] += 1
                continue
            # Тек сәтті жіберілгені "жіберілді" деп белгіленеді: қате болса, келесі айналымда қайталанады.
            if not send_telegram_alert(record):
                ctx.stats["tg_failed"] += 1
                continue
            ctx.stats["tg_sent"] += 1
            new_records.append(record)
            for url in dict.fromkeys((record["url"], cand.url)):
                mark_as_sent(ctx.sent, url, record["published_at"], title=record["title"], summary=record["summary"])
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        session.close()

    _save(new_records, ctx, use_checked, checked_before)
    s = ctx.stats
    logging.info(
        "Аяқталды (%.1f сек, timeout=%s). Жаңа=%d | TG=%d | TG_failed=%d | already_sent=%d | checked_before=%d"
        " | no_date=%d | out_of_range=%d | bad_url=%d | junk=%d | rule_filtered=%d",
        time.monotonic() - start, timed_out, len(new_records), s["tg_sent"], s["tg_failed"], s["already_sent"],
        s["checked_before"], s["no_date"], s["out_of_range"], s["bad_url"], s["junk"], s["rule_filtered"],
    )


def _make_session() -> requests.Session:
    """Ағындар арасында ортақ сессия: байланыс пулы MAX_WORKERS-ке сай үлкейтілген."""
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=MAX_WORKERS * 4, pool_maxsize=MAX_WORKERS)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def _compute_time_window(hours: int, date_str: str) -> tuple[datetime, datetime]:
    """--date берілсе — сол күн толығымен, әйтпесе соңғы `hours` сағат."""
    if date_str:
        try:
            day = datetime.strptime(date_str.strip(), "%Y-%m-%d").replace(tzinfo=TZ)
            return day, day.replace(hour=23, minute=59, second=59)
        except ValueError:
            logging.warning("Қате --date форматы (%r), әдепкі 24 сағат қолданылады.", date_str)
    now = datetime.now(TZ)
    return now - timedelta(hours=hours if hours > 0 else 24), now


def _discover(pool, session, sources: list[dict], ctx: RunContext, start: float) -> list[Candidate]:
    """Барлық көздерден сілтемелерді параллель жинайды (MAX_DISCOVER_SECONDS ішінде)."""
    # --site берілсе, тек сол сайттың көздері (RSS көздері қалады: оларда әртүрлі сайттар бар)
    active = [s for s in sources if not ctx.site or s["type"] == "rss" or ctx.site in s["url"].lower()]
    futures = [pool.submit(discover_links, session, s["url"], s["name"], ctx.stop_url_parts) for s in active]
    _, not_done = wait(futures, timeout=max(0.0, start + MAX_DISCOVER_SECONDS - time.monotonic()))
    if not_done:
        logging.warning(
            "Көздерді жинау уақыты (%d сек) аяқталды — %d/%d көз үлгермеді.",
            MAX_DISCOVER_SECONDS, len(not_done), len(active),
        )
        for fut in not_done:
            fut.cancel()

    candidates = []
    for fut in futures:  # көздердің ретін сақтаймыз
        if fut.done() and not fut.cancelled() and fut.exception() is None:
            candidates.extend(fut.result())
    logging.info(
        "Көздерден табылған бастапқы сілтеме саны: %d (%d көз, %.1f сек)",
        len(candidates), len(active) - len(not_done), time.monotonic() - start,
    )
    return candidates


def _prefilter(candidates: list[Candidate], ctx: RunContext) -> list[Candidate]:
    """Жүктемей-ақ сүзу: қайталанатын, жарамсыз, бұрын жіберілген не тексерілген сілтемелер."""
    to_fetch, seen = [], set()
    for cand in candidates:
        if cand.url in seen:
            continue
        seen.add(cand.url)
        if is_bad_url(cand.url, ctx.stop_url_parts):
            ctx.stats["bad_url"] += 1
        elif is_already_sent(ctx.sent, cand.url, title=cand.title):
            ctx.stats["already_sent"] += 1
        elif cand.url in ctx.checked:
            ctx.stats["checked_before"] += 1
        else:
            to_fetch.append(cand)
    return to_fetch


def _check_article(cand: Candidate, article: Article, ctx: RunContext) -> dict | None:
    """Жүктелген мақаланы тексереді. Жарамды болса — жіберуге дайын жазба, әйтпесе None.

    Жарамсыз мақала checked тізіміне қосылады (келесі айналымда қайта жүктелмеуі үшін),
    бірақ жүктеу сәтсіз болса не мақала әлі аралыққа кіруі мүмкін болса — қосылмайды.
    """
    final_url = article.final_url
    if ctx.site and ctx.site not in final_url.lower() and ctx.site not in cand.url.lower():
        return None

    dt, has_time = article.dt, article.has_exact_time
    if dt is None and cand.rss_dt is not None:
        dt, has_time = normalize_dt(cand.rss_dt), cand.rss_has_time
    if dt is None:
        ctx.stats["no_date"] += 1
        if article.text:  # бет жүктелді, бірақ күні жоқ
            mark_checked(ctx.checked, cand.url, final_url)
        logging.debug("Күні анықталмады, өткізілді: %s", final_url[:70])
        return None
    if not in_range(dt, ctx.since, ctx.until, has_time):
        ctx.stats["out_of_range"] += 1
        if is_too_old(dt, ctx.since, has_time):
            mark_checked(ctx.checked, cand.url, final_url)
        return None

    # Google News сілтемесі мақаланың өзіне емес, Google бетіне апарады ("Google News"
    # тақырыбы, бөтен мәтін) — мұндайда RSS тақырыбы мен сипаттамасын қолданамыз.
    is_google_page = host_of(final_url) == "news.google.com"
    text = article.text
    if (len(text) < MIN_CLEAN_TEXT_LEN or is_google_page) and cand.rss_desc:
        text = cand.rss_desc
    if is_google_page and cand.title:
        title = cand.title
    else:
        title = article.title or cand.title or final_url

    is_junk, junk_reason = is_basic_junk(title, text, RSS_MIN_TEXT_LEN if cand.is_rss else MIN_CLEAN_TEXT_LEN)
    if is_junk:
        ctx.stats["junk"] += 1
        logging.debug("Қоқыс сүзгісі (%s): %s", junk_reason, title[:60])
        if text:
            mark_checked(ctx.checked, cand.url, final_url)
        return None

    is_relevant, reason, info = rule_based_filter(title, text, extra_kw=ctx.keyword)
    if not is_relevant:
        ctx.stats["rule_filtered"] += 1
        logging.debug("Ереже сүзгісі өткізбеді (%s): %s", reason, title[:60])
        mark_checked(ctx.checked, cand.url, final_url)
        return None

    return {
        "title": title,
        "source": cand.source or host_of(final_url),
        "url": final_url,
        "published_at": normalize_dt(dt).strftime("%Y-%m-%d %H:%M"),
        "language": info["language"],
        "summary": info["summary"],
    }


def _save(new_records: list[dict], ctx: RunContext, use_checked: bool, checked_before: int) -> None:
    if new_records:
        save_news_data(NEWS_DATA_FILE, load_news_data(NEWS_DATA_FILE) + new_records)
    if new_records or not SENT_NEWS_FILE.exists():
        save_sent_news(SENT_NEWS_FILE, ctx.sent)
    if use_checked and (len(ctx.checked) != checked_before or not CHECKED_URLS_FILE.exists()):
        save_checked_urls(CHECKED_URLS_FILE, ctx.checked)
