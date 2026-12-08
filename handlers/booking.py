"""
Запись и перенос.

Шаги: услуга → дата → время → согласие на обработку данных → имя → телефон →
подтверждение с правилами → бронь «ожидает предоплату».
Перенос использует те же шаги выбора даты и времени (в state лежит resched_id).
"""
import logging
import re
from datetime import date, datetime, time

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import config
from db import repo
from db.models import AppStatus
from db.repo import BookingLimitError
from keyboards.callbacks import ApptCb, BookCb, CatCb, DateCb, NavCb, SvcCb, TimeCb
from keyboards.client import (BTN_BOOK, BTN_CANCEL_INPUT, categories_kb, confirm_kb, consent_kb, dates_kb,
                              main_menu, name_kb, phone_kb, resched_confirm_kb, services_kb, times_kb)
from services import slots
from services.notify import answer, drop_markup, edit_or_send, notify_admin, send
from services.policy import can_reschedule
from services.pricing import quote, quote_lines
from services.texts import (contact_line, fmt_day, fmt_dt, fmt_duration, fmt_price, h, payment_instruction,
                            rules_text)
from services.timeutil import now

STALE = "Эта кнопка устарела. Начните запись заново: «📅 Записаться»"

logger = logging.getLogger(__name__)
router = Router(name="booking")

NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё \-]{1,39}$")


class Booking(StatesGroup):
    date = State()
    time = State()
    consent = State()
    name = State()
    phone = State()
    confirm = State()


def normalize_phone(raw: str) -> str | None:
    """Приводит номер к виду +7XXXXXXXXXX. None — если формат неверный."""
    raw = raw.strip()
    if not re.fullmatch(r"[\d\s\-\+\(\)]{10,20}", raw):
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10 and digits[0] == "9":
        return "+7" + digits
    if raw.startswith("+") and 11 <= len(digits) <= 15:  # иностранные номера
        return "+" + digits
    return None


# ---------------------------------------------------------------------------
# Выбор услуги
# ---------------------------------------------------------------------------
BOOK_TITLE = "📅 <b>Запись</b>\nВыберите категорию:"


@router.message(F.text == BTN_BOOK)
async def book_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(BOOK_TITLE, reply_markup=categories_kb("book"))


