"""Клавиатуры мастера."""
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.models import Appointment
from keyboards.callbacks import AdminCb, PayCb, RefundCb


def payment_review_kb(payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Оплата получена", callback_data=PayCb(action="ok", id=payment_id).pack()),
        InlineKeyboardButton(text="❌ Не вижу оплату", callback_data=PayCb(action="no", id=payment_id).pack()),
    ]])


def refund_kb(appt: Appointment, amounts: list[int]) -> InlineKeyboardMarkup:
    """Кнопки «💸 Вернул N ₽» (по одной на сумму) и «Оставил предоплату»."""
    rows = [[InlineKeyboardButton(text=f"💸 Вернул предоплату ({a} ₽)",
                                  callback_data=RefundCb(id=appt.id, amount=a).pack())]
            for a in dict.fromkeys(amounts) if a > 0]
    rows.append([InlineKeyboardButton(text="Оставил предоплату", callback_data=RefundCb(id=appt.id, amount=0).pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def appointments_pick_kb(appts: list[Appointment], action: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for a in appts[:40]:
        b.row(InlineKeyboardButton(
            text=f"{a.start_at:%d.%m %H:%M} {a.client_name} — {a.service.name}"[:60],
            callback_data=AdminCb(action=action, id=a.id).pack()))
    return b.as_markup()


def admin_cancel_kb(appt: Appointment, prepaid: bool) -> InlineKeyboardMarkup:
    if prepaid:
        rows = [
            [InlineKeyboardButton(text=f"💸 Отменить и вернуть {appt.prepayment} ₽",
                                  callback_data=AdminCb(action="cancel_refund", id=appt.id).pack())],
            [InlineKeyboardButton(text="Отменить, предоплату оставить",
                                  callback_data=AdminCb(action="cancel_keep", id=appt.id).pack())],
        ]
    else:
        rows = [[InlineKeyboardButton(text="Отменить запись",
                                      callback_data=AdminCb(action="cancel_plain", id=appt.id).pack())]]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def broadcast_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📣 Отправить сейчас", callback_data=AdminCb(action="bc_go").pack()),
        InlineKeyboardButton(text="Отмена", callback_data=AdminCb(action="bc_no").pack()),
    ]])
