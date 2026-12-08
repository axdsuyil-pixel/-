"""Рассылка «Пора на коррекцию»: ручная и автоматическая раз в BROADCAST_INTERVAL_DAYS дней."""
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from aiogram import Bot

import config
from db import repo
from keyboards.client import broadcast_kb
from services.notify import SendResult, notify_admin, tg_call
from services.texts import h
from services.timeutil import now

logger = logging.getLogger(__name__)
_lock = asyncio.Lock()  # не даём двум рассылкам идти одновременно


@dataclass
class BroadcastReport:
    sent: int = 0
    failed: int = 0
    skipped: int = 0


def broadcast_text(name: str | None, last_service: str | None) -> str:
    hello = f"Привет, {h(name)}!" if name else "Привет!"
    weeks = config.BROADCAST_INTERVAL_DAYS // 7
    if last_service:
        body = (f"Прошло {weeks} недели с вашего последнего визита ({h(last_service)}) 💅 "
                "Пора освежить покрытие. Записаться?")
    else:
        body = f"Прошло {weeks} недели с вашего последнего маникюра 💅 Пора освежить покрытие. Записаться?"
    return f"{hello} {body}"


async def run_broadcast(bot: Bot, kind: str = "manual", scheduled_for: datetime | None = None) -> BroadcastReport:
    report = BroadcastReport()
    async with _lock:
        broadcast_id = await repo.create_broadcast(kind, scheduled_for)
        users = await repo.active_subscribers()
        logger.info("Рассылка #%s (%s): подписчиков %d", broadcast_id, kind, len(users))
        for user in users:
            try:
                if await repo.has_recent_or_upcoming_visit(user.telegram_id, config.BROADCAST_SKIP_RECENT_DAYS):
                    report.skipped += 1
                    continue
                text = broadcast_text(user.name or user.first_name, await repo.last_service_name(user.telegram_id))
            except Exception:
                logger.exception("Ошибка БД при подготовке рассылки для %s", user.telegram_id)
                report.failed += 1
                continue

            status, _ = await tg_call(bot.send_message, user.telegram_id, text,
                                      reply_markup=broadcast_kb(), user_id=user.telegram_id)
            if status == SendResult.OK:
                report.sent += 1
                try:
                    await repo.update_user(user.telegram_id, last_broadcast_at=now())
                except Exception:
                    logger.exception("Не удалось записать дату рассылки для %s", user.telegram_id)
            else:
                report.failed += 1  # FORBIDDEN: пользователь уже помечен неактивным в tg_call
            await asyncio.sleep(config.BROADCAST_SEND_DELAY)
        await repo.finish_broadcast(broadcast_id, report.sent, report.failed, report.skipped)
    logger.info("Рассылка #%s завершена: %s", broadcast_id, report)
    return report


def current_slot(ts: datetime) -> datetime | None:
    """Начало текущего «окна» авторассылки: FIRST_RUN + k * INTERVAL (или None, если рано)."""
    first = datetime.strptime(config.BROADCAST_FIRST_RUN, "%Y-%m-%d %H:%M")
    if ts < first:
        return None
    interval = timedelta(days=config.BROADCAST_INTERVAL_DAYS)
    return first + ((ts - first) // interval) * interval


async def check_auto_broadcast(bot: Bot) -> None:
    """Вызывается планировщиком. Окна хранятся в БД, поэтому расписание переживает перезапуск."""
    slot = current_slot(now())
    if slot is None or await repo.auto_broadcast_exists(slot):
        return
    report = await run_broadcast(bot, kind="auto", scheduled_for=slot)
    await notify_admin(bot, f"📣 Авторассылка «Пора на коррекцию»\n"
                            f"✅ Отправлено: {report.sent}\n⚠️ Ошибок: {report.failed}\n⏭ Пропущено: {report.skipped}")
