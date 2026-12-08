"""Расчёт цены записи: услуга + наценка за окно − скидка новичкам; размер брони."""
from dataclasses import dataclass
from datetime import date, datetime

import config
from db import repo
from db.models import Service
from services.slots import slot_surcharge


@dataclass
class Quote:
    base: int          # цена услуги
    surcharge: int     # наценка за окно
    discount: int      # скидка, ₽
    total: int         # итого к оплате за визит
    prepayment: int    # бронь (0 — не нужна)
    is_new: bool


def discount_active(visit_day: date) -> bool:
    if not config.NEW_CLIENT_DISCOUNT_PERCENT or not config.NEW_CLIENT_DISCOUNT_UNTIL:
        return False
    return visit_day <= date.fromisoformat(config.NEW_CLIENT_DISCOUNT_UNTIL)


async def quote(svc: Service, start: datetime, user_id: int) -> Quote:
    is_new = await repo.is_new_client(user_id)
    surcharge = slot_surcharge(start)
    discount = svc.price * config.NEW_CLIENT_DISCOUNT_PERCENT // 100 if is_new and discount_active(start.date()) else 0
    prepayment = svc.prepayment if (is_new or not config.PREPAYMENT_ONLY_FOR_NEW) else 0
    return Quote(base=svc.price, surcharge=surcharge, discount=discount,
                 total=svc.price + surcharge - discount, prepayment=prepayment, is_new=is_new)


def quote_lines(q: Quote) -> str:
    """Строки стоимости для экрана подтверждения."""
    lines = [f"💰 Стоимость: {q.base} ₽"]
    if q.surcharge:
        lines.append(f"➕ Наценка за окно: {q.surcharge} ₽")
    if q.discount:
        lines.append(f"🎁 Скидка для новеньких {config.NEW_CLIENT_DISCOUNT_PERCENT}%: −{q.discount} ₽")
    if q.surcharge or q.discount:
        lines.append(f"<b>Итого: {q.total} ₽</b>")
    return "\n".join(lines)
