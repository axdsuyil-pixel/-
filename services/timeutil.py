"""Время мастера. В БД храним «наивное» локальное время в часовом поясе config.TIMEZONE."""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import config

TZ = ZoneInfo(config.TIMEZONE)


def now() -> datetime:
    """Текущее время мастера без tzinfo, с точностью до секунды."""
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)


def today() -> date:
    return now().date()


def parse_hm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))
