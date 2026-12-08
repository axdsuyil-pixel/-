"""Фабрики callback_data для inline-кнопок."""
from aiogram.filters.callback_data import CallbackData


class CatCb(CallbackData, prefix="cat"):
    code: str
    mode: str          # price | book


class SvcCb(CallbackData, prefix="svc"):
    id: int
    mode: str          # price (карточка) | book (начать запись)


class NavCb(CallbackData, prefix="nav"):
    to: str            # cats_price | cats_book | dates | menu


class DateCb(CallbackData, prefix="bd"):
    d: str             # ГГГГММДД


class TimeCb(CallbackData, prefix="bt"):
    t: str             # ЧЧММ


class BookCb(CallbackData, prefix="bk"):
    action: str        # consent | confirm | cancel | resched_ok


class ApptCb(CallbackData, prefix="ap"):
    action: str        # pay | cancel | cancel_yes | keep | resched | attend
    id: int


class PayCb(CallbackData, prefix="pay"):
    action: str        # ok | no
    id: int            # payment_id


class RefundCb(CallbackData, prefix="rf"):
    id: int            # appointment_id
    amount: int        # 0 = оставил предоплату


class AdminCb(CallbackData, prefix="adm"):
    action: str        # cancel_pick | cancel_refund | cancel_keep | cancel_plain | noshow | refund_pick | bc_go | bc_no
    id: int = 0


class SubCb(CallbackData, prefix="sub"):
    action: str        # yes | no | off


class PrivacyCb(CallbackData, prefix="pv"):
    action: str        # ask | yes | no
