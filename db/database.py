"""Подключение к SQLite через SQLAlchemy (async + aiosqlite)."""
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import config
from db.models import Base

logger = logging.getLogger(__name__)

engine = create_async_engine(
    config.DATABASE_URL, echo=False,
    connect_args={"timeout": 30} if config.DATABASE_URL.startswith("sqlite") else {},
)
# expire_on_commit=False — объекты можно читать после закрытия сессии
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def init_db() -> None:
    """Создаёт таблицы, если их ещё нет."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("База данных готова: %s", config.DATABASE_URL)


async def close_db() -> None:
    await engine.dispose()
