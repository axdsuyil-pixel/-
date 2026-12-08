"""Точка входа: python bot.py"""
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

import config
from db import repo
from db.database import close_db, init_db
from handlers import setup_routers
from handlers.middlewares import PrivateOnlyMiddleware, ThrottleMiddleware, UserMiddleware
from scheduler.jobs import setup_scheduler
from services.notify import notify_admin, tg_call

logger = logging.getLogger("bot")


def setup_logging() -> None:
    config.LOG_FILE.parent.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    file_handler = RotatingFileHandler(config.LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers[:] = [file_handler, console]
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    throttle = ThrottleMiddleware()
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(PrivateOnlyMiddleware())
        observer.outer_middleware(throttle)
        observer.outer_middleware(UserMiddleware())
    dp.include_router(setup_routers())
    return dp


async def set_commands(bot: Bot) -> None:
    client_cmds = [BotCommand(command="start", description="Главное меню"),
                   BotCommand(command="help", description="Что умеет бот"),
                   BotCommand(command="privacy", description="Мои данные и отзыв согласия")]
    admin_cmds = client_cmds + [
        BotCommand(command="today", description="Записи на сегодня"),
        BotCommand(command="week", description="Записи на неделю"),
        BotCommand(command="unpaid", description="Неоплаченные брони"),
        BotCommand(command="cancel", description="Отменить запись"),
        BotCommand(command="noshow", description="Отметить неявку"),
        BotCommand(command="refund", description="Отметить возврат"),
        BotCommand(command="broadcast", description="Рассылка «Пора на коррекцию»"),
        BotCommand(command="stats", description="Статистика за месяц"),
    ]
    await tg_call(bot.set_my_commands, client_cmds, scope=BotCommandScopeDefault())
    if config.ADMIN_ID:
        await tg_call(bot.set_my_commands, admin_cmds, scope=BotCommandScopeChat(chat_id=config.ADMIN_ID))


async def main() -> None:
    setup_logging()
    if not config.BOT_TOKEN:
        logger.error("BOT_TOKEN не задан. Скопируйте .env.example в .env и укажите токен.")
        sys.exit(1)
    if not config.ADMIN_ID:
        logger.warning("ADMIN_ID не задан — чеки и уведомления мастеру отправляться не будут!")

    await init_db()
    await repo.sync_services()

    session = None
    if config.PROXY:
        logger.info("Подключение к Telegram через прокси %s", config.PROXY)
        session = AiohttpSession(proxy=config.PROXY)
    bot = Bot(token=config.BOT_TOKEN, session=session,
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = create_dispatcher()
    scheduler = setup_scheduler(bot)

    async def on_startup() -> None:
        await set_commands(bot)
        scheduler.start()
        await notify_admin(bot, "✅ Бот запущен. Команды мастера: /admin")

    async def on_shutdown() -> None:
        scheduler.shutdown(wait=False)
        logger.info("Бот остановлен")

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    try:
        # Проверяем токен и связь с Telegram до запуска
        try:
            me = await bot.get_me()
        except TelegramUnauthorizedError:
            logger.error("Telegram отклонил BOT_TOKEN. Проверьте токен в .env (@BotFather → /mybots).")
            return
        except TelegramNetworkError as e:
            logger.error("Нет связи с api.telegram.org: %s. Проверьте интернет/прокси.", e)
            return
        logger.info("Бот @%s запускается…", me.username)
        await tg_call(bot.delete_webhook, drop_pending_updates=False)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        await close_db()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
