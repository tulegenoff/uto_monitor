"""Жарияланған күнді табу: мета-тегтер, JSON-LD, <time> тегі, мақала мәтіні."""
import json
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import NamedTuple

from bs4 import BeautifulSoup

from .config import TZ
from .html_parser import copy_soup, main_region, soup_to_text

ALL_MONTHS = {
    "қаңтар": 1, "қаңтардың": 1, "қаңтарда": 1, "қаң": 1,
    "ақпан": 2, "ақпанның": 2, "ақпанда": 2, "ақп": 2,
    "наурыз": 3, "наурыздың": 3, "наурызда": 3, "нау": 3, "наур": 3,
    "сәуір": 4, "сәуірдің": 4, "сәуірде": 4, "сәу": 4,
    "мамыр": 5, "мамырдың": 5, "мамырда": 5, "мам": 5,
    "маусым": 6, "маусымның": 6, "маусымда": 6, "маус": 6,
    "шілде": 7, "шілденің": 7, "шілдеде": 7, "шіл": 7,
    "тамыз": 8, "тамыздың": 8, "тамызда": 8, "там": 8,
    "қыркүйек": 9, "қыркүйектің": 9, "қыркүйекте": 9, "қыр": 9, "қырк": 9,
    "қазан": 10, "қазанның": 10, "қазанда": 10, "қаз": 10,
    "қараша": 11, "қарашаның": 11, "қарашада": 11, "қар": 11, "қарш": 11,
    "желтоқсан": 12, "желтоқсанның": 12, "желтоқсанда": 12, "жел": 12, "желт": 12,
    "январь": 1, "января": 1, "янв": 1,
    "февраль": 2, "февраля": 2, "фев": 2,
    "март": 3, "марта": 3, "мар": 3,
    "апрель": 4, "апреля": 4, "апр": 4,
    "май": 5, "мая": 5,
    "июнь": 6, "июня": 6, "июн": 6,
    "июль": 7, "июля": 7, "июл": 7,
    "август": 8, "августа": 8, "авг": 8,
    "сентябрь": 9, "сентября": 9, "сен": 9, "сент": 9,
    "октябрь": 10, "октября": 10, "окт": 10,
    "ноябрь": 11, "ноября": 11, "ноя": 11, "нояб": 11,
    "декабрь": 12, "декабря": 12, "дек": 12,
}
# Күн мета-тегтері, басымдық ретімен: алдымен ЖАРИЯЛАНУ күні, өзгертілген күн — ең соңында.
# (inform.kz сияқты сайттарда og:updated_time бірінші тұрады, сондықтан бүгін түзетілген ескі
# мақала "жаңа" болып кететін.)
META_KEYS_BY_PRIORITY = (
    "article:published_time", "og:article:published_time", "datepublished", "pubdate",
    "publishdate", "dc.date.issued", "dcterms.created", "date", "dc.date", "dcterms.date",
    "article:modified_time", "og:updated_time",
)
DATE_JSON_KEYS = {"datepublished", "datecreated", "uploaddate"}
# Мәтіннен күн тек мақала басынан ізделеді: беттің төменгі жағындағы сайдбар / басқа
# жаңалықтардың күндері мақала күні болып кетпеуі үшін.
TEXT_DATE_SEARCH_LEN = 1500
MIN_VALID_YEAR = 2000

_LETTER = "[а-яёәіңғүұқөһa-z]"
# Толық ай атауына жалғау жалғана береді ("наурызында"), ал қысқартулар (мам, там, мар, қаз...)
# тек жеке сөз болса ғана ай деп саналады: әйтпесе "5 мамандық" 5 мамыр, "3 марафон" 3 наурыз болып кететін.
_LONG_MONTHS = sorted((m for m in ALL_MONTHS if len(m) > 4), key=len, reverse=True)
_SHORT_MONTHS = sorted((m for m in ALL_MONTHS if len(m) <= 4), key=len, reverse=True)
MONTHS_PATTERN = (
    "|".join(map(re.escape, _LONG_MONTHS))
    + f"|(?:{'|'.join(map(re.escape, _SHORT_MONTHS))})(?!{_LETTER})"
)
YEAR_SUFFIX_RE = r"(?:\s*(?:ж\.?|жыл(?:ғы)?|г\.?|год(?:а)?))?"
LABEL_WORDS_DATE_RE = re.compile(
    rf"(?:Жарияланды|Опубликовано)[\s:–—-]*(\d{{1,2}})\s+({MONTHS_PATTERN})(?:,?\s*(\d{{2,4}})(?!:))?{YEAR_SUFFIX_RE}",
    re.I,
)
LABEL_NUM_DATE_RE = re.compile(
    r"(?:Жарияланды|Опубликовано)[\s:–—-]*(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})",
    re.I,
)
DMY_WORDS_DATE_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}})\s+({MONTHS_PATTERN})(?:,?\s*(\d{{2,4}})(?!:))?{YEAR_SUFFIX_RE}(?!\d)",
    re.I,
)
YMD_WORDS_DATE_RE = re.compile(
    rf"(?<!\d)(\d{{4}})(?:\s*(?:жылғы|год(?:а)?))?\s+({MONTHS_PATTERN})\s+(\d{{1,2}})(?!\d)",
    re.I,
)
NUM_DATE_YMD = re.compile(r"(?<!\d)(20\d{2})[./-](\d{1,2})[./-](\d{1,2})(?!\d)")
NUM_DATE_DMY = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?!\d)")


