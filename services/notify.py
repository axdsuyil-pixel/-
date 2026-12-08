"""
Безопасные вызовы Telegram API.

Любая отправка сообщений идёт через tg_call: он ловит ошибки, повторяет запрос
при RetryAfter и помечает клиента неактивным, если тот заблокировал бота.
"""
import asyncio
import logging
from typing import Any, Awaitable, Callable

from aiogram import Bot
from aiogram.exceptions import (TelegramAPIError, TelegramBadRequest, TelegramForbiddenError,
                                TelegramRetryAfter)
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

import config
from db import repo

logger = logging.getLogger(__name__)


class SendResult:
    OK = "ok"
    FORBIDDEN = "forbidden"
    ERROR = "error"


async def tg_call(func: Callable[..., Awaitable[Any]], *args, user_id: int | None = None,
                  **kwargs) -> tuple[str, Any]:
    """Вызывает метод бота с обработкой ошибок. Возвращает (статус, результат)."""
    for attempt in range(2):
        try:
            return SendResult.OK, await func(*args, **kwargs)
        except TelegramRetryAfter as e:
            logger.warning("Лимит Telegram, ждём %s c", e.retry_after)
            await asyncio.sleep(e.retry_after + 0.5)
        except TelegramForbiddenError:
            if user_id:
                try:
                    await repo.mark_inactive(user_id)
                except Exception:
                    logger.exception("Не удалось пометить пользователя %s неактивным", user_id)
            return SendResult.FORBIDDEN, None
        except TelegramBadRequest as e:
            logger.warning("Telegram BadRequest (%s): %s", getattr(func, "__name__", func), e)
            return SendResult.ERROR, None
        except TelegramAPIError as e:
            logger.error("Ошибка Telegram API: %s", e)
            if attempt == 0:
                await asyncio.sleep(1)
                continue
            return SendResult.ERROR, None
        except Exception:
            logger.exception("Неожиданная ошибка при обращении к Telegram")
            return SendResult.ERROR, None
    return SendResult.ERROR, None


async def send(bot: Bot, chat_id: int, text: str, **kwargs) -> Message | None:
    status, msg = await tg_call(bot.send_message, chat_id, text, user_id=chat_id, **kwargs)
    return msg if status == SendResult.OK else None


async def notify_admin(bot: Bot, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> Message | None:
    if not config.ADMIN_ID:
        logger.warning("ADMIN_ID не задан, уведомление мастеру не отправлено")
        return None
    return await send(bot, config.ADMIN_ID, text, reply_markup=reply_markup)


async def edit_or_send(callback: CallbackQuery, text: str,
                       reply_markup: InlineKeyboardMarkup | None = None) -> None:
    """Редактирует сообщение с кнопками, а если нельзя — присылает новое."""
    msg = callback.message
    if isinstance(msg, Message) and msg.text is not None:
        try:
            await msg.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                return
            logger.debug("Не удалось отредактировать сообщение: %s", e)
        except TelegramAPIError as e:
            logger.warning("Ошибка при редактировании: %s", e)
    await send(callback.bot, callback.from_user.id, text, reply_markup=reply_markup)


async def drop_markup(callback: CallbackQuery) -> None:
    """Убирает кнопки под сообщением (чтобы не нажали дважды)."""
    if isinstance(callback.message, Message):
        await tg_call(callback.message.edit_reply_markup, reply_markup=None)


async def answer(callback: CallbackQuery, text: str | None = None, alert: bool = False) -> None:
    await tg_call(callback.answer, text, show_alert=alert)
