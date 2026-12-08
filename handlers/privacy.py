"""/privacy: что бот хранит о клиенте и отзыв согласия на обработку данных (152-ФЗ)."""
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import config
from db import repo
from db.models import AppStatus
from keyboards.admin import refund_kb
from keyboards.callbacks import PrivacyCb
from keyboards.client import main_menu
from services.notify import answer, edit_or_send, notify_admin
from services.policy import is_prepaid, refund_due_on_cancel
from services.texts import fmt_dt, h

router = Router(name="privacy")


def privacy_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Отозвать согласие и удалить данные",
                              callback_data=PrivacyCb(action="ask").pack())],
    ])


def privacy_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Да, удалить", callback_data=PrivacyCb(action="yes").pack()),
        InlineKeyboardButton(text="Нет", callback_data=PrivacyCb(action="no").pack()),
    ]])


@router.message(Command("privacy"))
async def cmd_privacy(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await repo.get_user(message.from_user.id)
    stored = []
    if user and user.name:
        stored.append(f"• имя: {h(user.name)}")
    if user and user.phone:
        stored.append(f"• телефон: {h(user.phone)}")
    if user and user.subscribed:
        stored.append("• подписка на напоминания о коррекции")
    body = "\n".join(stored) if stored else "• имени и телефона у нас нет"
    await message.answer(
        "🔒 <b>Ваши данные</b>\n\n"
        "Бот хранит только то, что нужно для записи и оплаты:\n"
        f"{body}\n• история записей и чеки предоплаты\n\n"
        f"Данные видит только мастер {h(config.MASTER_NAME)}. "
        "Вы можете в любой момент отозвать согласие: бот удалит имя, телефон и чеки, "
        "отменит будущие записи и отпишет от напоминаний.",
        reply_markup=privacy_kb())


@router.callback_query(PrivacyCb.filter(F.action == "ask"))
async def privacy_ask(callback: CallbackQuery) -> None:
    appts = await repo.user_active_appointments(callback.from_user.id)
    warn = ""
    if appts:
        lines = []
        for a in appts:
            due = refund_due_on_cancel(a)
            refund = f" (вернём {due} ₽)" if due else (
                f" (предоплата {a.prepayment} ₽ останется у мастера)" if is_prepaid(a) else "")
            lines.append(f"• {h(a.service.name)}, {fmt_dt(a.start_at)}{refund}")
        warn = "\n\n⚠️ Будут отменены записи:\n" + "\n".join(lines)
    await edit_or_send(callback, f"Удалить ваши данные и отозвать согласие?{warn}", privacy_confirm_kb())
    await answer(callback)


@router.callback_query(PrivacyCb.filter(F.action == "no"))
async def privacy_no(callback: CallbackQuery) -> None:
    await edit_or_send(callback, "Хорошо, ничего не меняю 🙂")
    await answer(callback)


@router.callback_query(PrivacyCb.filter(F.action == "yes"))
async def privacy_yes(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    uid = callback.from_user.id
    cancelled = []
    for a in await repo.user_active_appointments(uid):
        due = refund_due_on_cancel(a)
        c = await repo.cancel_appointment(a.id, AppStatus.CANCELLED_CLIENT, "отзыв согласия", refund_due=due)
        if c is not None:
            cancelled.append((c, due))
    await repo.erase_personal_data(uid)

    text = "✅ Готово: имя, телефон и чеки удалены, согласие отозвано."
    if cancelled:
        text += f"\nОтменено записей: {len(cancelled)}."
        if any(due for _, due in cancelled):
            text += f"\nЗа возвратом предоплаты напишите мастеру: {h(config.CONTACT_TELEGRAM)}"
    text += "\nЧтобы снова записаться, просто нажмите «📅 Записаться»."
    await edit_or_send(callback, text)
    await answer(callback)
    if callback.message:
        await callback.message.answer("Меню 👇", reply_markup=main_menu())

    await notify_admin(bot, f"🔒 Клиент (id {uid}) отозвал согласие — его имя, телефон и чеки удалены из бота.")
    for c, due in cancelled:
        msg = f"❌ Запись #{c.id} отменена из-за отзыва согласия\n💅 {h(c.service.name)} · {fmt_dt(c.start_at)}"
        if is_prepaid(c):
            await notify_admin(bot, msg + f"\n\nПо правилам вернуть: <b>{due} ₽</b>. "
                                          "Клиент напишет вам за возвратом; после перевода нажмите кнопку.",
                               refund_kb(c, [due or c.prepayment]))
        elif c.prepayment:
            await notify_admin(bot, msg + "\n\n⚠️ Если перевод брони всё же пришёл, верните его вручную.")
        else:
            await notify_admin(bot, msg)
