"""Подписка на напоминание «Пора на коррекцию»."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from db import repo
from handlers.common import subscribe_question
from keyboards.callbacks import SubCb
from keyboards.client import BTN_SUB, subscribe_kb, unsubscribe_kb
from services.notify import answer, edit_or_send

router = Router(name="subscription")


@router.message(F.text == BTN_SUB)
async def subscription_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await repo.get_user(message.from_user.id)
    if user and user.subscribed:
        await message.answer("🔔 Вы подписаны: напомню, когда пора обновить маникюр.", reply_markup=unsubscribe_kb())
    else:
        await message.answer(subscribe_question(), reply_markup=subscribe_kb())


@router.callback_query(SubCb.filter())
async def subscription_change(callback: CallbackQuery, callback_data: SubCb) -> None:
    if callback_data.action == "yes":
        await repo.set_subscription(callback.from_user.id, True)
        text = ("Готово! Напомню, когда будет пора на коррекцию 💅\n"
                "Отписаться можно в любой момент: «🔔 Напоминания о коррекции».")
    elif callback_data.action == "no":
        await repo.set_subscription(callback.from_user.id, False)
        text = "Хорошо, не буду беспокоить 🙂 Передумаете — кнопка «🔔 Напоминания о коррекции»."
    else:
        await repo.set_subscription(callback.from_user.id, False)
        text = "🔕 Вы отписались от напоминаний. Вернуться можно через «🔔 Напоминания о коррекции»."
    await edit_or_send(callback, text)
    await answer(callback)
