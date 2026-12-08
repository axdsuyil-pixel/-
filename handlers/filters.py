from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

import config


class IsAdmin(BaseFilter):
    """Пропускает только мастера (ADMIN_ID из .env)."""

    async def __call__(self, event: Message | CallbackQuery) -> bool:
        return bool(event.from_user) and config.ADMIN_ID != 0 and event.from_user.id == config.ADMIN_ID
