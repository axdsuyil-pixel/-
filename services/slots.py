"""
Расчёт свободного времени.

Два режима:
- SCHEDULE (основной): мастер сам задаёт окна по датам в config.SCHEDULE;
- сетка по WORK_HOURS, если SCHEDULE пустой.
В обоих режимах запись возможна не раньше чем за MIN_BOOKING_LEAD_MINUTES до начала.
"""
from datetime import date, datetime, timedelta

import config
from db import repo
from services.timeutil import now, parse_hm, today


def _parse_slot(raw: str) -> tuple[str, int]:
    """'12:00+1500' → ('12:00', 1500); '9:00' → ('9:00', 0)."""
    raw = raw.strip()
    if "+" in raw:
        t, extra = raw.split("+", 1)
        return t.strip(), int(extra.strip())
    return raw, 0


def _schedule_for(d: date) -> list[tuple[datetime, int]]:
    """Окна из SCHEDULE на дату: [(начало, наценка), ...]."""
    result = []
    for raw in config.SCHEDULE.get(d.isoformat(), []):
        t, extra = _parse_slot(raw)
        result.append((datetime.combine(d, parse_hm(t)), extra))
    return sorted(result)


def _grid_for(d: date, duration_min: int) -> list[datetime]:
    """Сетка по рабочим часам (запасной режим)."""
    if d.isoformat() in config.DAYS_OFF_DATES:
        return []
    hours = config.WORK_HOURS.get(d.weekday())
    if not hours:
        return []
    day_start = datetime.combine(d, parse_hm(hours[0]))
    day_end = datetime.combine(d, parse_hm(hours[1]))
    step = timedelta(minutes=config.SLOT_STEP_MINUTES)
    result, t = [], day_start
    while t + timedelta(minutes=duration_min) <= day_end:
        result.append(t)
        t += step
    return result


def candidate_starts(d: date, duration_min: int) -> list[datetime]:
    if config.SCHEDULE:
        return [start for start, _ in _schedule_for(d)]
    return _grid_for(d, duration_min)


def slot_surcharge(start: datetime) -> int:
    """Наценка за окно (например, 31.12 +1500 ₽)."""
    for s, extra in _schedule_for(start.date()):
        if s == start:
            return extra
    return 0


def earliest_start() -> datetime:
    return now() + timedelta(minutes=config.MIN_BOOKING_LEAD_MINUTES)


async def free_slots(d: date, duration_min: int, exclude_appt_id: int | None = None) -> list[datetime]:
    """Свободные времена начала на дату d для услуги длительностью duration_min."""
    if duration_min <= 0 or not (today() <= d <= today() + timedelta(days=config.BOOKING_DAYS_AHEAD)):
        return []
    candidates = [t for t in candidate_starts(d, duration_min) if t >= earliest_start()]
    if not candidates:
        return []
    day = datetime.combine(d, datetime.min.time())
    busy = await repo.busy_intervals(day - timedelta(hours=12), day + timedelta(hours=36),
                                     exclude_id=exclude_appt_id)
    buf = timedelta(minutes=config.BUFFER_MINUTES)
    duration = timedelta(minutes=duration_min)
    return [t for t in candidates
            if all(not (t < b_end + buf and t + duration + buf > b_start) for b_start, b_end in busy)]


async def available_dates(duration_min: int, exclude_appt_id: int | None = None) -> list[date]:
    """Даты в ближайшие BOOKING_DAYS_AHEAD дней, где есть хотя бы одно свободное окно."""
    result = []
    start = today()
    for i in range(config.BOOKING_DAYS_AHEAD + 1):
        d = start + timedelta(days=i)
        if await free_slots(d, duration_min, exclude_appt_id):
            result.append(d)
    return result


async def is_slot_free(start: datetime, duration_min: int, exclude_appt_id: int | None = None) -> bool:
    return start in await free_slots(start.date(), duration_min, exclude_appt_id)
