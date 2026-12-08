"""«Мои записи»: просмотр, оплата, отмена, «Буду»."""
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from db import repo
from db.models import AppStatus
from keyboards.admin import refund_kb
from keyboards.callbacks import ApptCb
from keyboards.client import BTN_MY, appointment_kb, book_now_kb, cancel_confirm_kb
from services.notify import answer, drop_markup, edit_or_send, notify_admin, send
from services.policy import is_prepaid, refund_due_on_cancel, refund_text
from services.texts import appointment_admin_card, appointment_card, fmt_dt, h, payment_instruction

router = Router(name="my_appointments")


@router.message(F.text == BTN_MY)
async def my_appointments(message: Message, state: FSMContext) -> None:
    await state.clear()
    appts = await repo.user_active_appointments(message.from_user.id)
    if not appts:
        await message.answer("У вас пока нет активных записей 🙂", reply_markup=book_now_kb())
        return
    await message.answer(f"🗓 <b>Ваши записи</b> ({len(appts)}):")
    for appt in appts:
        await message.answer(appointment_card(appt), reply_markup=appointment_kb(appt))


async def _own_appt(callback: CallbackQuery, appt_id: int):
    appt = await repo.get_appointment(appt_id)
    if appt is None or appt.user_id != callback.from_user.id:
        await answer(callback, "Запись не найдена", alert=True)
        return None
    return appt


@router.callback_query(ApptCb.filter(F.action == "pay"))
async def how_to_pay(callback: CallbackQuery, callback_data: ApptCb) -> None:
    appt = await _own_appt(callback, callback_data.id)
    if appt is None:
        return
    if appt.status != AppStatus.PENDING_PAYMENT:
        await answer(callback, f"Статус записи: {appt.status_label}", alert=True)
        return
    await send(callback.bot, callback.from_user.id, payment_instruction(appt))
    await answer(callback)


@router.callback_query(ApptCb.filter(F.action == "cancel"))
async def cancel_ask(callback: CallbackQuery, callback_data: ApptCb) -> None:
    appt = await _own_appt(callback, callback_data.id)
    if appt is None:
        return
    if appt.status not in AppStatus.ACTIVE:
        await answer(callback, "Эта запись уже неактивна", alert=True)
        return
    due = refund_due_on_cancel(appt)
    await edit_or_send(callback, f"{appointment_card(appt)}\n\nОтменить запись?\n{refund_text(appt, due)}",
                       cancel_confirm_kb(appt.id))
    await answer(callback)


@router.callback_query(ApptCb.filter(F.action == "keep"))
async def cancel_keep(callback: CallbackQuery, callback_data: ApptCb) -> None:
    appt = await _own_appt(callback, callback_data.id)
    if appt is None:
        return
    await edit_or_send(callback, appointment_card(appt), appointment_kb(appt))
    await answer(callback, "Запись остаётся 👍")


@router.callback_query(ApptCb.filter(F.action == "cancel_yes"))
async def cancel_confirmed(callback: CallbackQuery, callback_data: ApptCb, bot: Bot) -> None:
    appt = await _own_appt(callback, callback_data.id)
    if appt is None:
        return
    due = refund_due_on_cancel(appt)
    was_in_review = appt.status == AppStatus.PAYMENT_REVIEW
    cancelled = await repo.cancel_appointment(appt.id, AppStatus.CANCELLED_CLIENT, "отменил клиент", refund_due=due)
    if cancelled is None:
        await answer(callback, "Эта запись уже неактивна", alert=True)
        return
    msg = f"Запись на {fmt_dt(cancelled.start_at)} отменена.\n{refund_text(cancelled, due)}"
    if is_prepaid(cancelled) and due > 0:
        msg += "\nМастер переведёт деньги вручную и бот сообщит об этом 💸"
    await edit_or_send(callback, msg)
    await answer(callback)

    admin_text = f"❌ Клиент отменил запись\n\n{appointment_admin_card(cancelled)}"
    if is_prepaid(cancelled):
        admin_text += f"\n\nПо правилам вернуть: <b>{due} ₽</b>. После перевода нажмите кнопку."
        await notify_admin(bot, admin_text, refund_kb(cancelled, [due or cancelled.prepayment]))
    elif was_in_review:
        await notify_admin(bot, admin_text + "\n\n⚠️ Чек был на проверке. Если перевод пришёл, "
                                             "верните предоплату клиенту вручную.")
    else:
        await notify_admin(bot, admin_text + "\n\nПредоплаты не было.")


@router.callback_query(ApptCb.filter(F.action == "attend"))
async def attend(callback: CallbackQuery, callback_data: ApptCb, bot: Bot) -> None:
    appt = await _own_appt(callback, callback_data.id)
    if appt is None:
        return
    if appt.status != AppStatus.CONFIRMED:
        await answer(callback, f"Статус записи: {appt.status_label}", alert=True)
        return
    await repo.set_appointment_flags(appt.id, client_confirmed=True)
    await drop_markup(callback)
    await answer(callback, "Отлично, ждём вас! 💅")
    await send(bot, callback.from_user.id, f"Отлично, ждём вас {fmt_dt(appt.start_at)} 💅")
    if appt.admin_alert_sent:  # мастер уже получил тревогу — сообщим, что всё ок
        await notify_admin(bot, f"✅ {h(appt.client_name)} подтвердил(а) визит {fmt_dt(appt.start_at)}")
