"""
Фоновые задачи (APScheduler):
- каждую минуту: снять просроченные брони, отправить напоминания, отметить прошедшие визиты;
- каждые 15 минут: проверить, не пора ли авторассылка «Пора на коррекцию».
Все состояния (флаги напоминаний, окна рассылки) хранятся в БД, поэтому перезапуск ничего не ломает.
"""
import logging
from datetime import datetime, timedelta

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

import config
from db import repo
from keyboards.client import book_now_kb, reminder_kb
from services.broadcast import check_auto_broadcast
from services.notify import notify_admin, send
from services.texts import fmt_dt, h
from services.timeutil import TZ, now

logger = logging.getLogger(__name__)


async def expire_holds_job(bot: Bot) -> None:
    try:
        expired = await repo.expire_holds()
    except Exception:
        logger.exception("Ошибка при снятии просроченных броней")
        return
    for appt in expired:
        await send(bot, appt.user_id, "⌛ Время брони истекло, выберите слот снова.", reply_markup=book_now_kb())
        await notify_admin(bot, f"⌛ Бронь #{appt.id} снята: чек не пришёл\n"
                                f"{h(appt.client_name)} · {h(appt.service.name)} · {fmt_dt(appt.start_at)}")


async def reminders_job(bot: Bot) -> None:
    """Напоминания только для записей с подтверждённой предоплатой (статус confirmed)."""
    try:
        appts = await repo.confirmed_starting_within(config.REMINDER_FIRST_HOURS)
    except Exception:
        logger.exception("Ошибка при выборке записей для напоминаний")
        return
    ts = now()
    for appt in appts:
        try:
            hours_left = (appt.start_at - ts).total_seconds() / 3600
            place = f"\n📍 {h(config.ADDRESS)}"
            if hours_left <= config.REMINDER_SECOND_HOURS:
                if not appt.remind_second_sent:
                    await send(bot, appt.user_id,
                               f"⏰ Через {config.REMINDER_SECOND_HOURS} ч ждём вас: {h(appt.service.name)}, "
                               f"{appt.start_at:%H:%M} 💅{place}", reply_markup=reminder_kb(appt.id))
                    await repo.set_appointment_flags(appt.id, remind_second_sent=True, remind_first_sent=True)
            elif not appt.remind_first_sent:
                await send(bot, appt.user_id,
                           f"🔔 Напоминаем о записи: {h(appt.service.name)}, {fmt_dt(appt.start_at)} 💅{place}\n"
                           "Подтвердите, пожалуйста, что придёте:", reply_markup=reminder_kb(appt.id))
                await repo.set_appointment_flags(appt.id, remind_first_sent=True)

            # Клиент не нажал «Буду» за N часов до визита — сообщаем мастеру.
            # Только если первое напоминание ушло раньше и у клиента было время ответить
            # (запись создана не позже чем за N+1 ч до визита).
            if (hours_left <= config.ADMIN_NO_CONFIRM_ALERT_HOURS and appt.remind_first_sent
                    and not appt.client_confirmed and not appt.admin_alert_sent
                    and appt.created_at <= appt.start_at - timedelta(hours=config.ADMIN_NO_CONFIRM_ALERT_HOURS + 1)):
                await notify_admin(bot, f"⚠️ Клиент не подтвердил визит\n"
                                        f"{h(appt.client_name)}, {h(appt.client_phone)}\n"
                                        f"{h(appt.service.name)} · {fmt_dt(appt.start_at)}")
                await repo.set_appointment_flags(appt.id, admin_alert_sent=True)
        except Exception:
            logger.exception("Ошибка напоминания по записи #%s", appt.id)


async def complete_visits_job() -> None:
    try:
        n = await repo.complete_past_visits()
        if n:
            logger.info("Отмечено прошедших визитов: %d", n)
    except Exception:
        logger.exception("Ошибка при отметке прошедших визитов")


async def auto_broadcast_job(bot: Bot) -> None:
    try:
        await check_auto_broadcast(bot)
    except Exception:
        logger.exception("Ошибка авторассылки")


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=TZ)
    start = datetime.now(TZ) + timedelta(seconds=5)
    common = dict(max_instances=1, coalesce=True, replace_existing=True, misfire_grace_time=60)
    scheduler.add_job(expire_holds_job, "interval", minutes=1, args=[bot], id="expire_holds",
                      next_run_time=start, **common)
    scheduler.add_job(reminders_job, "interval", minutes=1, args=[bot], id="reminders",
                      next_run_time=start, **common)
    scheduler.add_job(complete_visits_job, "interval", minutes=5, id="complete_visits",
                      next_run_time=start, **common)
    scheduler.add_job(auto_broadcast_job, "interval", minutes=15, args=[bot], id="auto_broadcast",
                      next_run_time=start + timedelta(seconds=10), **common)
    return scheduler
