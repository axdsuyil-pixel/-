"""
Все операции с базой данных.

Каждая функция открывает свою короткую сессию. Ошибки SQLAlchemy пробрасываются
наверх: в хендлерах их ловит общий обработчик ошибок (handlers/errors.py),
в задачах планировщика — try/except внутри задачи.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, func, not_, select, update

import config
from db.database import SessionLocal
from db.models import AppStatus, Appointment, Broadcast, Payment, PrepayStatus, Service, User
from services.timeutil import now

logger = logging.getLogger(__name__)

# Бот работает в одном процессе, поэтому замок защищает от двойной записи на одно время
# (проверка «слот свободен» и вставка выполняются атомарно).
_booking_lock = asyncio.Lock()


# ---------------------------------------------------------------------------
# Пользователи
# ---------------------------------------------------------------------------
async def upsert_user(telegram_id: int, username: str | None, first_name: str | None) -> User:
    async with SessionLocal() as s:
        user = await s.get(User, telegram_id)
        if user is None:
            user = User(telegram_id=telegram_id, created_at=now(), is_active=True)
            s.add(user)
        else:
            user.is_active = True  # написал боту — значит не заблокировал
        # Имя и @username из Telegram храним только после согласия на обработку данных
        if user.personal_data_consent_at is not None:
            user.username, user.first_name = username, first_name
        await s.commit()
        return user


async def get_user(telegram_id: int) -> User | None:
    async with SessionLocal() as s:
        return await s.get(User, telegram_id)


async def update_user(telegram_id: int, **fields) -> None:
    async with SessionLocal() as s:
        await s.execute(update(User).where(User.telegram_id == telegram_id).values(**fields))
        await s.commit()


ERASED = "удалено"


async def erase_personal_data(telegram_id: int) -> int:
    """Отзыв согласия: стирает имя, телефон, @username и чеки клиента. Записи остаются
    в истории без персональных данных (для статистики и учёта предоплат).
    Активные записи нужно отменить ДО вызова. Возвращает число обезличенных записей."""
    async with SessionLocal() as s:
        user = await s.get(User, telegram_id)
        if user is not None:
            user.username = user.first_name = user.name = user.phone = None
            user.personal_data_consent_at = user.rules_accepted_at = None
            user.subscribed, user.subscribed_at = False, None
        appts = list((await s.scalars(select(Appointment).where(Appointment.user_id == telegram_id))).all())
        for a in appts:
            a.client_name = a.client_phone = ERASED
            for p in a.payments:
                p.receipt_file_id = ""
        await s.commit()
    logger.info("Пользователь %s отозвал согласие — персональные данные удалены", telegram_id)
    return len(appts)


async def set_subscription(telegram_id: int, subscribed: bool) -> None:
    await update_user(telegram_id, subscribed=subscribed, subscribe_asked=True,
                      subscribed_at=now() if subscribed else None)


async def mark_inactive(telegram_id: int) -> None:
    """Клиент заблокировал бота."""
    await update_user(telegram_id, is_active=False)
    logger.info("Пользователь %s заблокировал бота — помечен неактивным", telegram_id)


# ---------------------------------------------------------------------------
# Услуги
# ---------------------------------------------------------------------------
async def sync_services() -> None:
    """Переносит услуги из config.SERVICES в таблицу services (по полю code)."""
    async with SessionLocal() as s:
        existing = {svc.code: svc for svc in (await s.scalars(select(Service))).all()}
        for i, item in enumerate(config.SERVICES):
            svc = existing.pop(item["code"], None)
            if svc is None:
                svc = Service(code=item["code"])
                s.add(svc)
            svc.category = item["category"]
            svc.name = item["name"]
            svc.description = item.get("description", "")
            svc.price = int(item["price"])
            svc.duration_min = int(item.get("duration", 0))
            svc.bookable = bool(item.get("bookable", True))
            svc.prepayment = int(item.get("prepayment", config.DEFAULT_PREPAYMENT)) if svc.bookable else 0
            svc.is_active = True
            svc.sort = i
        for svc in existing.values():  # удалённые из config — скрываем, но не удаляем (история)
            svc.is_active = False
        await s.commit()
    logger.info("Услуги синхронизированы: %d шт.", len(config.SERVICES))


async def get_services(category: str | None = None, bookable_only: bool = False) -> list[Service]:
    async with SessionLocal() as s:
        q = select(Service).where(Service.is_active.is_(True))
        if category:
            q = q.where(Service.category == category)
        if bookable_only:
            q = q.where(Service.bookable.is_(True))
        return list((await s.scalars(q.order_by(Service.sort))).all())


async def get_service(service_id: int) -> Service | None:
    async with SessionLocal() as s:
        return await s.get(Service, service_id)


# ---------------------------------------------------------------------------
# Записи
# ---------------------------------------------------------------------------
def _blocks_slot(ts: datetime):
    """Условие «запись занимает время»: активные статусы, кроме брони без чека с истёкшим сроком.
    Так слот освобождается ровно по истечении брони, а не при следующем запуске задачи."""
    return and_(Appointment.status.in_(AppStatus.BLOCKING),
                not_(and_(Appointment.status == AppStatus.PENDING_PAYMENT, Appointment.hold_until <= ts)))


async def get_appointment(appt_id: int) -> Appointment | None:
    async with SessionLocal() as s:
        return await s.get(Appointment, appt_id)


async def busy_intervals(start: datetime, end: datetime,
                         exclude_id: int | None = None) -> list[tuple[datetime, datetime]]:
    """Занятые интервалы в диапазоне [start, end)."""
    async with SessionLocal() as s:
        q = select(Appointment.start_at, Appointment.end_at).where(
            _blocks_slot(now()),
            Appointment.start_at < end,
            Appointment.end_at > start,
        )
        if exclude_id:
            q = q.where(Appointment.id != exclude_id)
        return [(r[0], r[1]) for r in (await s.execute(q)).all()]


async def _has_conflict(s, start: datetime, end: datetime, exclude_id: int | None = None) -> bool:
    buf = timedelta(minutes=config.BUFFER_MINUTES)
    q = select(func.count()).select_from(Appointment).where(
        _blocks_slot(now()),
        Appointment.start_at < end + buf,
        Appointment.end_at > start - buf,
    )
    if exclude_id:
        q = q.where(Appointment.id != exclude_id)
    return (await s.scalar(q)) > 0


async def is_new_client(user_id: int) -> bool:
    """Новый клиент — ещё не было ни одного состоявшегося визита."""
    async with SessionLocal() as s:
        cnt = await s.scalar(select(func.count()).select_from(Appointment).where(
            Appointment.user_id == user_id, Appointment.status == AppStatus.COMPLETED))
        return (cnt or 0) == 0


class BookingLimitError(Exception):
    """У клиента уже слишком много броней (защита от занятия всех окон одним человеком)."""

    def __init__(self, unpaid: bool):
        super().__init__("unpaid" if unpaid else "active")
        self.unpaid = unpaid


async def _check_limits(s, user_id: int, needs_prepayment: bool) -> None:
    ts = now()
    active = list((await s.scalars(select(Appointment).where(
        Appointment.user_id == user_id, _blocks_slot(ts),
        Appointment.status.in_(AppStatus.ACTIVE), Appointment.end_at > ts))).all())
    unpaid = [a for a in active if a.status in (AppStatus.PENDING_PAYMENT, AppStatus.PAYMENT_REVIEW)]
    if needs_prepayment and len(unpaid) >= config.MAX_UNPAID_BOOKINGS:
        raise BookingLimitError(unpaid=True)
    if len(active) >= config.MAX_ACTIVE_BOOKINGS:
        raise BookingLimitError(unpaid=False)


async def check_booking_limits(user_id: int, needs_prepayment: bool) -> None:
    """Ранняя проверка лимитов (до выбора даты), чтобы не заставлять клиента заполнять всё зря."""
    async with SessionLocal() as s:
        await _check_limits(s, user_id, needs_prepayment)


async def create_appointment(user_id: int, service_id: int, start: datetime,
                             name: str, phone: str, price: int | None = None,
                             prepayment: int | None = None, enforce_limits: bool = False) -> Appointment | None:
    """Создаёт запись. С бронью — статус «ожидает предоплату» и держит слот HOLD_MINUTES;
    без брони (prepayment=0) — сразу «подтверждена». None — если время уже занято.
    enforce_limits=True (запись клиентом через бота) — BookingLimitError, если броней уже слишком много."""
    async with _booking_lock:
        async with SessionLocal() as s:
            svc = await s.get(Service, service_id)
            if svc is None or not svc.bookable or not svc.is_active:
                return None
            if enforce_limits:
                await _check_limits(s, user_id, bool(svc.prepayment if prepayment is None else prepayment))
            end = start + timedelta(minutes=svc.duration_min)
            if await _has_conflict(s, start, end):
                return None
            ts = now()
            prepay = svc.prepayment if prepayment is None else prepayment
            appt = Appointment(
                user_id=user_id, service_id=svc.id, start_at=start, end_at=end,
                status=AppStatus.PENDING_PAYMENT if prepay else AppStatus.CONFIRMED,
                prepayment_status=PrepayStatus.AWAITING if prepay else PrepayStatus.NOT_REQUIRED,
                price=svc.price if price is None else price, prepayment=prepay,
                client_name=name, client_phone=phone,
                hold_until=ts + timedelta(minutes=config.HOLD_MINUTES) if prepay else None, created_at=ts,
            )
            s.add(appt)
            user = await s.get(User, user_id)
            if user:
                user.name, user.phone, user.rules_accepted_at = name, phone, ts
            await s.commit()
            appt_id = appt.id
    logger.info("Новая бронь #%s: user=%s, %s", appt_id, user_id, start)
    return await get_appointment(appt_id)


async def reschedule_appointment(appt_id: int, new_start: datetime,
                                 new_price: int | None = None) -> Appointment | None:
    """Переносит запись. None — если новое время занято или запись неактивна."""
    async with _booking_lock:
        async with SessionLocal() as s:
            appt = await s.get(Appointment, appt_id)
            if appt is None or appt.status not in AppStatus.ACTIVE:
                return None
            new_end = new_start + (appt.end_at - appt.start_at)
            if await _has_conflict(s, new_start, new_end, exclude_id=appt.id):
                return None
            appt.start_at, appt.end_at = new_start, new_end
            if new_price is not None:
                appt.price = new_price
            appt.remind_first_sent = appt.remind_second_sent = False
            appt.admin_alert_sent = appt.client_confirmed = False
            appt.reschedule_count += 1
            await s.commit()
    logger.info("Запись #%s перенесена на %s", appt_id, new_start)
    return await get_appointment(appt_id)


async def user_active_appointments(user_id: int) -> list[Appointment]:
    async with SessionLocal() as s:
        q = (select(Appointment)
             .where(Appointment.user_id == user_id,
                    Appointment.status.in_(AppStatus.ACTIVE),
                    Appointment.end_at > now())
             .order_by(Appointment.start_at))
        return list((await s.scalars(q)).all())


async def latest_awaiting_payment(user_id: int) -> Appointment | None:
    """Последняя бронь клиента, к которой можно прислать чек."""
    async with SessionLocal() as s:
        q = (select(Appointment)
             .where(Appointment.user_id == user_id,
                    Appointment.status.in_((AppStatus.PENDING_PAYMENT, AppStatus.PAYMENT_REVIEW)),
                    not_(and_(Appointment.status == AppStatus.PENDING_PAYMENT, Appointment.hold_until <= now())))
             .order_by(Appointment.created_at.desc()).limit(1))
        return await s.scalar(q)


async def set_appointment_flags(appt_id: int, **fields) -> None:
    async with SessionLocal() as s:
        await s.execute(update(Appointment).where(Appointment.id == appt_id).values(**fields))
        await s.commit()


async def cancel_appointment(appt_id: int, status: str, reason: str, refund_due: int = 0) -> Appointment | None:
    """Отменяет активную запись. None — если она уже не активна."""
    async with SessionLocal() as s:
        appt = await s.get(Appointment, appt_id)
        if appt is None or appt.status not in AppStatus.ACTIVE:
            return None
        appt.status = status
        appt.cancelled_at = now()
        appt.cancel_reason = reason
        appt.refund_due = refund_due
        if appt.prepayment_status not in (PrepayStatus.PAID, PrepayStatus.NOT_REQUIRED):
            appt.prepayment_status = PrepayStatus.NOT_PAID
        await s.commit()
    logger.info("Запись #%s отменена (%s): %s", appt_id, status, reason)
    return await get_appointment(appt_id)


async def mark_no_show(appt_id: int, refund_due: int) -> Appointment | None:
    async with SessionLocal() as s:
        appt = await s.get(Appointment, appt_id)
        if appt is None or appt.status not in (AppStatus.CONFIRMED, AppStatus.COMPLETED):
            return None
        appt.status = AppStatus.NO_SHOW
        appt.refund_due = refund_due
        await s.commit()
    logger.info("Запись #%s: неявка", appt_id)
    return await get_appointment(appt_id)


@dataclass
class RefundResult:
    ok: bool
    appt: Appointment | None
    reason: str = ""


async def record_refund(appt_id: int, amount: int) -> RefundResult:
    """Мастер отметил возврат (amount > 0) или что оставил предоплату (amount == 0)."""
    async with SessionLocal() as s:
        appt = await s.get(Appointment, appt_id)
        if appt is None:
            return RefundResult(False, None, "Запись не найдена")
        if appt.prepayment_status not in (PrepayStatus.PAID, PrepayStatus.KEPT):
            return RefundResult(False, appt, f"Уже отмечено: {appt.prepay_label}")
        if appt.status in AppStatus.ACTIVE and amount > 0:
            return RefundResult(False, appt, "Сначала отмените запись")
        amount = max(0, min(amount, appt.prepayment))
        if amount == 0:
            appt.prepayment_status, refund_status = PrepayStatus.KEPT, "kept"
        elif amount >= appt.prepayment:
            appt.prepayment_status, refund_status = PrepayStatus.REFUNDED, "refunded"
        else:
            appt.prepayment_status, refund_status = PrepayStatus.PARTIAL, "partial"
        appt.refund_amount = amount
        ts = now()
        for p in appt.payments:  # история — в строке подтверждённого платежа
            if p.status == "approved":
                p.refund_status, p.refund_amount, p.refunded_at = refund_status, amount, ts
        await s.commit()
    logger.info("Запись #%s: возврат %s ₽ (%s)", appt_id, amount, refund_status)
    return RefundResult(True, await get_appointment(appt_id))


# ---------------------------------------------------------------------------
# Предоплата / чеки
# ---------------------------------------------------------------------------
class TooManyReceipts(Exception):
    """По записи уже прислано MAX_RECEIPTS_PER_BOOKING чеков."""


async def add_receipt(appt_id: int, file_id: str, file_type: str) -> Payment | None:
    async with SessionLocal() as s:
        appt = await s.get(Appointment, appt_id)
        if appt is None or appt.status not in (AppStatus.PENDING_PAYMENT, AppStatus.PAYMENT_REVIEW):
            return None
        if appt.status == AppStatus.PENDING_PAYMENT and appt.hold_until and appt.hold_until <= now():
            return None  # бронь истекла; задача expire_holds снимет её и напишет клиенту
        if len(appt.payments) >= config.MAX_RECEIPTS_PER_BOOKING:
            raise TooManyReceipts()
        payment = Payment(appointment_id=appt.id, amount=appt.prepayment, receipt_file_id=file_id,
                          receipt_type=file_type, status="review", created_at=now())
        s.add(payment)
        appt.status = AppStatus.PAYMENT_REVIEW
        appt.prepayment_status = PrepayStatus.REVIEW
        await s.commit()
        logger.info("Чек по записи #%s (payment #%s)", appt_id, payment.id)
        return payment


@dataclass
class ReviewResult:
    code: str                 # ok | already | cancelled | not_found
    appt: Appointment | None = None


async def approve_payment(payment_id: int) -> ReviewResult:
    async with SessionLocal() as s:
        payment = await s.get(Payment, payment_id)
        if payment is None:
            return ReviewResult("not_found")
        appt = await s.get(Appointment, payment.appointment_id)
        if appt.status == AppStatus.CONFIRMED:
            return ReviewResult("already", appt)
        if appt.status not in (AppStatus.PENDING_PAYMENT, AppStatus.PAYMENT_REVIEW):
            return ReviewResult("cancelled", appt)
        ts = now()
        payment.status, payment.reviewed_at = "approved", ts
        for other in appt.payments:  # остальные чеки по записи больше не нужны
            if other.id != payment.id and other.status == "review":
                other.status, other.reviewed_at = "rejected", ts
        appt.status = AppStatus.CONFIRMED
        appt.prepayment_status = PrepayStatus.PAID
        appt.hold_until = None
        await s.commit()
        appt_id = appt.id
    logger.info("Оплата по записи #%s подтверждена (payment #%s)", appt_id, payment_id)
    return ReviewResult("ok", await get_appointment(appt_id))


async def reject_payment(payment_id: int) -> ReviewResult:
    async with SessionLocal() as s:
        payment = await s.get(Payment, payment_id)
        if payment is None:
            return ReviewResult("not_found")
        appt = await s.get(Appointment, payment.appointment_id)
        if appt.status == AppStatus.CONFIRMED:
            return ReviewResult("already", appt)
        if appt.status not in (AppStatus.PENDING_PAYMENT, AppStatus.PAYMENT_REVIEW):
            return ReviewResult("cancelled", appt)
        ts = now()
        payment.status, payment.reviewed_at = "rejected", ts
        # если других чеков на проверке нет — снова ждём оплату, слот держится до конца брони
        if not any(p.status == "review" and p.id != payment.id for p in appt.payments):
            appt.status = AppStatus.PENDING_PAYMENT
            appt.prepayment_status = PrepayStatus.REJECTED
            grace = ts + timedelta(minutes=config.RECEIPT_RESEND_GRACE_MINUTES)
            if appt.hold_until is None or appt.hold_until < grace:
                appt.hold_until = grace
        await s.commit()
        appt_id = appt.id
    logger.info("Оплата по записи #%s не найдена мастером (payment #%s)", appt_id, payment_id)
    return ReviewResult("ok", await get_appointment(appt_id))


async def expire_holds() -> list[Appointment]:
    """Снимает брони без чека, у которых истёк срок. Возвращает снятые записи."""
    ts = now()
    async with SessionLocal() as s:
        q = select(Appointment).where(Appointment.status == AppStatus.PENDING_PAYMENT,
                                      Appointment.hold_until <= ts)
        expired = list((await s.scalars(q)).all())
        for appt in expired:
            appt.status = AppStatus.CANCELLED_UNPAID
            appt.prepayment_status = PrepayStatus.NOT_PAID
            appt.cancelled_at = ts
            appt.cancel_reason = "не пришёл чек"
        await s.commit()
    for appt in expired:
        logger.info("Бронь #%s истекла без оплаты", appt.id)
    return expired


# ---------------------------------------------------------------------------
# Напоминания и сервисные задачи
# ---------------------------------------------------------------------------
async def confirmed_starting_within(hours: float) -> list[Appointment]:
    ts = now()
    async with SessionLocal() as s:
        q = select(Appointment).where(Appointment.status == AppStatus.CONFIRMED,
                                      Appointment.start_at > ts,
                                      Appointment.start_at <= ts + timedelta(hours=hours))
        return list((await s.scalars(q)).all())


async def complete_past_visits() -> int:
    """Подтверждённые записи, время которых прошло, переводит в «визит состоялся»."""
    async with SessionLocal() as s:
        res = await s.execute(update(Appointment)
                              .where(Appointment.status == AppStatus.CONFIRMED, Appointment.end_at <= now())
                              .values(status=AppStatus.COMPLETED))
        await s.commit()
        return res.rowcount or 0


# ---------------------------------------------------------------------------
# Списки для мастера
# ---------------------------------------------------------------------------
async def appointments_between(start: datetime, end: datetime,
                               statuses: tuple[str, ...] | None = None) -> list[Appointment]:
    async with SessionLocal() as s:
        q = select(Appointment).where(Appointment.start_at >= start, Appointment.start_at < end)
        if statuses:
            q = q.where(Appointment.status.in_(statuses))
        return list((await s.scalars(q.order_by(Appointment.start_at))).all())


async def unpaid_appointments() -> list[Appointment]:
    async with SessionLocal() as s:
        q = (select(Appointment)
             .where(Appointment.status.in_((AppStatus.PENDING_PAYMENT, AppStatus.PAYMENT_REVIEW)))
             .order_by(Appointment.start_at))
        return list((await s.scalars(q)).all())


async def upcoming_active(days: int = 60) -> list[Appointment]:
    ts = now()
    return await appointments_between(ts, ts + timedelta(days=days), AppStatus.ACTIVE)


async def recent_for_no_show(days: int = 3) -> list[Appointment]:
    ts = now()
    return await appointments_between(ts - timedelta(days=days), ts,
                                      (AppStatus.CONFIRMED, AppStatus.COMPLETED))


async def refundable(days: int = 60) -> list[Appointment]:
    """Отменённые/неявки с полученной предоплатой, по которым ещё нет возврата."""
    ts = now()
    async with SessionLocal() as s:
        q = (select(Appointment)
             .where(Appointment.status.in_((AppStatus.CANCELLED_CLIENT, AppStatus.CANCELLED_MASTER,
                                            AppStatus.NO_SHOW)),
                    Appointment.prepayment_status.in_((PrepayStatus.PAID, PrepayStatus.KEPT)),
                    Appointment.start_at >= ts - timedelta(days=days))
             .order_by(Appointment.start_at.desc()))
        return list((await s.scalars(q)).all())


@dataclass
class Stats:
    users: int
    subscribers: int
    visits: int
    upcoming: int
    revenue_visits: int
    kept_prepayments: int
    cancellations: int
    unpaid_expired: int
    no_shows: int
    refunds: int
    refunds_sum: int


async def month_stats() -> Stats:
    ts = now()
    month_start = ts.replace(day=1, hour=0, minute=0, second=0)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    async with SessionLocal() as s:
        users = await s.scalar(select(func.count()).select_from(User))
        subs = await s.scalar(select(func.count()).select_from(User)
                              .where(User.subscribed.is_(True), User.is_active.is_(True)))
        appts = list((await s.scalars(select(Appointment).where(
            Appointment.start_at >= month_start, Appointment.start_at < next_month))).all())
    visits = [a for a in appts if a.status == AppStatus.COMPLETED]
    upcoming = [a for a in appts if a.status == AppStatus.CONFIRMED]
    kept = sum(a.prepayment - a.refund_amount for a in appts
               if a.status in (AppStatus.CANCELLED_CLIENT, AppStatus.CANCELLED_MASTER, AppStatus.NO_SHOW)
               and a.prepayment_status in (PrepayStatus.KEPT, PrepayStatus.PARTIAL))
    refunds = [a for a in appts if a.prepayment_status in (PrepayStatus.REFUNDED, PrepayStatus.PARTIAL)]
    return Stats(
        users=users or 0, subscribers=subs or 0,
        visits=len(visits), upcoming=len(upcoming),
        revenue_visits=sum(a.price for a in visits), kept_prepayments=kept,
        cancellations=sum(a.status in (AppStatus.CANCELLED_CLIENT, AppStatus.CANCELLED_MASTER) for a in appts),
        unpaid_expired=sum(a.status == AppStatus.CANCELLED_UNPAID for a in appts),
        no_shows=sum(a.status == AppStatus.NO_SHOW for a in appts),
        refunds=len(refunds), refunds_sum=sum(a.refund_amount for a in refunds),
    )


# ---------------------------------------------------------------------------
# Рассылка
# ---------------------------------------------------------------------------
async def active_subscribers() -> list[User]:
    async with SessionLocal() as s:
        q = select(User).where(User.subscribed.is_(True), User.is_active.is_(True))
        return list((await s.scalars(q)).all())


async def has_recent_or_upcoming_visit(user_id: int, days: int) -> bool:
    """Есть ли визит за последние N дней или будущая активная запись."""
    ts = now()
    async with SessionLocal() as s:
        recent = await s.scalar(select(func.count()).select_from(Appointment).where(
            Appointment.user_id == user_id,
            Appointment.status.in_(AppStatus.BLOCKING + (AppStatus.NO_SHOW,)),
            Appointment.start_at >= ts - timedelta(days=days)))
        return (recent or 0) > 0


async def last_service_name(user_id: int) -> str | None:
    async with SessionLocal() as s:
        q = (select(Appointment).where(Appointment.user_id == user_id,
                                       Appointment.status.in_((AppStatus.COMPLETED, AppStatus.CONFIRMED)),
                                       Appointment.start_at <= now())
             .order_by(Appointment.start_at.desc()).limit(1))
        appt = await s.scalar(q)
        return appt.service.name if appt else None


async def auto_broadcast_exists(scheduled_for: datetime) -> bool:
    async with SessionLocal() as s:
        cnt = await s.scalar(select(func.count()).select_from(Broadcast).where(
            Broadcast.kind == "auto", Broadcast.scheduled_for == scheduled_for))
        return (cnt or 0) > 0


async def last_broadcast(kind: str | None = None) -> Broadcast | None:
    async with SessionLocal() as s:
        q = select(Broadcast)
        if kind:
            q = q.where(Broadcast.kind == kind)
        return await s.scalar(q.order_by(Broadcast.started_at.desc()).limit(1))


async def create_broadcast(kind: str, scheduled_for: datetime | None = None) -> int:
    async with SessionLocal() as s:
        b = Broadcast(kind=kind, scheduled_for=scheduled_for, started_at=now())
        s.add(b)
        await s.commit()
        return b.id


async def finish_broadcast(broadcast_id: int, sent: int, failed: int, skipped: int) -> None:
    async with SessionLocal() as s:
        await s.execute(update(Broadcast).where(Broadcast.id == broadcast_id).values(
            sent=sent, failed=failed, skipped=skipped, finished_at=now()))
        await s.commit()
