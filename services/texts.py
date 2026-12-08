"""Форматирование и общие тексты."""
from datetime import date, datetime
from html import escape

import config
from db.models import Appointment, Service
from services.timeutil import today

WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
WEEKDAYS_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS = ["", "января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def h(text: str | None) -> str:
    """Экранирование пользовательского текста для HTML-разметки."""
    return escape(text or "")


def fmt_price(value: int) -> str:
    return f"{value} ₽"


def fmt_duration(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    if hours == 0:
        return f"{mins} мин"
    if mins == 0:
        return f"{hours} ч"
    if mins == 30:
        return f"{hours},5 ч"
    return f"{hours} ч {mins} мин"


def fmt_dt(dt: datetime) -> str:
    """пн, 8 декабря, 12:00"""
    return f"{WEEKDAYS[dt.weekday()]}, {dt.day} {MONTHS[dt.month]}, {dt:%H:%M}"


def fmt_day(d: date) -> str:
    """понедельник, 8 декабря"""
    return f"{WEEKDAYS_FULL[d.weekday()]}, {d.day} {MONTHS[d.month]}"


def fmt_date_button(d: date) -> str:
    """пн 08.12"""
    return f"{WEEKDAYS[d.weekday()]} {d:%d.%m}"


def service_line(svc: Service) -> str:
    """Строка прайса: «Маникюр без покрытия — 800 ₽ (1 ч), бронь 300 ₽»."""
    if not svc.bookable:
        return f"{h(svc.name)} — {'бесплатно' if svc.price == 0 else '+' + fmt_price(svc.price)}"
    line = f"{h(svc.name)} — {fmt_price(svc.price)} ({fmt_duration(svc.duration_min)})"
    if svc.prepayment:
        line += f", бронь {fmt_price(svc.prepayment)}"
        if config.PREPAYMENT_ONLY_FOR_NEW:
            line += " для новеньких"
    return line


def promo_text() -> str:
    """Скидка и бронь для новеньких — для прайса."""
    parts = []
    if config.NEW_CLIENT_DISCOUNT_PERCENT and config.NEW_CLIENT_DISCOUNT_UNTIL:
        until = date.fromisoformat(config.NEW_CLIENT_DISCOUNT_UNTIL)
        if until >= today():
            parts.append(f"🎁 Скидка для новеньких {config.NEW_CLIENT_DISCOUNT_PERCENT}% "
                         f"на визиты до {until:%d.%m}")
    if config.PREPAYMENT_ONLY_FOR_NEW and config.DEFAULT_PREPAYMENT:
        parts.append(f"🌟 Для новеньких запись по брони {config.DEFAULT_PREPAYMENT} ₽")
    return "\n".join(parts)


def rules_text() -> str:
    """Правила отмены и переноса из config.py."""
    if config.LATE_CANCEL_REFUND_PERCENT > 0:
        late = f"возвращается {config.LATE_CANCEL_REFUND_PERCENT}% предоплаты"
    else:
        late = "предоплата остаётся у мастера"
    return (
        "📌 <b>Правила отмены</b>\n"
        f"• Отмена более чем за {config.FREE_CANCEL_HOURS} ч — предоплата возвращается полностью.\n"
        f"• Отмена менее чем за {config.FREE_CANCEL_HOURS} ч или неявка — {late}.\n"
        f"• Перенос без потери предоплаты — не позднее чем за {config.FREE_RESCHEDULE_HOURS} ч."
    )


def work_hours_text() -> str:
    if config.SCHEDULE:
        return "Запись по окнам — свободное время в «📅 Записаться»"
    lines = []
    for wd in range(7):
        hours = config.WORK_HOURS.get(wd)
        lines.append(f"{WEEKDAYS[wd]}: {hours[0]}–{hours[1]}" if hours else f"{WEEKDAYS[wd]}: выходной")
    return "\n".join(lines)


def contacts_text() -> str:
    parts = [
        f"📍 <b>Адрес</b>\n{h(config.ADDRESS)}",
    ]
    if config.ADDRESS_HINT:
        parts.append(h(config.ADDRESS_HINT))
    if config.MAP_URL:
        parts.append(f'<a href="{h(config.MAP_URL)}">Открыть на карте</a>')
    contacts = [f"📞 {h(config.CONTACT_PHONE)}"] if config.CONTACT_PHONE else []
    if config.CONTACT_TELEGRAM:
        contacts.append(f"✈️ {h(config.CONTACT_TELEGRAM)}")
    if config.INSTAGRAM:
        contacts.append(f"📸 {h(config.INSTAGRAM)}")
    parts.append("\n<b>Контакты</b>\n" + "\n".join(contacts))
    parts.append("\n🕐 <b>Часы работы</b>\n" + work_hours_text())
    if config.EXTRA_INFO:
        parts.append("\n" + config.EXTRA_INFO)
    return "\n".join(parts)


def contact_line() -> str:
    """Как связаться с мастером одной строкой."""
    return " ".join(x for x in (config.CONTACT_TELEGRAM, config.CONTACT_PHONE) if x)


def appointment_short(appt: Appointment) -> str:
    """Короткая строка для списков мастера."""
    return (f"{appt.start_at:%H:%M}–{appt.end_at:%H:%M} {h(appt.client_name)} "
            f"({h(appt.client_phone)}) — {h(appt.service.name)}\n"
            f"   #{appt.id} · {appt.status_label} · предоплата {appt.prepay_label}")


def appointment_card(appt: Appointment) -> str:
    """Карточка записи для клиента."""
    return (f"💅 <b>{h(appt.service.name)}</b>\n"
            f"📅 {fmt_dt(appt.start_at)} ({fmt_duration(appt.service.duration_min)})\n"
            f"💰 {fmt_price(appt.price)}" + (f", бронь {fmt_price(appt.prepayment)}" if appt.prepayment else "") + "\n"
            f"Статус: {appt.status_label}")


def appointment_admin_card(appt: Appointment) -> str:
    """Карточка записи для мастера."""
    return (f"#{appt.id} · {h(appt.service.name)}\n"
            f"👤 {h(appt.client_name)}, {h(appt.client_phone)}\n"
            f"📅 {fmt_dt(appt.start_at)}\n"
            f"💰 {fmt_price(appt.price)}\n"
            + (f"💳 Бронь: {fmt_price(appt.prepayment)} ({appt.prepay_label})" if appt.prepayment
               else "💳 Без брони (постоянный клиент)"))


def payment_instruction(appt: Appointment) -> str:
    return (f"Переведите предоплату <b>{fmt_price(appt.prepayment)}</b> на реквизиты:\n"
            f"{config.PAYMENT_DETAILS}\n\n"
            f"и пришлите скриншот чека сюда 📎\n"
            f"Бронь действует до <b>{appt.hold_until:%H:%M}</b>.")
