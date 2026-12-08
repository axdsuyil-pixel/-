"""Мидлвари: только личные чаты, защита от флуда, сохранение пользователя в БД."""
import logging
import time
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Chat, TelegramObject, User as TgUser

import config
from db import repo

logger = logging.getLogger(__name__)


class PrivateOnlyMiddleware(BaseMiddleware):
    """Бот работает только в личке. В группах молчит: иначе команды мастера
    показали бы записи и телефоны клиентов всем участникам чата."""

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: dict[str, Any]) -> Any:
        chat: Chat | None = data.get("event_chat")
        if chat is not None and chat.type != "private":
            return None
        return await handler(event, data)


class ThrottleMiddleware(BaseMiddleware):
    """Не больше RATE_LIMIT_EVENTS событий от одного человека за RATE_LIMIT_SECONDS.
    Лишнее молча пропускаем (мастера не ограничиваем)."""

    def __init__(self) -> None:
        self._hits: dict[int, deque[float]] = defaultdict(deque)
        self._warned: dict[int, float] = {}

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: dict[str, Any]) -> Any:
        tg_user: TgUser | None = data.get("event_from_user")
        if tg_user is None or tg_user.id == config.ADMIN_ID:
            return await handler(event, data)
        ts = time.monotonic()
        hits = self._hits[tg_user.id]
        while hits and ts - hits[0] > config.RATE_LIMIT_SECONDS:
            hits.popleft()
        if len(hits) >= config.RATE_LIMIT_EVENTS:
            if ts - self._warned.get(tg_user.id, 0) > 60:
                self._warned[tg_user.id] = ts
                logger.warning("Флуд от пользователя %s — лишние сообщения пропускаются", tg_user.id)
            return None
        hits.append(ts)
        if len(self._hits) > 10_000:  # не копим память по давно ушедшим пользователям
            for uid in [u for u, d in self._hits.items() if not d or ts - d[-1] > config.RATE_LIMIT_SECONDS]:
                self._hits.pop(uid, None)
        return await handler(event, data)


class UserMiddleware(BaseMiddleware):
    """Сохраняет/обновляет пользователя в БД при каждом сообщении и нажатии."""

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: dict[str, Any]) -> Any:
        tg_user: TgUser | None = data.get("event_from_user")
        if tg_user and not tg_user.is_bot:
            try:
                data["db_user"] = await repo.upsert_user(tg_user.id, tg_user.username, tg_user.first_name)
            except Exception:
                logger.exception("Не удалось сохранить пользователя %s", tg_user.id)
                data["db_user"] = None
        return await handler(event, data)
