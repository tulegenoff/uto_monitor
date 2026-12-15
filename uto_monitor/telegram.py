"""Telegram хабарлама жіберу."""
import html
import logging
import time

import requests

from .config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from .urls import sanitize_error

MAX_TITLE_LEN = 300  # хабарлама Telegram шегінен (4096) аспауы үшін; HTML-ді кеспейміз
MIN_SECONDS_BETWEEN_MESSAGES = 1.0  # Telegram бір чатқа секундына ~1 хабарлама жібертеді
MAX_RETRY_AFTER = 30  # 429 жауабында бұдан ұзақ күтпейміз
# Telegram кейде баяу жауап береді (6+ сек): сайттарды жүктеудегі 7 сек шегінен бөлек, ұзағырақ шек
TG_TIMEOUT = (10, 30)  # (қосылу, жауап күту) секунд

_last_sent_at = 0.0


def _format_message(record: dict) -> str:
    title = str(record.get("title") or "Жаңалық").strip()
    if len(title) > MAX_TITLE_LEN:
        title = title[:MAX_TITLE_LEN].rstrip() + "…"
    source = str(record.get("source") or "").strip()
    published_at = str(record.get("published_at") or "").strip()
    summary = str(record.get("summary") or "").strip()
    url = str(record.get("url") or "").strip()

    lines = [
        f"📰 <b>{html.escape(title)}</b>",
        f"📌 <b>Дереккөз:</b> {html.escape(source)}",
    ]
    if published_at:
        lines.append(f"🕒 <b>Күні:</b> {html.escape(published_at)}")
    if summary:
        lines.append(f"\n📝 {html.escape(summary)}")
    if url:
        lines.append(f'\n🔗 <a href="{html.escape(url, quote=True)}">Толығырақ оқу</a>')
    return "\n".join(lines)


def send_telegram_alert(record: dict) -> bool:
    """Хабарламаны жібереді; сәтті болса ғана True. 429 (тым жиі) болса, бір рет күтіп қайталайды."""
    global _last_sent_at
    token, chat_id = TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
    if not token or not chat_id or ":" not in token:
        logging.warning("Telegram баптаулары толық емес (TELEGRAM_BOT_TOKEN немесе TELEGRAM_CHAT_ID жоқ).")
        return False

    payload = {"chat_id": chat_id, "text": _format_message(record), "parse_mode": "HTML"}
    api_url = f"https://api.telegram.org/bot{token}/sendMessage"

    for attempt in range(2):
        wait = _last_sent_at + MIN_SECONDS_BETWEEN_MESSAGES - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            resp = requests.post(api_url, json=payload, timeout=TG_TIMEOUT)
            _last_sent_at = time.monotonic()
            data = resp.json() if resp.content else {}
        except requests.exceptions.ConnectionError as exc:  # ConnectTimeout та осыған кіреді
            # Қосылу сәтсіз — хабарлама Telegram-ға жетпеді, қайталау қауіпсіз (қайталанған хабар болмайды).
            # ReadTimeout мұнда кірмейді: хабар жетіп үлгерген болуы мүмкін, сондықтан қайталамаймыз.
            if attempt == 0:
                logging.info("Telegram-ға қосылу қатесі, 3 сек кейін қайталаймыз: %s", sanitize_error(exc))
                time.sleep(3)
                continue
            logging.warning("Telegram жіберу қатесі: %s", sanitize_error(exc))
            return False
        except Exception as exc:
            logging.warning("Telegram жіберу қатесі: %s", sanitize_error(exc))
            return False

        if resp.status_code == 429 and attempt == 0:
            retry_after = (data.get("parameters") or {}).get("retry_after", 5)
            logging.info("Telegram шектеуі (429): %s сек күтеміз.", retry_after)
            time.sleep(min(float(retry_after), MAX_RETRY_AFTER))
            continue
        if resp.ok and data.get("ok", True):
            return True
        logging.warning("Telegram API қатесі (%s): %s", resp.status_code, data.get("description") or resp.text[:200])
        return False
    return False
