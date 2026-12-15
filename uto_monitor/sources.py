"""Дереккөздерден сілтеме іздеу (RSS/Atom не HTML бет) және мақаланы жүктеу."""
import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .config import HEADERS, MAX_HTML, MAX_LINKS_PER_SOURCE, TIMEOUT
from .dates import extract_date_from_soup, parse_date_string
from .html_parser import CHROME_TAGS, clean_ws, copy_soup, extract_title_from_soup, main_region, make_soup, soup_to_text
from .urls import host_of, is_bad_url, normalize_url, sanitize_error

ATOM = "{http://www.w3.org/2005/Atom}"
MIN_LINK_TITLE_LEN = 14  # бұдан қысқа сілтеме мәтіні — мәзір, "Толығырақ" т.б., мақала тақырыбы емес
CARD_SEARCH_LEVELS = 3  # сілтеменің тақырыбын іздегенде неше деңгей жоғары қараймыз
TAIL_SEARCH_FROM = 150  # "Читайте также" т.б. белгілер мақаланың осы таңбасынан кейін ғана ізделеді
MAIN_BODY_SHARE = 0.5  # блокта беттің жай мәтінінің жартысынан көбі болса — бұл мақала денесі
MIN_LINK_LIST_LEN = 30
LISTING_MIN_TEASERS = 4  # сілтемесі бар тақырыптар (h2-h4) осыдан көп болса — жаңалықтар тізімі

# class / id атауы осыларды қамтыса — бұл мақала емес: сайдбар, "Популярное", "Читайте также",
# бөлісу батырмалары, тегтер, пікірлер т.б.
SIDEBAR_ATTR_RE = re.compile(
    r"(?<![a-z])("
    r"related|popular|recommend\w*|read-?more|read-?also|also|similar|more-news|"
    r"sidebar|widget|banner|advert\w*|ads|promo|share|sharing|social|comments?|"
    r"subscribe|breadcrumbs?|tags|tag-list|menu|pagination|prev|next|navigation|"
    r"footer|header|editors?-?choice|top-news|most-read|trending|latest|last-news|news-list"
    r")(?![a-z])",
    re.I,
)
# Мақала соңындағы қосымша блоктардың басы — мәтін осы жерде кесіледі
ARTICLE_TAIL_MARKERS = [
    "читайте также", "предыдущая новость", "следующая новость", "похожие новости",
    "другие новости", "последние новости", "выбор редактора", "самое читаемое",
    "оқи отырыңыз", "ұқсас жаңалықтар", "соңғы жаңалықтар", "алдыңғы жаңалық",
    "келесі жаңалық", "тағы оқыңыз", "редактор таңдауы",
]
LISTING_BODY_CLASSES = ("archive", "blog", "search-results", "post-type-archive")


@dataclass
class Candidate:
    """Дереккөзден табылған, әлі жүктелмеген сілтеме."""
    url: str  # normalize_url арқылы қалыпқа келтірілген
    title: str
    source: str
    is_rss: bool = False
    rss_dt: datetime | None = None  # RSS жазбасындағы күн (бетте күн табылмаса қолданылады)
    rss_has_time: bool = False
    rss_desc: str = ""  # RSS сипаттамасы (бет мәтіні қысқа болса қолданылады)


class Article(NamedTuple):
    """Жүктелген мақала. Жүктеу сәтсіз болса: dt=None, text=""."""
    dt: datetime | None
    has_exact_time: bool
    title: str
    text: str  # мақаланың өз мәтіні; жаңалықтар тізімі беті болса — бос
    final_url: str


def _get(session: requests.Session, url: str) -> requests.Response:
    resp = session.get(url, timeout=TIMEOUT, allow_redirects=True, headers=HEADERS)
    resp.raise_for_status()
    return resp


# --- Мақала ---

