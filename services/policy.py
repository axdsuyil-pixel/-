"""Правила отмены, переноса и возврата предоплаты."""
from db.models import Appointment, PrepayStatus

import config
from services.timeutil import now


def hours_until(appt: Appointment) -> float:
    return (appt.start_at - now()).total_seconds() / 3600


def is_prepaid(appt: Appointment) -> bool:
    return appt.prepayment_status == PrepayStatus.PAID


def can_reschedule(appt: Appointment) -> bool:
    return hours_until(appt) >= config.FREE_RESCHEDULE_HOURS


def refund_due_on_cancel(appt: Appointment) -> int:
    """Сколько предоплаты положено вернуть клиенту при отмене прямо сейчас."""
    if not is_prepaid(appt):
        return 0
    if hours_until(appt) >= config.FREE_CANCEL_HOURS:
        return appt.prepayment
    return late_refund(appt)


def late_refund(appt: Appointment) -> int:
    """Возврат при поздней отмене или неявке (процент из config)."""
    return appt.prepayment * config.LATE_CANCEL_REFUND_PERCENT // 100


def refund_text(appt: Appointment, amount: int) -> str:
    if not is_prepaid(appt):
        return "Запись будет отменена."
    if amount >= appt.prepayment:
        return f"Предоплата {amount} ₽ будет возвращена полностью."
    if amount > 0:
        return f"По правилам вернём {amount} ₽ из {appt.prepayment} ₽ предоплаты."
    return f"До визита меньше {config.FREE_CANCEL_HOURS} ч, поэтому предоплата {appt.prepayment} ₽ останется у мастера."
