"""Прайс-лист: категории → услуги → карточка услуги."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import config
from db import repo
from keyboards.callbacks import CatCb, NavCb, SvcCb
from keyboards.client import BTN_PRICE, categories_kb, service_card_kb, services_kb
from services.notify import answer, edit_or_send
from services.texts import fmt_duration, fmt_price, h, promo_text, service_line

router = Router(name="price")

CATEGORY_TITLES = {c["code"]: c["title"] for c in config.CATEGORIES}


@router.message(F.text == BTN_PRICE)
async def show_price(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("💅 <b>Прайс</b>\nВыберите категорию:", reply_markup=categories_kb("price"))


@router.callback_query(NavCb.filter(F.to == "cats_price"))
async def back_to_categories(callback: CallbackQuery) -> None:
    await edit_or_send(callback, "💅 <b>Прайс</b>\nВыберите категорию:", categories_kb("price"))
    await answer(callback)


@router.callback_query(CatCb.filter(F.mode == "price"))
async def show_category(callback: CallbackQuery, callback_data: CatCb) -> None:
    services = await repo.get_services(category=callback_data.code)
    title = CATEGORY_TITLES.get(callback_data.code, "Услуги")
    lines = [f"<b>{h(title)}</b>", ""] + [f"• {service_line(s)}" for s in services]
    if callback_data.code == "design":
        lines += ["", "Дизайн добавляется к маникюру или наращиванию."]
    promo = promo_text()
    if promo:
        lines += ["", promo]
    lines += ["", "Нажмите на услугу, чтобы узнать подробнее 👇"]
    await edit_or_send(callback, "\n".join(lines), services_kb(services, "price"))
    await answer(callback)


@router.callback_query(SvcCb.filter(F.mode == "price"))
async def show_service(callback: CallbackQuery, callback_data: SvcCb) -> None:
    svc = await repo.get_service(callback_data.id)
    if svc is None or not svc.is_active:
        await answer(callback, "Услуга больше недоступна", alert=True)
        return
    if svc.bookable:
        text = (f"💅 <b>{h(svc.name)}</b>\n\n{h(svc.description)}\n\n"
                f"💰 {fmt_price(svc.price)}\n⏱ {fmt_duration(svc.duration_min)}")
        if svc.prepayment:
            text += f"\n💳 Бронь {fmt_price(svc.prepayment)}" + (" (для новеньких)" if config.PREPAYMENT_ONLY_FOR_NEW else "")
    else:
        cost = "бесплатно" if svc.price == 0 else f"+{fmt_price(svc.price)} к основной услуге"
        text = (f"✨ <b>{h(svc.name)}</b>\n\n{h(svc.description)}\n\n💰 {cost}\n"
                f"Запишитесь на основную услугу и расскажите о дизайне на месте или пришлите пример {h(config.CONTACT_TELEGRAM)}.")
    await edit_or_send(callback, text, service_card_kb(svc))
    await answer(callback)
