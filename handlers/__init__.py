"""Сборка всех роутеров. Порядок важен: кнопки меню и команды — раньше ввода в FSM."""
from aiogram import Router

from handlers import admin, booking, common, errors, my_appointments, payment, price, privacy, subscription


def setup_routers() -> Router:
    root = Router(name="root")
    root.include_routers(
        errors.router,
        common.router,          # /start, кнопки главного меню
        privacy.router,         # /privacy — отзыв согласия (в любом шаге записи)
        admin.router,           # команды и кнопки мастера (только ADMIN_ID)
        admin.foreign_router,   # чужие нажатия на кнопки мастера
        price.router,
        booking.router,
        my_appointments.router,
        subscription.router,
        payment.router,         # чеки (фото/документ)
        common.fallback_router, # всё остальное
    )
    return root
