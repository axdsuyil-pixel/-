"""ORM-модели: users, services, appointments, payments, broadcasts."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class AppStatus:
    """Статусы записи."""
    PENDING_PAYMENT = "pending_payment"    # ожидает предоплату (держит слот HOLD_MINUTES)
    PAYMENT_REVIEW = "payment_review"      # чек прислан, мастер проверяет
    CONFIRMED = "confirmed"                # мастер подтвердил оплату
    COMPLETED = "completed"                # визит прошёл
    CANCELLED_UNPAID = "cancelled_unpaid"  # бронь истекла без чека
    CANCELLED_CLIENT = "cancelled_client"  # отменил клиент
    CANCELLED_MASTER = "cancelled_master"  # отменил мастер
    NO_SHOW = "no_show"                    # неявка

    ACTIVE = (PENDING_PAYMENT, PAYMENT_REVIEW, CONFIRMED)
    BLOCKING = ACTIVE + (COMPLETED,)        # статусы, которые занимают время в расписании
    CANCELLED = (CANCELLED_UNPAID, CANCELLED_CLIENT, CANCELLED_MASTER)

    LABELS = {
        PENDING_PAYMENT: "ожидает предоплату",
        PAYMENT_REVIEW: "предоплата на проверке",
        CONFIRMED: "подтверждена",
        COMPLETED: "визит состоялся",
        CANCELLED_UNPAID: "отменена, не оплачена",
        CANCELLED_CLIENT: "отменена клиентом",
        CANCELLED_MASTER: "отменена мастером",
        NO_SHOW: "неявка",
    }


class PrepayStatus:
    """Статус предоплаты по записи."""
    AWAITING = "awaiting"        # ждём чек
    REVIEW = "review"            # чек на проверке
    REJECTED = "rejected"        # мастер не увидел оплату, ждём новый чек
    PAID = "paid"                # получена
    NOT_PAID = "not_paid"        # бронь истекла
    REFUNDED = "refunded"        # возвращена полностью
    PARTIAL = "partial_refund"   # возвращена частично
    KEPT = "kept"                # осталась у мастера
    NOT_REQUIRED = "not_required"  # постоянный клиент, бронь не нужна

    LABELS = {
        AWAITING: "⏳ ждём чек",
        REVIEW: "🧾 чек на проверке",
        REJECTED: "⚠️ оплата не найдена",
        PAID: "✅ получена",
        NOT_PAID: "— не оплачена",
        REFUNDED: "💸 возвращена",
        PARTIAL: "💸 возвращена частично",
        KEPT: "💰 осталась у мастера",
        NOT_REQUIRED: "не требуется",
    }


class User(Base):
    __tablename__ = "users"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(128))
    name: Mapped[str | None] = mapped_column(String(64))       # имя, которое клиент указал при записи
    phone: Mapped[str | None] = mapped_column(String(20))
    subscribed: Mapped[bool] = mapped_column(Boolean, default=False)
    subscribe_asked: Mapped[bool] = mapped_column(Boolean, default=False)
    subscribed_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_broadcast_at: Mapped[datetime | None] = mapped_column(DateTime)
    personal_data_consent_at: Mapped[datetime | None] = mapped_column(DateTime)
    rules_accepted_at: Mapped[datetime | None] = mapped_column(DateTime)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)  # False — заблокировал бота
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    category: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[int] = mapped_column(Integer)
    duration_min: Mapped[int] = mapped_column(Integer)
    prepayment: Mapped[int] = mapped_column(Integer, default=0)
    bookable: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(32), index=True)
    prepayment_status: Mapped[str] = mapped_column(String(32))
    price: Mapped[int] = mapped_column(Integer)          # цена на момент записи
    prepayment: Mapped[int] = mapped_column(Integer)     # предоплата на момент записи
    client_name: Mapped[str] = mapped_column(String(64))
    client_phone: Mapped[str] = mapped_column(String(20))
    hold_until: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    # напоминания
    remind_first_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    remind_second_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    admin_alert_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    client_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)  # нажал «Буду»
    # отмена / перенос / возврат
    reschedule_count: Mapped[int] = mapped_column(Integer, default=0)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    refund_due: Mapped[int] = mapped_column(Integer, default=0)       # сколько положено вернуть по правилам
    refund_amount: Mapped[int] = mapped_column(Integer, default=0)    # сколько мастер отметил как возвращённое

    user: Mapped[User] = relationship(lazy="selectin")
    service: Mapped[Service] = relationship(lazy="selectin")
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="appointment", lazy="selectin", order_by="Payment.id"
    )

    @property
    def status_label(self) -> str:
        return AppStatus.LABELS.get(self.status, self.status)

    @property
    def prepay_label(self) -> str:
        return PrepayStatus.LABELS.get(self.prepayment_status, self.prepayment_status)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    receipt_file_id: Mapped[str] = mapped_column(String(255))   # file_id Telegram, файл не скачиваем
    receipt_type: Mapped[str] = mapped_column(String(16))       # photo | document
    status: Mapped[str] = mapped_column(String(16))             # review | approved | rejected
    created_at: Mapped[datetime] = mapped_column(DateTime)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    refund_status: Mapped[str | None] = mapped_column(String(16))  # refunded | partial | kept
    refund_amount: Mapped[int] = mapped_column(Integer, default=0)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime)

    appointment: Mapped[Appointment] = relationship(back_populates="payments")


class Broadcast(Base):
    __tablename__ = "broadcasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16))                 # auto | manual
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime, index=True)  # «окно» авторассылки
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