class FoundDate(NamedTuple):
    dt: datetime | None
    method: str  # күн қайдан табылды (логқа арналған)
    has_time: bool  # нақты уақыты бар ма, әлде тек күні ме


def normalize_dt(dt: datetime | None) -> datetime | None:
    """Алматы уақытына келтіреді; уақыт белдеуі жоқ болса, Алматы деп есептеледі."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def in_range(dt, since, until, has_exact_time: bool) -> bool:
    """Күн [since, until] аралығында ма. Уақыты белгісіз болса, тек күндер салыстырылады."""
    dt, since, until = normalize_dt(dt), normalize_dt(since), normalize_dt(until)
    if dt is None or since is None or until is None:
        return False
    if not has_exact_time:
        return since.date() <= dt.date() <= until.date()
    return since <= dt <= until


def is_too_old(dt, since, has_exact_time: bool) -> bool:
    """Күн аралықтан ерте ме (болашақ күн "тым ескі" емес)."""
    dt, since = normalize_dt(dt), normalize_dt(since)
    if dt is None or since is None:
        return False
    return dt < since if has_exact_time else dt.date() < since.date()


def _valid(dt: datetime | None) -> datetime | None:
    """Ақылға қонымсыз күндерді (2000 жылдан бұрын не ертеңнен кейін) тастайды."""
    dt = normalize_dt(dt)
    if dt is None or dt.year < MIN_VALID_YEAR:
        return None
    if dt > datetime.now(TZ) + timedelta(days=1):
        return None
    return dt


def _build_date(day, month, year=None) -> datetime | None:
    """Күн/ай/жылдан күн жасайды (уақыты белгісіз — 12:00). Жыл жоқ болса — биылғы,
    екі таңбалы болса — 20xx. Бүгінгі күн қазіргі сәттен кейін болмайды."""
    try:
        if year is None or str(year).strip() == "":
            y = datetime.now(TZ).year
        else:
            y = int(year)
            y = 2000 + y if y < 100 else y
        dt = datetime(y, int(month), int(day), 12, 0, tzinfo=TZ)
    except ValueError:
        return None
    now = datetime.now(TZ)
    if dt.date() == now.date():
        dt = min(dt, now)
    return _valid(dt)


def _dmy_date(m: re.Match) -> datetime | None:
    """NUM_DATE_DMY сәйкестігінен күн: әдетте күн.ай.жыл; екінші сан 12-ден үлкен болса — ай.күн.жыл."""
    p1, p2, p3 = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return _build_date(p2, p1, p3) if p2 > 12 else _build_date(p1, p2, p3)


def _ymd_date(m: re.Match) -> datetime | None:
    return _build_date(m.group(3), m.group(2), m.group(1))


def _words_date(day, month_word, year=None) -> datetime | None:
    month = ALL_MONTHS.get((month_word or "").lower())
    return _build_date(day, month, year) if month else None


def parse_numeric_date_str(raw: str) -> datetime | None:
    """"2026-12-14", "14.12.2026", "12/14/26" сияқты сандық күн."""
    if not raw or not isinstance(raw, str):
        return None
    m = NUM_DATE_YMD.search(raw)
    if m and (dt := _ymd_date(m)):
        return dt
    m = NUM_DATE_DMY.search(raw)
    return _dmy_date(m) if m else None


def parse_date_string(raw: str) -> tuple[datetime | None, bool]:
    """Мета-тег / RSS / <time> мәніндегі күн: ISO 8601, RFC 2822 немесе сандық күн.
    Қайтарады: (күн, нақты уақыты бар ма)."""
    cleaned = (raw or "").strip() if isinstance(raw, str) else ""
    if not cleaned:
        return None, False

    iso_candidate = cleaned.replace("Z", "+00:00")
    iso_candidate = re.sub(r"([+-]\d{2}):?(\d{2})$", r"\1:\2", iso_candidate)
    try:
        has_time = re.search(r"\d{1,2}:\d{2}", cleaned) is not None
        return _valid(datetime.fromisoformat(iso_candidate)), has_time
    except ValueError:
        pass
    try:
        return _valid(parsedate_to_datetime(cleaned)), True
    except Exception:
        pass
    return parse_numeric_date_str(cleaned), False


def _find_jsonld_date(node) -> tuple[datetime | None, bool]:
    """JSON-LD ішінен datePublished т.б. кілттерді рекурсивті іздейді."""
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(k, str) and k.lower() in DATE_JSON_KEYS and isinstance(v, str):
                dt, has_t = parse_date_string(v)
                if dt:
                    return dt, has_t
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return None, False
    for child in children:
        dt, has_t = _find_jsonld_date(child)
        if dt:
            return dt, has_t
    return None, False


# Мәтіннен күн іздеу тәсілдері, сенімділік ретімен: (атауы, regex, сәйкестіктен күн жасау)
_TEXT_PATTERNS = (
    ("label-dmy-words", LABEL_WORDS_DATE_RE, lambda m: _words_date(m.group(1), m.group(2), m.group(3))),
    ("label-numeric", LABEL_NUM_DATE_RE,
     lambda m: parse_numeric_date_str(f"{m.group(1)}.{m.group(2)}.{m.group(3)}")),
    ("text-ymd-words", YMD_WORDS_DATE_RE, lambda m: _words_date(m.group(3), m.group(2), m.group(1))),
    ("text-dmy-words", DMY_WORDS_DATE_RE, lambda m: _words_date(m.group(1), m.group(2), m.group(3))),
    ("numeric-ymd", NUM_DATE_YMD, _ymd_date),
    ("numeric-dmy", NUM_DATE_DMY, _dmy_date),
)


def extract_date_from_text(text: str) -> tuple[datetime | None, str]:
    """Еркін мәтіндегі бірінші жарамды күн. Қайтарады: (күн, тәсіл атауы)."""
    for method, regex, to_date in _TEXT_PATTERNS:
        for m in regex.finditer(text or ""):
            dt = to_date(m)
            if dt:
                return dt, method
    return None, ""


def _meta_date(soup: BeautifulSoup) -> FoundDate | None:
    found = {}
    for meta in soup.find_all("meta"):
        key = (meta.get("property") or meta.get("name") or meta.get("itemprop") or "").strip().lower()
        content = (meta.get("content") or "").strip()
        if key in META_KEYS_BY_PRIORITY and content and key not in found:
            dt, has_t = parse_date_string(content)
            if dt:
                found[key] = (dt, has_t)
    if not found:
        return None
    key = min(found, key=META_KEYS_BY_PRIORITY.index)
    return FoundDate(found[key][0], f"meta:{key}", found[key][1])


def _jsonld_date(soup: BeautifulSoup) -> FoundDate | None:
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            dt, has_t = _find_jsonld_date(json.loads(script.string or script.get_text() or ""))
        except Exception:
            continue
        if dt:
            return FoundDate(dt, "json-ld", has_t)
    return None


def _time_tag_date(region) -> FoundDate | None:
    for time_el in region.find_all("time"):
        raw = time_el.get("datetime") or time_el.get_text(" ", strip=True)
        dt, has_t = parse_date_string(raw)
        if dt:
            return FoundDate(dt, "time-tag", has_t)
        dt, method = extract_date_from_text(raw)
        if dt:
            return FoundDate(dt, f"time-text:{method}", False)
    return None


def extract_date_from_soup(soup: BeautifulSoup, region=None) -> FoundDate:
    """Беттің жарияланған күні. Ретімен: мета-тегтер, JSON-LD, <time> тегі, мақала басының мәтіні.

    region — мақала бөлігі (main_region нәтижесі); берілмесе, осында есептеледі.
    """
    if region is None:
        region = main_region(soup)
    found = _meta_date(soup) or _jsonld_date(soup) or _time_tag_date(region)
    if found:
        return found
    dt, method = extract_date_from_text(soup_to_text(copy_soup(region))[:TEXT_DATE_SEARCH_LEN])
    if dt:
        return FoundDate(dt, f"region:{method}", False)
    return FoundDate(None, "not-found", False)
