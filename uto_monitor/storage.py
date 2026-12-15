"""Дедупликация және JSON файлдарға сақтау.

sent_news.json    — {url немесе мәтін ізі: {"sent": "YYYY-MM-DD", "pub": "YYYY-MM-DD HH:MM"}}
news_data.json    — жіберілген жаңалықтар тізімі (соңғы MAX_STORED_NEWS)
checked_urls.json — {url: "YYYY-MM-DD"}: тексерілген, бірақ жарамсыз сілтемелер
"""
import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .config import CHECKED_KEEP_DAYS, MAX_STORED_NEWS, SENT_KEEP_DAYS, TZ
from .urls import normalize_url


def _read_json(path: Path, expected_type: type):
    """Файлды оқиды; жоқ, бұзылған не күтілген түрде емес болса — бос мән."""
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return expected_type()
    return data if isinstance(data, expected_type) else expected_type()


def _write_json(path: Path, data, **dump_kwargs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, **dump_kwargs)


def _days_ago(days: int) -> str:
    return (datetime.now(TZ) - timedelta(days=days)).strftime("%Y-%m-%d")


def text_fingerprint(title: str, summary: str = "") -> str:
    """Тақырып пен қысқаша мазмұннан із: бір жаңалық әртүрлі сілтемемен келсе де ұсталады."""
    raw = f"{title or ''} {summary or ''}".lower()
    clean = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", raw, flags=re.U)).strip()
    return "t:" + hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16]


# --- sent_news.json ---

def load_sent_news(path: Path) -> dict:
    """SENT_KEEP_DAYS күннен ескі жазбалар алынып тасталады."""
    cutoff = _days_ago(SENT_KEEP_DAYS)
    data = _read_json(path, dict)
    return {k: v for k, v in data.items() if isinstance(v, dict) and str(v.get("sent", "")) >= cutoff}


def save_sent_news(path: Path, data: dict) -> None:
    _write_json(path, data, indent=2)


def is_already_sent(sent_data: dict, url: str, title: str = "", summary: str = "") -> bool:
    return normalize_url(url) in sent_data or text_fingerprint(title, summary) in sent_data


def mark_as_sent(sent_data: dict, url: str, published_at: str, title: str = "", summary: str = "") -> None:
    entry = {"sent": datetime.now(TZ).strftime("%Y-%m-%d"), "pub": published_at}
    if norm_url := normalize_url(url):
        sent_data[norm_url] = entry
    sent_data[text_fingerprint(title, summary)] = entry


# --- news_data.json ---

def load_news_data(path: Path) -> list[dict]:
    return [x for x in _read_json(path, list) if isinstance(x, dict)]


def save_news_data(path: Path, items: list[dict]) -> None:
    _write_json(path, items[-MAX_STORED_NEWS:], indent=2)


# --- checked_urls.json ---

def load_checked_urls(path: Path) -> dict:
    """CHECKED_KEEP_DAYS күннен ескі жазбалар алынып тасталады."""
    cutoff = _days_ago(CHECKED_KEEP_DAYS)
    return {u: d for u, d in _read_json(path, dict).items() if isinstance(d, str) and d >= cutoff}


def mark_checked(checked: dict, *urls: str) -> None:
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    for u in urls:
        if u:
            checked[normalize_url(u)] = today


def save_checked_urls(path: Path, checked: dict) -> None:
    _write_json(path, checked, indent=0, sort_keys=True)
