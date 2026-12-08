"""Команды и кнопки мастера (доступны только ADMIN_ID)."""
import logging
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from db import repo
from db.models import AppStatus, PrepayStatus
from handlers.filters import IsAdmin
from keyboards.admin import (admin_cancel_kb, appointments_pick_kb, broadcast_confirm_kb, refund_kb)
from keyboards.callbacks import AdminCb, PayCb, RefundCb
from keyboards.client import book_now_kb
from services.broadcast import run_broadcast
from services.notify import SendResult, answer, edit_or_send, send, tg_call
from services.policy import is_prepaid, late_refund
from services.texts import (appointment_admin_card, appointment_short, fmt_day, fmt_dt, h)
from services.timeutil import now

logger = logging.getLogger(__name__)

router = Router(name="admin")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

foreign_router = Router(name="admin_foreign")

ADMIN_HELP = (
    "<b>Команды мастера</b>\n"
    "/today — записи на сегодня\n"
    "/week — записи на 7 дней\n"
    "/unpaid — брони без оплаты или на проверке\n"
    "/cancel — отменить запись\n"
    "/noshow — отметить неявку\n"
    "/refund — отметить возврат предоплаты\n"
    "/broadcast — рассылка «Пора на коррекцию»\n"
    "/stats — статистика за месяц"
)
LIST_STATUSES = AppStatus.BLOCKING + (AppStatus.NO_SHOW,)


@router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    await message.answer(ADMIN_HELP)


# ---------------------------------------------------------------------------
# Списки
# ---------------------------------------------------------------------------
@router.message(Command("today"))
async def cmd_today(message: Message) -> None:
    start = now().replace(hour=0, minute=0, second=0)
    appts = await repo.appointments_between(start, start + timedelta(days=1), LIST_STATUSES)
    if not appts:
        await message.answer(f"📅 Сегодня, {fmt_day(start.date())}: записей нет")
        return
    body = "\n".join(appointment_short(a) for a in appts)
    await message.answer(f"📅 <b>Сегодня, {fmt_day(start.date())}</b>\n\n{body}")


@router.message(Command("week"))
async def cmd_week(message: Message) -> None:
    start = now().replace(hour=0, minute=0, second=0)
    appts = await repo.appointments_between(start, start + timedelta(days=7), LIST_STATUSES)
    if not appts:
        await message.answer("📅 На ближайшие 7 дней записей нет")
        return
    parts, current_day = ["📅 <b>Записи на 7 дней</b>"], None
    for a in appts:
        if a.start_at.date() != current_day:
            current_day = a.start_at.date()
            parts.append(f"\n<b>{fmt_day(current_day)}</b>")
        parts.append(appointment_short(a))
    await _answer_long(message, "\n".join(parts))


@router.message(Command("unpaid"))
async def cmd_unpaid(message: Message) -> None:
    appts = await repo.unpaid_appointments()
    if not appts:
        await message.answer("Неоплаченных броней нет ✨")
        return
    lines = ["⏳ <b>Ждут чек или проверку</b>\n"]
    for a in appts:
        hold = f", бронь до {a.hold_until:%H:%M}" if a.status == AppStatus.PENDING_PAYMENT and a.hold_until else ""
        lines.append(f"{fmt_dt(a.start_at)} — {h(a.client_name)} ({h(a.client_phone)})\n"
                     f"   #{a.id} · {h(a.service.name)} · {a.prepayment} ₽ · {a.status_label}{hold}")
    await _answer_long(message, "\n".join(lines))


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    st = await repo.month_stats()
    last = await repo.last_broadcast()
    last_text = f"{last.started_at:%d.%m.%Y %H:%M} ({'авто' if last.kind == 'auto' else 'вручную'})" if last else "ещё не было"
    await message.answer(
        f"📊 <b>Статистика за {now():%m.%Y}</b>\n\n"
        f"👥 Клиентов в боте: {st.users}\n"
        f"🔔 Подписчиков на рассылку: {st.subscribers}\n\n"
        f"💅 Визитов состоялось: {st.visits}\n"
        f"📅 Ещё впереди (подтверждены): {st.upcoming}\n"
        f"💰 Выручка за визиты: {st.revenue_visits} ₽\n"
        f"💰 Удержанные предоплаты: {st.kept_prepayments} ₽\n\n"
        f"❌ Отмен: {st.cancellations}\n"
        f"⌛ Броней без оплаты: {st.unpaid_expired}\n"
        f"🙈 Неявок: {st.no_shows}\n"
        f"💸 Возвратов: {st.refunds} на {st.refunds_sum} ₽\n\n"
        f"📣 Последняя рассылка: {last_text}"
    )


