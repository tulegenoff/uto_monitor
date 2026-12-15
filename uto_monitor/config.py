"""Баптаулар және sources.json жүктеу."""
import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo


TZ = ZoneInfo("Asia/Almaty")
TIMEOUT = 7
MAX_HTML = 1_500_000
MAX_LINKS_PER_SOURCE = int(os.environ.get("MAX_LINKS_PER_SOURCE", "20"))
# Бір айналымда жіберілетін жаңа жаңалықтардың ең көп саны
MAX_ARTICLES_PER_RUN = int(os.environ.get("MAX_ARTICLES_PER_RUN", "30"))
MAX_DISCOVER_SECONDS = int(os.environ.get("MAX_DISCOVER_SECONDS", "90"))
MAX_RUN_SECONDS = int(os.environ.get("MAX_RUN_SECONDS", "300"))
# Бір уақытта жүктелетін сайттар саны (көздер мен мақалалар параллель жүктеледі)
MAX_WORKERS = max(1, int(os.environ.get("MAX_WORKERS", "10")))
MAX_STORED_NEWS = int(os.environ.get("MAX_STORED_NEWS", "500"))
# Мақала мәтінінің ең аз ұзындығы; RSS жазбасында (тек қысқа сипаттама болуы мүмкін) — RSS_MIN_TEXT_LEN
MIN_CLEAN_TEXT_LEN = int(os.environ.get("MIN_CLEAN_TEXT_LEN", "120"))
RSS_MIN_TEXT_LEN = 45
BASE_DIR = Path(__file__).resolve().parent.parent  # репозиторий түбірі (uto_monitor/ ішінен бір деңгей жоғары)
SOURCES_FILE = Path(os.environ.get("SOURCES_FILE", str(BASE_DIR / "sources.json")))
SENT_NEWS_FILE = Path(os.environ.get("SENT_NEWS_FILE", str(BASE_DIR / "sent_news.json")))
NEWS_DATA_FILE = Path(os.environ.get("NEWS_DATA_FILE", str(BASE_DIR / "news_data.json")))
# Тексерілген, бірақ жарамсыз болған сілтемелер (ескі, күнсіз, тақырыпқа сай емес) — келесі
# айналымдарда қайта жүктелмейді. CHECKED_KEEP_DAYS күннен кейін тізімнен өшіріледі.
CHECKED_URLS_FILE = Path(os.environ.get("CHECKED_URLS_FILE", str(BASE_DIR / "checked_urls.json")))
CHECKED_KEEP_DAYS = int(os.environ.get("CHECKED_KEEP_DAYS", "7"))
# Жіберілген жаңалықтар тізімі (қайталамау үшін) осынша күн сақталады
SENT_KEEP_DAYS = int(os.environ.get("SENT_KEEP_DAYS", "90"))
TELEGRAM_BOT_TOKEN = re.sub(r"\s+", "", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
TELEGRAM_CHAT_ID = re.sub(r"\s+", "", os.environ.get("TELEGRAM_CHAT_ID", ""))
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}
DEFAULT_SOURCES = [
    {"name": "Google News: ҰБТ / ҰТО (KK)", "query": "(ҰТО OR \"Ұлттық тестілеу\" OR ҰБТ OR \"Қазтест\") when:2d", "lang": "kk", "type": "google_rss"},
    {"name": "Google News: ЕНТ / НЦТ (RU)", "query": "(НЦТ OR \"Национальный центр тестирования\" OR ЕНТ OR \"Казтест\") when:2d", "lang": "ru", "type": "google_rss"},
    {"name": "ҰТО (testcenter.kz)", "url": "https://testcenter.kz/", "type": "html"},
    {"name": "ҒЖБМ (KK)", "url": "https://www.gov.kz/memleket/entities/sci/press/news?lang=kk", "type": "html"},
    {"name": "ҒЖБМ (RU)", "url": "https://www.gov.kz/memleket/entities/sci/press/news?lang=ru", "type": "html"},
]
DEFAULT_STOP_URL_PARTS = [
    "/auth", "/login", "/cabinet", "/profile", "/policy", "/privacy", "/terms",
    "/contacts", "/accessibility", "/about", "/catalog/", "/tag/", "/tags/",
    "/author/", "/authors/", "/search", "/category/", "/rubric/", "/video/",
    "/photo/", "/history-of-kazakhstan/", "/history/", "special.zakon.kz",
    "/how_", "youtube.com/watch", "youtu.be/", ".pdf", ".doc", ".docx",
    ".xls", ".xlsx", ".jpg", ".png", ".zip",
]


def google_news_rss(query: str, lang: str = "kk") -> str:
    q = quote_plus(query.strip())
    lang = "ru" if lang == "ru" else "kk"
    return f"https://news.google.com/rss/search?q={q}&hl={lang}&gl=KZ&ceid=KZ:{lang}"


def load_monitor_config(path: Path) -> tuple[list[dict], list[str]]:
    """sources.json оқиды. Қайтарады: (дереккөздер, stop_url_parts).

    Әр дереккөз {"name", "url", "type"} түрінде; google_rss сұраулары RSS сілтемесіне
    айналдырылады. Файл жоқ не қате болса, DEFAULT_* мәндері қолданылады.
    """
    sources, stop_url_parts = DEFAULT_SOURCES, DEFAULT_STOP_URL_PARTS
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                if isinstance(loaded.get("sources"), list) and loaded["sources"]:
                    sources = loaded["sources"]
                if isinstance(loaded.get("stop_url_parts"), list) and loaded["stop_url_parts"]:
                    stop_url_parts = loaded["stop_url_parts"]
        except Exception as exc:
            logging.warning("sources.json оқу қатесі (%s), әдепкі баптаулар қолданылады.", exc)

    resolved = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        src_type = str(src.get("type") or "html").strip().lower()
        name = str(src.get("name") or "Дереккөз").strip()
        if src_type == "google_rss" and src.get("query"):
            url = google_news_rss(str(src["query"]), str(src.get("lang") or "kk"))
            resolved.append({"name": name, "url": url, "type": "rss"})
        elif src.get("url"):
            resolved.append({"name": name, "url": str(src["url"]).strip(), "type": src_type})

    resolved.sort(key=lambda s: s["type"] != "rss")  # RSS көздері бірінші
    return resolved, list(stop_url_parts)
