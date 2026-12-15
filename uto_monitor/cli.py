"""Командалық жол интерфейсі."""
import argparse
import logging

from .monitor import run_monitor


def main() -> int:
    parser = argparse.ArgumentParser(description="ҰТО медиа-мониторинг боты (кілт сөз сүзгісімен)")
    parser.add_argument("--hours", type=int, default=24, help="Соңғы N сағат ішіндегі жаңалықтар")
    parser.add_argument("--date", type=str, default="", help="Нақты күн (YYYY-MM-DD)")
    parser.add_argument("--keyword", type=str, default="", help="Қосымша кілт сөз сүзгісі")
    parser.add_argument("--site", type=str, default="", help="Сайт домені бойынша сүзгі")
    parser.add_argument("--debug", action="store_true", help="Толық лог шығару")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    run_monitor(hours=args.hours, date_str=args.date, keyword=args.keyword, site=args.site)
    return 0
