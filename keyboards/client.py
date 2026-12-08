"""Клавиатуры клиента."""
from datetime import date, datetime

from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
                           ReplyKeyboardMarkup)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
from db.models import AppStatus, Appointment, Service
from keyboards.callbacks import (ApptCb, BookCb, CatCb, DateCb, NavCb, SubCb, SvcCb, TimeCb)
from services.texts import fmt_date_button

BTN_PRICE = "💅 Прайс"
BTN_BOOK = "📅 Записаться"
BTN_MY = "🗓 Мои записи"
BTN_CONTACTS = "📍 Адрес и контакты"
BTN_SUB = "🔔 Напоминания о коррекции"
MENU_BUTTONS = {BTN_PRICE, BTN_BOOK, BTN_MY, BTN_CONTACTS, BTN_SUB}

BTN_CANCEL_INPUT = "✖️ Отменить запись"


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_PRICE), KeyboardButton(text=BTN_BOOK)],
            [KeyboardButton(text=BTN_MY), KeyboardButton(text=BTN_CONTACTS)],
            [KeyboardButton(text=BTN_SUB)],
        ],
        resize_keyboard=True,
    )


def _cancel_row() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton(text="✖️ Отмена", callback_data=BookCb(action="cancel").pack())]


def book_now_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📅 Записаться", callback_data=NavCb(to="cats_book").pack())]])


def categories_kb(mode: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for cat in config.CATEGORIES:
        if mode == "book" and cat["code"] == "design":
            continue  # дизайн — доплата, отдельно не записываем
        b.button(text=cat["title"], callback_data=CatCb(code=cat["code"], mode=mode))
    b.adjust(2)
    return b.as_markup()


def services_kb(services: list[Service], mode: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for svc in services:
        b.row(InlineKeyboardButton(text=svc.name, callback_data=SvcCb(id=svc.id, mode=mode).pack()))
    back = "cats_price" if mode == "price" else "cats_book"
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=NavCb(to=back).pack()))
    return b.as_markup()


def service_card_kb(svc: Service) -> InlineKeyboardMarkup:
    if svc.bookable:
        book = InlineKeyboardButton(text="📅 Записаться", callback_data=SvcCb(id=svc.id, mode="book").pack())
    else:  # дизайн: ведём к выбору маникюра
        book = InlineKeyboardButton(text="📅 Записаться на маникюр",
                                    callback_data=CatCb(code="manicure", mode="book").pack())
    return InlineKeyboardMarkup(inline_keyboard=[
        [book],
        [InlineKeyboardButton(text="⬅️ К прайсу", callback_data=CatCb(code=svc.category, mode="price").pack())],
    ])


def dates_kb(dates: list[date], back_to: str = "cats_book") -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for d in dates:
        b.button(text=fmt_date_button(d), callback_data=DateCb(d=d.strftime("%Y%m%d")))
    b.adjust(3)
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=NavCb(to=back_to).pack()), *_cancel_row())
    return b.as_markup()


def times_kb(times: list[datetime], surcharges: dict[datetime, int] | None = None) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    surcharges = surcharges or {}
    for t in times:
        label = t.strftime("%H:%M") + (f" (+{surcharges[t]} ₽)" if surcharges.get(t) else "")
        b.button(text=label, callback_data=TimeCb(t=t.strftime("%H%M")))
    b.adjust(3)
    b.row(InlineKeyboardButton(text="⬅️ Другая дата", callback_data=NavCb(to="dates").pack()), *_cancel_row())
    return b.as_markup()


def consent_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить", callback_data=BookCb(action="consent").pack())],
        _cancel_row(),
    ])


def name_kb(saved_name: str | None) -> ReplyKeyboardMarkup:
    rows = []
    if saved_name:
        rows.append([KeyboardButton(text=saved_name)])
    rows.append([KeyboardButton(text=BTN_CANCEL_INPUT)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=True,
                               input_field_placeholder="Ваше имя")


def phone_kb(saved_phone: str | None) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text="📱 Отправить мой номер", request_contact=True)]]
    if saved_phone:
        rows.append([KeyboardButton(text=saved_phone)])
    rows.append([KeyboardButton(text=BTN_CANCEL_INPUT)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=True,
                               input_field_placeholder="+7 900 000-00-00")


def confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Согласен с правилами", callback_data=BookCb(action="confirm").pack())],
        _cancel_row(),
    ])


def resched_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Перенести", callback_data=BookCb(action="resched_ok").pack())],
        [InlineKeyboardButton(text="⬅️ Другое время", callback_data=NavCb(to="dates").pack()), *_cancel_row()],
    ])


def appointment_kb(appt: Appointment) -> InlineKeyboardMarkup:
    rows = []
    if appt.status == AppStatus.PENDING_PAYMENT:
        rows.append([InlineKeyboardButton(text="💳 Как оплатить", callback_data=ApptCb(action="pay", id=appt.id).pack())])
    if appt.status in AppStatus.ACTIVE:
        rows.append([
            InlineKeyboardButton(text="🔁 Перенести", callback_data=ApptCb(action="resched", id=appt.id).pack()),
            InlineKeyboardButton(text="❌ Отменить", callback_data=ApptCb(action="cancel", id=appt.id).pack()),
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_confirm_kb(appt_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Да, отменить", callback_data=ApptCb(action="cancel_yes", id=appt_id).pack()),
        InlineKeyboardButton(text="Нет", callback_data=ApptCb(action="keep", id=appt_id).pack()),
    ]])


def reminder_kb(appt_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Буду", callback_data=ApptCb(action="attend", id=appt_id).pack()),
        InlineKeyboardButton(text="🔁 Перенести", callback_data=ApptCb(action="resched", id=appt_id).pack()),
    ]])


def subscribe_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Да", callback_data=SubCb(action="yes").pack()),
        InlineKeyboardButton(text="Нет", callback_data=SubCb(action="no").pack()),
    ]])


def unsubscribe_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔕 Отписаться", callback_data=SubCb(action="off").pack())]])


def broadcast_kb() -> InlineKeyboardMarkup:
    """Кнопки под сообщением рассылки."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 Записаться", callback_data=NavCb(to="cats_book").pack())],
        [InlineKeyboardButton(text="🔕 Отписаться", callback_data=SubCb(action="off").pack())],
    ])
