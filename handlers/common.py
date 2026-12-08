"""Старт, главное меню, контакты и «всё остальное»."""
from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

import config
from db import repo
from db.models import User
from keyboards.client import BTN_CONTACTS, main_menu, subscribe_kb
from services.texts import contacts_text, h

router = Router(name="common")
fallback_router = Router(name="fallback")


def subscribe_question() -> str:
    weeks = config.BROADCAST_INTERVAL_DAYS // 7
    return f"Хотите получать напоминание, когда пора обновить маникюр? Раз в {weeks} недели 🔔"


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, db_user: User | None = None) -> None:
    await state.clear()
    await message.answer(
        f"Привет! Я бот мастера маникюра {h(config.MASTER_NAME)} 💅\n"
        "Помогу записаться, напомню о визите и подскажу, когда пора на коррекцию.\n\n"
        "Выберите, что нужно 👇",
        reply_markup=main_menu(),
    )
    # При первом запуске спрашиваем согласие на рассылку
    if db_user is not None and not db_user.subscribe_asked:
        await repo.update_user(message.from_user.id, subscribe_asked=True)
        await message.answer(subscribe_question(), reply_markup=subscribe_kb())


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    text = ("Я помогу записаться к мастеру 💅\n\n"
            "📅 Записаться — выбрать услугу, дату и время\n"
            "🗓 Мои записи — посмотреть, перенести или отменить\n"
            "💅 Прайс — услуги и цены\n"
            "🔔 Напоминания — подписка на напоминание о коррекции\n"
            "/privacy — ваши данные и отзыв согласия")
    if message.from_user.id == config.ADMIN_ID:
        text += "\n\nКоманды мастера: /admin"
    await message.answer(text, reply_markup=main_menu())


@router.message(F.text == BTN_CONTACTS)
async def show_contacts(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(contacts_text(), reply_markup=main_menu(), disable_web_page_preview=True)


@fallback_router.message(StateFilter(None))
async def fallback(message: Message) -> None:
    await message.answer("Выберите действие в меню 👇", reply_markup=main_menu())
