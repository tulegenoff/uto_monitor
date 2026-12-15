"""Техникалық сүзгі және кілт сөз сүзгісі (ИИ-сіз)."""
import re

from .config import MIN_CLEAN_TEXT_LEN
from .html_parser import clean_ws
from .keywords import KEYWORDS

MIN_TITLE_LEN = 10
PLACEHOLDER_TOKENS = ("жүктелуде", "загрузка", "loading", "enable javascript")
PLACEHOLDER_MAX_LEN = 180  # "Жүктелуде..." деп басталатын қысқа бет — мазмұны JavaScript-пен жүктеледі
KEYWORD_SEARCH_LEN = 600  # кілт сөздер тақырып пен мақаланың осы басынан ізделеді
SUMMARY_SENTENCES = 2
SUMMARY_MAX_LEN = 320
TITLE_SUMMARY_MAX_LEN = 260
_WORD_CHAR = "[а-яәіңғүұқөһa-z0-9_]"


def is_basic_junk(title: str, text: str, min_text_len: int = MIN_CLEAN_TEXT_LEN) -> tuple[bool, str]:
    """Техникалық қоқыс па: тым қысқа тақырып, жүктелмеген бет, тым қысқа мәтін. Қайтарады: (қоқыс па, себебі)."""
    t_clean = (title or "").strip()
    body_low = (text or "").strip().lower()

    if len(t_clean) < MIN_TITLE_LEN:
        return True, "Тақырып тым қысқа"

    cleaned_body = re.sub(r"[\s…\.]+", " ", body_low).strip()
    if len(cleaned_body) < PLACEHOLDER_MAX_LEN and cleaned_body.startswith(PLACEHOLDER_TOKENS):
        return True, "Бет мазмұны жүктелмеген"

    if len(cleaned_body) < min_text_len:
        return True, f"Мәтін тым қысқа ({len(cleaned_body)} таңба)"

    return False, ""


def _contains_phrase(low_text: str, phrase: str) -> bool:
    """Сөз тіркесі мәтінде бар ма (low_text кіші әріппен берілуі керек)."""
    p = phrase.lower().strip()
    if not p:
        return False
    # Қысқа сөздер (ұто, ұбт, ент, нцт) тек толық сөз ретінде ізделеді.
    if len(p) <= 4:
        return re.search(rf"(?<!{_WORD_CHAR}){re.escape(p)}(?!{_WORD_CHAR})", low_text) is not None
    # Ұзын сөздер сөз басынан ізделеді: "акция" "редакция" ішінде табылмайды, ал "акциялар" табылады.
    return re.search(rf"(?<!{_WORD_CHAR}){re.escape(p)}", low_text) is not None


def _heuristic_lang(text: str) -> str:
    if any(ch in "әіңғүұқөһӘІҢҒҮҰҚӨҺ" for ch in text):
        return "kk"
    if re.search(r"[а-яА-ЯёЁ]", text):
        return "ru"
    return "other"


def _build_summary(title: str, text: str) -> str:
    """Мәтіннің алғашқы екі сөйлемі (мәтін жоқ болса — тақырып)."""
    clean = clean_ws(text)
    if not clean:
        return (title or "").strip()[:TITLE_SUMMARY_MAX_LEN]
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    summary = " ".join(sentences[:SUMMARY_SENTENCES]).strip()
    return (summary or clean)[:SUMMARY_MAX_LEN]


def rule_based_filter(title: str, text: str, extra_kw: str = "") -> tuple[bool, str, dict]:
    """ҰТО-ға қатысты ма. Қайтарады: (өтті ме, себебі, {"summary", "language"})."""
    combined = f"{title or ''} {text or ''}".strip()
    low_combined = combined.lower()
    detected_lang = _heuristic_lang(combined)
    info = {"summary": _build_summary(title, text), "language": detected_lang}
    # Кілт сөздер тек тақырып пен мақала басынан ізделеді:
    # беттің төменгі жағында басқа жаңалықтардың тақырыптары кездесуі мүмкін.
    low_head = f"{title or ''} {(text or '')[:KEYWORD_SEARCH_LEN]}".lower()

    # 1. ҰТО негізгі кілт сөздерін тексеру
    matched_kw = [kw for kw in KEYWORDS if _contains_phrase(low_head, kw)]
    if not matched_kw:
        return False, "no_uto_keyword", info

    # 2. Қосымша --keyword сүзгісі (берілсе)
    if extra_kw and not _contains_phrase(low_combined, extra_kw):
        return False, f"extra_keyword_mismatch:{extra_kw}", info

    return True, f"matched:{','.join(matched_kw[:3])}", info
