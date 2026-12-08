"""Приём чеков: фото или документ от клиента → мастеру на проверку."""
import logging

from aiogram import Bot, F, Router
from aiogram.types import Message

import config
from db import repo
from keyboards.admin import payment_review_kb
from keyboards.client import book_now_kb
from services.notify import SendResult, tg_call
from services.texts import contact_line, fmt_dt, fmt_price, h

logger = logging.getLogger(__name__)
router = Router(name="payment")


@router.message(F.photo | F.document)
async def receipt(message: Message, bot: Bot) -> None:
    if message.photo:
        file_id, file_type = message.photo[-1].file_id, "photo"
    else:
        mime = message.document.mime_type or ""
        if not (mime.startswith("image/") or mime == "application/pdf"):
            await message.answer("Пришлите, пожалуйста, чек фото, скриншотом или PDF 📎")
            return
        file_id, file_type = message.document.file_id, "document"

    appt = await repo.latest_awaiting_payment(message.from_user.id)
    try:
        payment = await repo.add_receipt(appt.id, file_id, file_type) if appt else None
    except repo.TooManyReceipts:
        await message.answer("Чеки по этой записи уже у мастера 🙏 Если что-то не так, напишите мастеру: "
                             f"{h(contact_line())}")
        return
    if payment is None:
        await message.answer("Не нашла брони, которая ждёт оплату 🤔\nСначала запишитесь 👇",
                             reply_markup=book_now_kb())
        return

    await message.answer("Спасибо! Мастер проверит оплату и подтвердит запись 💅")

    # Отправляем мастеру чек (по file_id, без скачивания) с кнопками
    caption = (f"🧾 <b>Чек на проверку</b>\n\n"
               f"#{appt.id} · {h(appt.service.name)}\n"
               f"👤 {h(appt.client_name)}, {h(appt.client_phone)}\n"
               f"📅 {fmt_dt(appt.start_at)}\n"
               f"💳 Сумма предоплаты: <b>{fmt_price(appt.prepayment)}</b>")
    if not config.ADMIN_ID:
        logger.error("ADMIN_ID не задан — чек некому отправить")
        return
    send_fn = bot.send_photo if file_type == "photo" else bot.send_document
    status, _ = await tg_call(send_fn, config.ADMIN_ID, file_id, caption=caption,
                              reply_markup=payment_review_kb(payment.id))
    if status != SendResult.OK:
        logger.error("Не удалось отправить чек мастеру (payment #%s)", payment.id)
