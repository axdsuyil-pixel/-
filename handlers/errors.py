"""Глобальный обработчик ошибок: логирует и вежливо отвечает пользователю."""
import logging

from aiogram import Router
from aiogram.types import ErrorEvent

from services.notify import tg_call

logger = logging.getLogger(__name__)
router = Router(name="errors")

SORRY = "Ой, что-то пошло не так 🙈 Попробуйте ещё раз чуть позже."


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    logger.exception("Ошибка при обработке апдейта %s", event.update.update_id, exc_info=event.exception)
    upd = event.update
    if upd.callback_query:
        await tg_call(upd.callback_query.answer, SORRY, show_alert=True)
    elif upd.message:
        await tg_call(upd.message.answer, SORRY)
    return True