def fetch_article(session: requests.Session, url: str, fallback_title: str = "") -> Article:
    try:
        resp = _get(session, url)
        raw_html = resp.text[:MAX_HTML]
        final_url = normalize_url(resp.url or url)
        soup = make_soup(raw_html)
        region = main_region(soup)
        found = extract_date_from_soup(soup, region)
        text = "" if _is_listing_page(soup, raw_html) else _article_text(region)
        title = extract_title_from_soup(soup, fallback=fallback_title)
        logging.debug("Күн: %s (%s, exact=%s) <- %s", found.dt, found.method, found.has_time, final_url[:70])
        return Article(found.dt, found.has_time, title, text, final_url)
    except Exception as e:
        logging.debug("Мақаланы алу қатесі %s: %s", url[:70], sanitize_error(e))
        return Article(None, False, fallback_title, "", url)


def _plain_len(el) -> tuple[int, int]:
    """(барлық мәтін ұзындығы, сілтемелерден тыс мәтін ұзындығы)"""
    total = len(el.get_text(" ", strip=True))
    return total, total - sum(len(a.get_text(" ", strip=True)) for a in el.find_all("a"))


def _article_text(region) -> str:
    """Мақаланың өз мәтіні: сайдбар, "Популярное", "Читайте также", жаңалықтар тізімі сияқты
    блоктар алынып тасталады (әйтпесе басқа жаңалықтардағы кілт сөздер ұсталады)."""
    region = copy_soup(region)
    for tag in region(CHROME_TAGS + ["form", "iframe"]):
        tag.decompose()
    _, body_plain_len = _plain_len(region)
    for el in region.find_all(["div", "section", "ul", "ol", "table"]):
        if el.decomposed:
            continue
        el_len, el_plain_len = _plain_len(el)
        if body_plain_len > 0 and el_plain_len >= MAIN_BODY_SHARE * body_plain_len:
            continue  # беттегі мәтіннің басым бөлігі осында — бұл мақала денесі, өшірмейміз
        attrs = " ".join(el.get("class") or []) + " " + str(el.get("id") or "")
        is_sidebar = SIDEBAR_ATTR_RE.search(attrs) is not None
        is_link_list = el_len >= MIN_LINK_LIST_LEN and (el_len - el_plain_len) >= MAIN_BODY_SHARE * el_len
        if is_sidebar or is_link_list:
            el.decompose()

    text = soup_to_text(region)
    low = text.lower()
    tail_positions = [pos for pos in (low.find(m, TAIL_SEARCH_FROM) for m in ARTICLE_TAIL_MARKERS) if pos != -1]
    return text[:min(tail_positions)].strip() if tail_positions else text


def _is_listing_page(soup: BeautifulSoup, raw_html: str) -> bool:
    """Жаңалықтар тізімі / рубрика / архив беті (жеке мақала емес) ме."""
    body_classes = [c.lower() for c in (soup.body.get("class") or [])] if soup.body else []
    # Мақала белгілері: og:type=article, JSON-LD NewsArticle, WordPress жеке жазбасы
    # ("single" / "postid-..."; testcenter.kz-та мақала бетінде "archive" класы да тұр).
    og_type = soup.find("meta", attrs={"property": "og:type"})
    is_article_page = (
        bool(og_type and (og_type.get("content") or "").strip().lower().startswith("article"))
        or re.search(r'"@type"\s*:\s*\[?\s*"(?:\w*Article|BlogPosting)"', raw_html) is not None
        or "single" in body_classes
        or any(c.startswith("postid-") for c in body_classes)
    )
    if is_article_page:
        return False
    if any(c in LISTING_BODY_CLASSES or c.startswith("page-id-") for c in body_classes):
        return True
    teaser_links = set()
    for heading in soup.find_all(["h2", "h3", "h4"]):
        if heading.find_parent(CHROME_TAGS) is not None:
            continue
        link = heading.find("a", href=True) or heading.find_parent("a", href=True)
        if link is not None:
            teaser_links.add(link["href"].strip())
    return len(teaser_links) >= LISTING_MIN_TEASERS


# --- Дереккөз беті ---