@router.callback_query(NavCb.filter(F.to == "cats_book"))
async def book_categories(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await edit_or_send(callback, BOOK_TITLE, categories_kb("book"))
    await answer(callback)


@router.callback_query(CatCb.filter(F.mode == "book"))
async def book_category(callback: CallbackQuery, callback_data: CatCb) -> None:
    services = await repo.get_services(category=callback_data.code, bookable_only=True)
    if not services:
        await answer(callback, "В этой категории пока нет услуг для записи", alert=True)
        return
    lines = ["Выберите услугу:", ""] + [
        f"• {h(s.name)} — {fmt_price(s.price)} ({fmt_duration(s.duration_min)})" for s in services]
    await edit_or_send(callback, "\n".join(lines), services_kb(services, "book"))
    await answer(callback)


@router.callback_query(SvcCb.filter(F.mode == "book"))
async def book_service(callback: CallbackQuery, callback_data: SvcCb, state: FSMContext) -> None:
    await state.clear()
    await show_dates(callback, state, callback_data.id)


def limit_text(e: BookingLimitError) -> str:
    if e.unpaid:
        return ("У вас уже есть бронь, которая ждёт оплату 🙂\n"
                "Оплатите или отмените её в «🗓 Мои записи», и можно будет записаться ещё.")
    return (f"У вас уже {config.MAX_ACTIVE_BOOKINGS} активные записи 🙂\n"
            f"Чтобы записаться ещё, напишите мастеру: {h(contact_line())}")


async def show_dates(callback: CallbackQuery, state: FSMContext, service_id: int,
                     resched_id: int | None = None) -> None:
    """Показывает даты со свободными окнами и переводит в шаг выбора даты."""
    svc = await repo.get_service(service_id)
    if svc is None or not svc.bookable or not svc.is_active:
        await answer(callback, "Услуга недоступна для записи", alert=True)
        return
    if not resched_id:
        needs_prepay = bool(svc.prepayment) and (
            not config.PREPAYMENT_ONLY_FOR_NEW or await repo.is_new_client(callback.from_user.id))
        try:
            await repo.check_booking_limits(callback.from_user.id, needs_prepay)
        except BookingLimitError as e:
            await state.clear()
            await edit_or_send(callback, limit_text(e))
            await answer(callback)
            return
    dates = await slots.available_dates(svc.duration_min, exclude_appt_id=resched_id)
    if not dates:
        extra = f"\n\n{config.EXTRA_INFO}" if config.EXTRA_INFO else ""
        await edit_or_send(callback, "😔 Свободных окон пока нет.\n"
                                     f"Напишите мастеру: {h(contact_line())}{extra}")
        await state.clear()
        await answer(callback)
        return
    await state.set_state(Booking.date)
    await state.update_data(service_id=svc.id, duration=svc.duration_min, resched_id=resched_id)
    title = "🔁 Перенос записи" if resched_id else "📅 Запись"
    await edit_or_send(callback, f"{title}: <b>{h(svc.name)}</b>\nВыберите дату:",
                       dates_kb(dates, back_to="cats_book"))
    await answer(callback)


@router.callback_query(NavCb.filter(F.to == "dates"), StateFilter(Booking))
async def back_to_dates(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await show_dates(callback, state, data["service_id"], data.get("resched_id"))


# ---------------------------------------------------------------------------
# Дата и время
# ---------------------------------------------------------------------------
async def _show_times(callback: CallbackQuery, state: FSMContext, d: date, prefix: str = "") -> bool:
    data = await state.get_data()
    free = await slots.free_slots(d, data["duration"], exclude_appt_id=data.get("resched_id"))
    if not free:
        return False
    await state.set_state(Booking.time)
    await state.update_data(date=d.isoformat())
    await edit_or_send(callback, f"{prefix}🕐 {fmt_day(d)}\nВыберите время:",
                       times_kb(free, {t: slots.slot_surcharge(t) for t in free}))
    return True


@router.callback_query(DateCb.filter(), StateFilter(Booking))
async def pick_date(callback: CallbackQuery, callback_data: DateCb, state: FSMContext) -> None:
    try:
        d = datetime.strptime(callback_data.d, "%Y%m%d").date()
    except ValueError:
        await answer(callback, STALE, alert=True)
        return
    if "duration" not in await state.get_data():
        await state.clear()
        await answer(callback, STALE, alert=True)
        return
    if not await _show_times(callback, state, d):
        await answer(callback, "На эту дату уже всё занято, выберите другую", alert=True)
        data = await state.get_data()
        await show_dates(callback, state, data["service_id"], data.get("resched_id"))
        return
    await answer(callback)


@router.callback_query(TimeCb.filter(), StateFilter(Booking))
async def pick_time(callback: CallbackQuery, callback_data: TimeCb, state: FSMContext) -> None:
    data = await state.get_data()
    try:
        d = date.fromisoformat(data["date"])
        t = callback_data.t
        if len(t) != 4 or not t.isdigit():
            raise ValueError(t)
        start = datetime.combine(d, time(int(t[:2]), int(t[2:])))
    except (KeyError, ValueError):
        await state.clear()
        await answer(callback, STALE, alert=True)
        return
    if not await slots.is_slot_free(start, data["duration"], exclude_appt_id=data.get("resched_id")):
        await answer(callback, "Это время уже заняли, выберите другое", alert=True)
        if not await _show_times(callback, state, d):
            await show_dates(callback, state, data["service_id"], data.get("resched_id"))
        return
    await state.update_data(start=start.isoformat())
    svc = await repo.get_service(data["service_id"])

    if data.get("resched_id"):  # перенос — сразу подтверждение
        appt = await repo.get_appointment(data["resched_id"])
        if appt is None or appt.status not in AppStatus.ACTIVE:
            await state.clear()
            await edit_or_send(callback, "Эта запись уже неактивна.")
            await answer(callback)
            return
        await state.set_state(Booking.confirm)
        await edit_or_send(callback, f"Перенести <b>{h(svc.name)}</b>\n"
                                     f"с {fmt_dt(appt.start_at)}\nна <b>{fmt_dt(start)}</b>?",
                           resched_confirm_kb())
        await answer(callback)
        return

    await state.set_state(Booking.consent)
    await edit_or_send(
        callback,
        f"💅 {h(svc.name)}\n📅 {fmt_dt(start)}\n\n"
        "Дальше попрошу имя и телефон.\n"
        "<i>Нажимая «Подтвердить», вы соглашаетесь на обработку имени и телефона для записи и оплаты. "
        "Отозвать согласие можно в любой момент командой /privacy.</i>",
        consent_kb(),
    )
    await answer(callback)


# ---------------------------------------------------------------------------
# Согласие → имя → телефон
# ---------------------------------------------------------------------------
@router.callback_query(BookCb.filter(F.action == "consent"), Booking.consent)
async def consent_given(callback: CallbackQuery, state: FSMContext) -> None:
    await repo.update_user(callback.from_user.id, personal_data_consent_at=now())
    user = await repo.get_user(callback.from_user.id)
    await drop_markup(callback)
    await state.set_state(Booking.name)
    await send(callback.bot, callback.from_user.id, "Как вас зовут? ✍️",
               reply_markup=name_kb(user.name if user else None))
    await answer(callback)


async def _abort(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Хорошо, запись не оформлена. Возвращайтесь, когда будет удобно 💅",
                         reply_markup=main_menu())


@router.message(Booking.name, F.text)
async def enter_name(message: Message, state: FSMContext) -> None:
    if message.text == BTN_CANCEL_INPUT:
        await _abort(message, state)
        return
    name = " ".join(message.text.split())
    if not NAME_RE.match(name):
        await message.answer("Напишите, пожалуйста, имя буквами (2–40 символов) 🙂")
        return
    await state.update_data(name=name)
    await state.set_state(Booking.phone)
    user = await repo.get_user(message.from_user.id)
    await message.answer(f"Приятно познакомиться, {h(name)}! 📱 Ваш номер телефона?",
                         reply_markup=phone_kb(user.phone if user else None))


@router.message(Booking.name)
async def enter_name_wrong(message: Message) -> None:
    await message.answer("Напишите имя текстом, пожалуйста ✍️")


@router.message(Booking.phone, F.contact | F.text)
async def enter_phone(message: Message, state: FSMContext) -> None:
    if message.text == BTN_CANCEL_INPUT:
        await _abort(message, state)
        return
    raw = message.contact.phone_number if message.contact else message.text
    phone = normalize_phone(raw if raw.startswith("+") or not message.contact else "+" + raw)
    if phone is None:
        await message.answer("Не похоже на номер телефона 🙈\nПример: +7 900 123-45-67")
        return
    await state.update_data(phone=phone)
    await state.set_state(Booking.confirm)
    data = await state.get_data()
    svc = await repo.get_service(data["service_id"])
    start = datetime.fromisoformat(data["start"])

    q = await quote(svc, start, message.from_user.id)
    text = ("<b>Проверьте запись</b>\n\n"
            f"💅 {h(svc.name)}\n"
            f"📅 {fmt_dt(start)} ({fmt_duration(svc.duration_min)})\n"
            f"👤 {h(data['name'])}, {h(phone)}\n"
            f"{quote_lines(q)}\n")
    if q.prepayment:
        text += (f"💳 Бронь: <b>{fmt_price(q.prepayment)}</b> — оплатить в течение {config.HOLD_MINUTES} мин "
                 f"после подтверждения (входит в стоимость)\n\n"
                 f"<b>Реквизиты</b>\n{config.PAYMENT_DETAILS}\n\n")
    else:
        text += "💳 Бронь не нужна — вы уже были у нас 💅\n\n"
    text += rules_text()
    await message.answer("Почти готово 👌", reply_markup=main_menu())
    await message.answer(text, reply_markup=confirm_kb())


@router.message(Booking.phone)
async def enter_phone_wrong(message: Message) -> None:
    await message.answer("Напишите номер или нажмите «📱 Отправить мой номер»")


# ---------------------------------------------------------------------------
# Подтверждение
# ---------------------------------------------------------------------------
@router.callback_query(BookCb.filter(F.action == "confirm"), Booking.confirm)
async def confirm_booking(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if data.get("resched_id") or not all(k in data for k in ("start", "name", "phone", "service_id")):
        await state.clear()
        await answer(callback, "Эта кнопка устарела. Начните запись заново: «📅 Записаться»", alert=True)
        return
    start = datetime.fromisoformat(data["start"])
    svc = await repo.get_service(data["service_id"])
    if svc is None or not await slots.is_slot_free(start, data["duration"]):
        appt = None
    else:
        q = await quote(svc, start, callback.from_user.id)
        try:
            appt = await repo.create_appointment(callback.from_user.id, svc.id, start, data["name"], data["phone"],
                                                 price=q.total, prepayment=q.prepayment, enforce_limits=True)
        except BookingLimitError as e:
            await state.clear()
            await edit_or_send(callback, limit_text(e))
            await answer(callback)
            return
    if appt is None:
        await answer(callback, "Упс, это время только что заняли 😔", alert=True)
        if not await _show_times(callback, state, start.date(), prefix="Выберите другое время.\n"):
            await show_dates(callback, state, data["service_id"])
        return

    await state.clear()
    info = (f"#{appt.id} · {h(appt.service.name)}\n👤 {h(appt.client_name)}, {h(appt.client_phone)}\n"
            f"📅 {fmt_dt(appt.start_at)}\n💰 {fmt_price(appt.price)}")
    if appt.prepayment:
        await edit_or_send(callback, f"✅ Бронь создана: {h(appt.service.name)}, {fmt_dt(appt.start_at)}\n"
                                     f"Держу время {config.HOLD_MINUTES} минут.")
        await send(bot, callback.from_user.id, payment_instruction(appt))
        await notify_admin(bot, f"🆕 Новая бронь, ждём чек до {appt.hold_until:%H:%M}\n\n{info}\n"
                                f"💳 Бронь {fmt_price(appt.prepayment)}")
    else:
        await edit_or_send(callback, f"Запись подтверждена! Ждём вас {fmt_dt(appt.start_at)} 💅")
        await notify_admin(bot, f"🆕 Новая запись (постоянный клиент, без брони)\n\n{info}")
    await answer(callback)


@router.callback_query(BookCb.filter(F.action == "resched_ok"), Booking.confirm)
async def confirm_reschedule(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if not data.get("resched_id") or "start" not in data:
        await state.clear()
        await answer(callback, "Эта кнопка устарела. Откройте «🗓 Мои записи»", alert=True)
        return
    old = await repo.get_appointment(data["resched_id"])
    new_start = datetime.fromisoformat(data["start"])
    if old is None or old.user_id != callback.from_user.id or old.status not in AppStatus.ACTIVE:
        await state.clear()
        await edit_or_send(callback, "Эта запись уже неактивна.")
        await answer(callback)
        return
    if not can_reschedule(old):  # пока клиент выбирал, до визита стало меньше N часов
        await state.clear()
        await edit_or_send(callback, f"До визита меньше {config.FREE_RESCHEDULE_HOURS} ч, перенести без потери "
                                     f"предоплаты уже нельзя. Напишите мастеру: {h(contact_line())}")
        await answer(callback)
        return
    q = await quote(old.service, new_start, callback.from_user.id)
    # окно могло стать ближе суток или исчезнуть, пока клиент думал
    if not await slots.is_slot_free(new_start, old.service.duration_min, exclude_appt_id=old.id):
        appt = None
    else:
        appt = await repo.reschedule_appointment(old.id, new_start, new_price=q.total)
    if appt is None:
        await answer(callback, "Это время только что заняли 😔", alert=True)
        await show_dates(callback, state, data["service_id"], old.id)
        return
    await state.clear()
    await edit_or_send(callback, f"🔁 Готово! Запись перенесена на <b>{fmt_dt(appt.start_at)}</b>\n"
                                 f"Предоплата сохраняется 💅")
    await notify_admin(bot, f"🔁 Перенос записи #{appt.id}\n👤 {h(appt.client_name)}, {h(appt.client_phone)}\n"
                            f"💅 {h(appt.service.name)}\nБыло: {fmt_dt(old.start_at)}\n"
                            f"Стало: <b>{fmt_dt(appt.start_at)}</b>")
    await answer(callback)


@router.callback_query(BookCb.filter(F.action == "cancel"))
async def cancel_flow(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await edit_or_send(callback, "Хорошо, отменила. Возвращайтесь, когда будет удобно 💅")
    await answer(callback)


@router.callback_query(DateCb.filter())
@router.callback_query(TimeCb.filter())
@router.callback_query(BookCb.filter())
@router.callback_query(NavCb.filter(F.to == "dates"))
async def stale_booking_button(callback: CallbackQuery, state: FSMContext) -> None:
    """Нажата кнопка из старого сообщения (например, после перезапуска бота)."""
    await state.clear()
    await answer(callback, STALE, alert=True)


# ---------------------------------------------------------------------------
# Перенос (из «Мои записи» и из напоминания)
# ---------------------------------------------------------------------------
@router.callback_query(ApptCb.filter(F.action == "resched"))
async def reschedule_start(callback: CallbackQuery, callback_data: ApptCb, state: FSMContext) -> None:
    appt = await repo.get_appointment(callback_data.id)
    if appt is None or appt.user_id != callback.from_user.id or appt.status not in AppStatus.ACTIVE:
        await answer(callback, "Запись не найдена или уже неактивна", alert=True)
        return
    if not can_reschedule(appt):
        await answer(callback)
        await send(callback.bot, callback.from_user.id,
                   f"До визита меньше {config.FREE_RESCHEDULE_HOURS} ч, поэтому перенести без потери "
                   f"предоплаты уже нельзя 😔\nЕсли планы изменились, напишите мастеру: {h(contact_line())}")
        return
    await state.clear()
    await show_dates(callback, state, appt.service_id, resched_id=appt.id)