async def _answer_long(message: Message, text: str) -> None:
    """Telegram ограничивает сообщение 4096 символами — режем по строкам."""
    chunk = ""
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 4000:
            await message.answer(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await message.answer(chunk)


# ---------------------------------------------------------------------------
# Проверка оплаты
# ---------------------------------------------------------------------------
async def _mark_review_message(callback: CallbackQuery, note: str) -> None:
    """Дописывает итог под чеком и убирает кнопки."""
    msg = callback.message
    if msg is None:
        return
    base = msg.html_text if (msg.caption or msg.text) else ""
    if msg.caption is not None:
        await tg_call(msg.edit_caption, caption=f"{base}\n\n{note}", reply_markup=None)
    else:
        await tg_call(msg.edit_text, f"{base}\n\n{note}", reply_markup=None)


@router.callback_query(PayCb.filter(F.action == "ok"))
async def payment_ok(callback: CallbackQuery, callback_data: PayCb, bot: Bot) -> None:
    res = await repo.approve_payment(callback_data.id)
    if res.code == "not_found":
        await answer(callback, "Платёж не найден", alert=True)
        return
    if res.code == "already":
        await answer(callback, "Запись уже подтверждена", alert=True)
        await _mark_review_message(callback, "✅ Уже подтверждено")
        return
    if res.code == "cancelled":
        await answer(callback, f"Запись уже {res.appt.status_label}", alert=True)
        await _mark_review_message(callback, f"⚠️ Запись {res.appt.status_label}")
        return
    appt = res.appt
    await _mark_review_message(callback, f"✅ Оплата получена ({now():%d.%m %H:%M})")
    await answer(callback, "Запись подтверждена")
    status, _ = await tg_call(bot.send_message, appt.user_id,
                              f"Запись подтверждена! Ждём вас {fmt_dt(appt.start_at)} 💅",
                              user_id=appt.user_id)
    if status != SendResult.OK:
        await send(bot, callback.from_user.id, f"⚠️ Не удалось написать клиенту #{appt.id} (возможно, бот заблокирован)")


@router.callback_query(PayCb.filter(F.action == "no"))
async def payment_no(callback: CallbackQuery, callback_data: PayCb, bot: Bot) -> None:
    res = await repo.reject_payment(callback_data.id)
    if res.code == "not_found":
        await answer(callback, "Платёж не найден", alert=True)
        return
    if res.code != "ok":
        await answer(callback, f"Запись: {res.appt.status_label}", alert=True)
        await _mark_review_message(callback, f"ℹ️ Запись {res.appt.status_label}")
        return
    appt = res.appt
    until = f" до {appt.hold_until:%H:%M}" if appt.hold_until and appt.status == AppStatus.PENDING_PAYMENT else ""
    await _mark_review_message(callback, f"❌ Оплата не найдена — клиента попросили проверить перевод")
    await answer(callback, "Клиенту отправлена просьба прислать чек ещё раз")
    await send(bot, appt.user_id,
               "Мастер пока не видит оплату 🙏\nПроверьте, пожалуйста, перевод и пришлите чек ещё раз.\n"
               f"Бронь держится{until}.")


# ---------------------------------------------------------------------------
# Возвраты
# ---------------------------------------------------------------------------
@router.callback_query(RefundCb.filter())
async def refund_mark(callback: CallbackQuery, callback_data: RefundCb, bot: Bot) -> None:
    res = await repo.record_refund(callback_data.id, callback_data.amount)
    if not res.ok:
        await answer(callback, res.reason, alert=True)
        return
    appt = res.appt
    note = f"💸 Отмечено: вернули {appt.refund_amount} ₽" if appt.refund_amount else "💰 Отмечено: предоплата осталась у мастера"
    msg = callback.message
    if msg is not None and msg.text:
        await tg_call(msg.edit_text, f"{msg.html_text}\n\n{note}", reply_markup=None)
    await answer(callback, "Записано в историю")
    if appt.refund_amount:
        await send(bot, appt.user_id, f"Мастер вернул предоплату {appt.refund_amount} ₽ 💸\n"
                                      "Проверьте, пожалуйста, поступление.")


@router.message(Command("refund"))
async def cmd_refund(message: Message) -> None:
    appts = await repo.refundable()
    if not appts:
        await message.answer("Нет отменённых записей с предоплатой, ожидающих решения по возврату ✨")
        return
    await message.answer("💸 Выберите запись, по которой вы вернули предоплату:",
                         reply_markup=appointments_pick_kb(appts, "refund_pick"))


@router.callback_query(AdminCb.filter(F.action == "refund_pick"))
async def refund_pick(callback: CallbackQuery, callback_data: AdminCb) -> None:
    appt = await repo.get_appointment(callback_data.id)
    if appt is None:
        await answer(callback, "Запись не найдена", alert=True)
        return
    amounts = [appt.prepayment] + ([appt.refund_due] if 0 < appt.refund_due < appt.prepayment else [])
    await edit_or_send(callback, f"{appointment_admin_card(appt)}\nСтатус: {appt.status_label}\n\n"
                                 "Сколько вы вернули?", refund_kb(appt, amounts))
    await answer(callback)


# ---------------------------------------------------------------------------
# Отмена мастером
# ---------------------------------------------------------------------------
@router.message(Command("cancel"))
async def cmd_cancel(message: Message) -> None:
    appts = await repo.upcoming_active()
    if not appts:
        await message.answer("Активных записей нет")
        return
    await message.answer("Какую запись отменить?", reply_markup=appointments_pick_kb(appts, "cancel_pick"))


@router.callback_query(AdminCb.filter(F.action == "cancel_pick"))
async def cancel_pick(callback: CallbackQuery, callback_data: AdminCb) -> None:
    appt = await repo.get_appointment(callback_data.id)
    if appt is None or appt.status not in AppStatus.ACTIVE:
        await answer(callback, "Запись уже неактивна", alert=True)
        return
    await edit_or_send(callback, f"{appointment_admin_card(appt)}\nСтатус: {appt.status_label}",
                       admin_cancel_kb(appt, is_prepaid(appt)))
    await answer(callback)


@router.callback_query(AdminCb.filter(F.action.in_({"cancel_refund", "cancel_keep", "cancel_plain"})))
async def cancel_do(callback: CallbackQuery, callback_data: AdminCb, bot: Bot) -> None:
    appt = await repo.get_appointment(callback_data.id)
    if appt is None:
        await answer(callback, "Запись не найдена", alert=True)
        return
    prepaid = is_prepaid(appt)
    refund = appt.prepayment if callback_data.action == "cancel_refund" and prepaid else 0
    cancelled = await repo.cancel_appointment(appt.id, AppStatus.CANCELLED_MASTER, "отменил мастер", refund_due=refund)
    if cancelled is None:
        await answer(callback, "Запись уже неактивна", alert=True)
        return
    client_text = f"😔 К сожалению, мастер отменил запись на {fmt_dt(cancelled.start_at)}."
    if prepaid:
        await repo.record_refund(cancelled.id, refund)
        if refund:
            client_text += f"\nПредоплата {refund} ₽ возвращена 💸"
            note = f"Отменено, отмечен возврат {refund} ₽"
        else:
            client_text += "\nПо вопросам предоплаты свяжитесь с мастером."
            note = "Отменено, предоплата осталась у мастера"
    else:
        note = "Отменено"
    client_text += "\nЗаписаться на другое время 👇"
    await edit_or_send(callback, f"{appointment_admin_card(cancelled)}\n\n✅ {note}")
    await answer(callback, note)
    await send(bot, cancelled.user_id, client_text, reply_markup=book_now_kb())


# ---------------------------------------------------------------------------
# Неявка
# ---------------------------------------------------------------------------
@router.message(Command("noshow"))
async def cmd_noshow(message: Message) -> None:
    appts = await repo.recent_for_no_show()
    if not appts:
        await message.answer("Нет прошедших подтверждённых визитов за последние 3 дня")
        return
    await message.answer("Кто не пришёл?", reply_markup=appointments_pick_kb(appts, "noshow"))


@router.callback_query(AdminCb.filter(F.action == "noshow"))
async def noshow_do(callback: CallbackQuery, callback_data: AdminCb) -> None:
    appt = await repo.get_appointment(callback_data.id)
    if appt is None:
        await answer(callback, "Запись не найдена", alert=True)
        return
    due = late_refund(appt) if is_prepaid(appt) else 0
    marked = await repo.mark_no_show(appt.id, due)
    if marked is None:
        await answer(callback, f"Нельзя: запись {appt.status_label}", alert=True)
        return
    if is_prepaid(marked) and due > 0:
        await edit_or_send(callback, f"{appointment_admin_card(marked)}\n\n🙈 Отмечена неявка.\n"
                                     f"По правилам клиенту положено вернуть {due} ₽.", refund_kb(marked, [due]))
    else:
        if is_prepaid(marked):
            await repo.record_refund(marked.id, 0)
        await edit_or_send(callback, f"{appointment_admin_card(marked)}\n\n🙈 Отмечена неявка, предоплата осталась у мастера.")
    await answer(callback, "Неявка отмечена")


# ---------------------------------------------------------------------------
# Рассылка
# ---------------------------------------------------------------------------
@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message) -> None:
    subs = await repo.active_subscribers()
    await message.answer(f"📣 Отправить «Пора на коррекцию» сейчас?\nПодписчиков: {len(subs)} "
                         f"(тем, у кого был визит за последние дни, не отправим).",
                         reply_markup=broadcast_confirm_kb())


@router.callback_query(AdminCb.filter(F.action == "bc_no"))
async def broadcast_no(callback: CallbackQuery) -> None:
    await edit_or_send(callback, "Рассылка отменена")
    await answer(callback)


@router.callback_query(AdminCb.filter(F.action == "bc_go"))
async def broadcast_go(callback: CallbackQuery, bot: Bot) -> None:
    await answer(callback, "Начинаю рассылку…")
    await edit_or_send(callback, "📣 Рассылка идёт…")
    report = await run_broadcast(bot, kind="manual")
    await edit_or_send(callback, f"📣 <b>Рассылка завершена</b>\n"
                                 f"✅ Отправлено: {report.sent}\n"
                                 f"⚠️ Ошибок: {report.failed}\n"
                                 f"⏭ Пропущено: {report.skipped}")


# ---------------------------------------------------------------------------
# Кнопки мастера, нажатые кем-то другим
# ---------------------------------------------------------------------------
@foreign_router.callback_query(PayCb.filter())
@foreign_router.callback_query(RefundCb.filter())
@foreign_router.callback_query(AdminCb.filter())
async def not_admin(callback: CallbackQuery) -> None:
    await answer(callback, "Эта кнопка только для мастера", alert=True)
