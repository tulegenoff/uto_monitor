"""URL қалыпқа келтіру, техникалық сүзгі және қатедегі құпияларды жасыру."""
import html
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAMS = ("fbclid", "gclid", "yclid")
HOME_PATHS = ("", "/kk", "/ru", "/en")
MAX_ERROR_LEN = 220


def normalize_url(url: str) -> str:
    """Салыстыруға арналған URL: utm_/fbclid т.б. алынады, соңғы "/" және #фрагмент өшіріледі.

    sent_news.json кілттері осы функциядан шығады, сондықтан оны өзгертсеңіз, бұрын
    жіберілген жаңалықтар қайта жіберілуі мүмкін.
    """
    cleaned = html.unescape((url or "").strip())
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if not parsed.scheme:
        return cleaned
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        clean_path,
        parsed.params,
        urlencode(filtered_query),
        "",
    ))


def host_of(url: str) -> str:
    """Сайт атауы, "www." белгісінсіз: https://www.gov.kz/... -> gov.kz"""
    return urlparse(url).netloc.lower().removeprefix("www.")


def is_bad_url(url: str, stop_url_parts: list[str]) -> bool:
    """http(s) емес сілтемелер, басты беттер және stop_url_parts бөліктері бар сілтемелер."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return True
    path_low = (parsed.path or "/").lower().rstrip("/")
    # Басты бет: түбір жол және тілден басқа query параметрі жоқ. testcenter.kz-та жаңалықтар
    # "/?custom_news_section=..." түрінде, сондықтан query бар бет басты бет емес.
    query_keys = {k.lower() for k, _ in parse_qsl(parsed.query, keep_blank_values=True)} - {"lang"}
    if path_low in HOME_PATHS and not query_keys:
        return True
    full_low = url.lower()
    return any(part.lower() in full_low for part in stop_url_parts)


def sanitize_error(err: object) -> str:
    """Логқа шығатын қате мәтіні: API кілттері мен Telegram токені жасырылады."""
    msg = str(err or "")
    msg = re.sub(r"([?&]key=)[^&\s\"']+", r"\1***HIDDEN***", msg, flags=re.I)
    msg = re.sub(r"bot\d+:[\w-]+", "bot***HIDDEN***", msg)
    return msg[:MAX_ERROR_LEN]