def discover_links(
    session: requests.Session, source_url: str, source_name: str, stop_url_parts: list[str],
) -> list[Candidate]:
    """Дереккөз бетінен (RSS/Atom немесе HTML) мақала сілтемелерін табады."""
    try:
        raw = _get(session, source_url).text[:MAX_HTML]
    except Exception as exc:
        logging.warning("Көзді жүктеу қатесі (%s): %s", source_name, sanitize_error(exc))
        return []

    head = raw.lstrip()[:300].lower()
    if head.startswith("<?xml") or "<rss" in head or "<feed" in head:
        try:
            return _parse_feed(raw, source_name)
        except Exception as exc:  # XML емес болып шықса — HTML ретінде оқимыз
            logging.debug("XML парсинг қатесі (%s): %s", source_name, sanitize_error(exc))
    return _parse_html_links(raw, source_url, source_name, stop_url_parts)


def _first(item, *tags):
    """Берілген тегтердің біріншісі (RSS және Atom атаулары үшін)."""
    for tag in tags:
        el = item.find(tag)
        if el is not None:
            return el
    return None


def _parse_feed(raw: str, source_name: str) -> list[Candidate]:
    root = ET.fromstring(raw)
    found = []
    for item in (root.findall(".//item") + root.findall(f".//{ATOM}entry"))[:MAX_LINKS_PER_SOURCE]:
        title_el = _first(item, "title", f"{ATOM}title")
        title = (title_el.text or "").strip() if title_el is not None else ""

        link_el = item.find("link")
        link_url = (link_el.text or link_el.attrib.get("href") or "").strip() if link_el is not None else ""
        if not link_url and (atom_link := item.find(f"{ATOM}link")) is not None:
            link_url = (atom_link.attrib.get("href") or "").strip()
        if not link_url:
            continue

        desc_el = item.find("description")
        desc = soup_to_text(make_soup(html.unescape(desc_el.text))) if desc_el is not None and desc_el.text else ""

        pub_el = _first(item, "pubDate", f"{ATOM}updated")
        pub_dt, pub_has_time = parse_date_string(pub_el.text) if pub_el is not None and pub_el.text else (None, False)

        found.append(Candidate(
            url=normalize_url(link_url), title=html.unescape(title) or link_url, source=source_name,
            is_rss=True, rss_dt=pub_dt, rss_has_time=pub_has_time, rss_desc=desc,
        ))
    return found


def _parse_html_links(raw: str, source_url: str, source_name: str, stop_url_parts: list[str]) -> list[Candidate]:
    soup = make_soup(raw)
    base_host = host_of(source_url)
    found, seen = [], set()
    for a in soup.find_all("a", href=True):
        if len(found) >= MAX_LINKS_PER_SOURCE:
            break
        href = html.unescape(a["href"].strip())
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        # Мәзір / тақырып / футер / сайдбардағы сілтемелер — мақала емес (бөлімдер, ақпараттық беттер)
        if a.find_parent(CHROME_TAGS) is not None:
            continue
        url = normalize_url(urljoin(source_url, href))
        # Дәл сол сайт: "gov.kz" көзінде "stat.gov.kz" сияқты бөтен сайттар өтпеуі керек
        if url in seen or (base_host and host_of(url) != base_host) or is_bad_url(url, stop_url_parts):
            continue
        title = _link_title(a)
        if len(title) < MIN_LINK_TITLE_LEN:
            continue
        seen.add(url)
        found.append(Candidate(url=url, title=title, source=source_name))
    return found


def _link_title(a) -> str:
    """Сілтеме мәтіні. Сурет немесе "Толығырақ →" сияқты қысқа сілтемеде — title атрибуты,
    суреттің alt мәтіні немесе карточканың тақырыбы (h1-h4) алынады."""
    text = clean_ws(a.get_text(" ", strip=True))
    if len(text) >= MIN_LINK_TITLE_LEN:
        return text
    img = a.find("img")
    for alt_text in (a.get("title"), img.get("alt") if img else None):
        if len(clean_ws(alt_text)) >= MIN_LINK_TITLE_LEN:
            return clean_ws(alt_text)
    parent = a.parent
    for _ in range(CARD_SEARCH_LEVELS):
        if parent is None:
            break
        heading = parent.find(["h1", "h2", "h3", "h4"])
        if heading is not None:
            h_text = clean_ws(heading.get_text(" ", strip=True))
            return h_text if len(h_text) >= MIN_LINK_TITLE_LEN else text
        parent = parent.parent
    return text
