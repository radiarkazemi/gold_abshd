"""
Order + balance business logic.

Two kinds of instrument now:
  - Gold items (type=1, گرم/عیار): tracked in گرم ۱۸ against the single
    universal gold balance ledger (BalanceTransaction.goldbridge_item_id
    IS NULL), exactly as before - every gold card shares this one
    balance, since they're all just different quotes on the same
    physical unit (a gram of 18k gold).
  - Coin items (type=2): tracked by COUNT against their OWN separate
    ledger, keyed by BalanceTransaction.goldbridge_item_id = that
    coin's id. A سکه تمام count is never mixed with a ربع سکه count or
    with the گرم۱۸ gold balance - they're different things.

Key rule: a user's balance is never stored directly - it's always the sum
of their balance_transactions rows (filtered to the right ledger). This
keeps a full audit trail (every gold/cash/coin movement has a reason and
a timestamp).

When an order is accepted:
  - buy  -> gold/coin balance increases; the toman value of the order is
            recorded as a NEGATIVE cash change (the customer now owes
            the shop that amount, since they received it without an
            in-app cash payment).
  - sell -> gold/coin balance decreases; the toman value is recorded as a
            POSITIVE cash change (the shop now owes the customer that
            amount for what they handed over).
  For gold orders placed in "amount" (تومان) rather than "weight"
  (گرم ۱۸), the weight is derived using the گرم۱۸ price active when the
  order was submitted. Coin orders are always by count directly - no
  weight/amount toggle exists for them.
"""
import contextvars
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy.orm import Session
from sqlalchemy import func
from fastapi import HTTPException

from app.models_db import (
    Order,
    User,
    BalanceTransaction,
    OrderStatusEnum,
    TransactionReasonEnum,
)
from app.config import settings
from app.gold_conversion import (
    MOTAFEREGHE_TO_GRAM18,
    mesghal17_to_gram18,
    motaferaghe_customer_gram,
    motaferaghe_weight_to_ayar750,
)
from app.schemas.order import OrderOut
from app.services.order_limits import get_effective_limits
from app.services import price_cards

logger = logging.getLogger(__name__)


def _new_pending_deadline(db: Session | None = None) -> datetime:
    from app.services.order_limits import get_pending_seconds

    return datetime.utcnow() + timedelta(seconds=get_pending_seconds(db))


def _price_gold_order(
    raw_item: dict,
    side: str,
    goldbridge_item_id: int,
    commission_type: str,
    commission_value: float,
    user: User,
    source_commission_type: str = "fixed",
    source_commission_value: float = 0.0,
) -> tuple[float, float, float]:
    """Return (mesghal17_raw, mesghal17_final, price_at_submit_gram18_or_coin).

    متفرقه بفروشید: customer buy of the main card, plus this card's
    commission, then ÷ 4.39.

    نقد کارتخوان بخرید: base = id:1 buy, final = (base + commission) + 100_000.
    """
    if price_cards.is_motaferaghe_card(goldbridge_item_id):
        # Customer buy of the main card, plus this card's commission, then ÷ 4.39.
        raw = float(raw_item["buy"])
        _gram, final_gram = motaferaghe_customer_gram(
            raw,
            source_commission_type,
            source_commission_value,
            commission_type,
            commission_value,
        )
        final_mesghal = final_gram * MOTAFEREGHE_TO_GRAM18
        return raw, final_mesghal, final_gram

    if price_cards.is_naghd_kartkhan_card(goldbridge_item_id):
        raw = float(raw_item["buy"])
        commission = commission_amount(raw, commission_type, commission_value)
        final_mesghal = raw + commission + price_cards.NAGHD_KARTKHAN_MARKUP_TOMAN
        return raw, final_mesghal, mesghal17_to_gram18(final_mesghal)

    raw = float(raw_item["buy"] if side == "buy" else raw_item["sell"])
    final_mesghal = apply_pricing_formula(
        raw_item["buy"], raw_item["sell"], side, user, commission_type, commission_value
    )
    return raw, final_mesghal, mesghal17_to_gram18(final_mesghal)


def enrich_order_out(order: Order, extra: dict | None = None) -> OrderOut:
    """Build OrderOut including computed countdown fields that Pydantic
    can't always infer cleanly from the ORM alone."""
    data = OrderOut.model_validate(order).model_dump()
    data["max_retries"] = settings.ORDER_MAX_RETRIES
    data["seconds_remaining"] = order.seconds_remaining
    data["retry_count"] = order.retry_count or 0
    if extra:
        data.update(extra)
    return OrderOut(**data)


def weight_equivalent(order: Order) -> float:
    """Converts a GOLD order's value to گرم ۱۸, regardless of how it was entered.
    Not meaningful for coin (amount_type="count") orders - see order_quantity."""
    if order.amount_type.value == "weight":
        return order.value
    # amount_type == "amount" (تومان) -> convert using the گرم۱۸ price at submit time
    return order.value / order.price_at_submit


def order_quantity(order: Order) -> float:
    """The quantity to apply to the balance ledger for this order -
    گرم۱۸ for gold orders, count of coins for coin orders (amount_type
    == "count", where value already IS the count directly, no
    weight/amount conversion involved)."""
    if order.amount_type.value == "count":
        return order.value
    return weight_equivalent(order)


def order_total_toman(order: Order) -> float:
    """The total تومان value of an order, regardless of how it was entered."""
    if order.amount_type.value == "amount":
        return order.value
    return order.value * order.price_at_submit


def _user_commission(user: User, base_price: float) -> float:
    """
    Per-user commission, sourced from the user's role (دسته‌بندی) - set
    server-side in the admin روles tab, either as a flat Toman amount or
    a percentage of the raw مثقال۱۷ price. No role assigned -> zero
    commission.
    """
    if not user.role:
        return 0.0
    if user.role.commission_type.value == "fixed":
        return user.role.commission_value
    return base_price * (user.role.commission_value / 100)


def commission_amount(base_price: float, commission_type: str, commission_value: float) -> float:
    """Shared raw-price -> commission helper.

    Percentage commissions are always based on the raw side price itself:
      buy  => final = raw + (raw * %)
      sell => final = raw - (raw * %)
    """
    if commission_type == "fixed":
        return commission_value
    if commission_type == "percentage":
        return base_price * (commission_value / 100)
    return 0.0


def apply_role_pricing_formula(raw_side_price: float, side: str, commission_type: str, commission_value: float) -> float:
    commission = commission_amount(raw_side_price, commission_type, commission_value)
    return raw_side_price + commission if side == "buy" else raw_side_price - commission


def apply_pricing_formula(mesghal17_buy: float, mesghal17_sell: float, side: str, user: User,
                          commission_type: str | None = None, commission_value: float | None = None) -> float:
    """
    The final مثقال۱۷ price for a specific order side and a specific
    user: the raw price from the source, plus (buy) or minus (sell)
    this user's own commission (role default or per-card override).

        final_buy  = raw_buy  + commission
        final_sell = raw_sell - commission
    """
    if commission_type is None or commission_value is None:
        commission_type = user.role.commission_type.value if user.role else "fixed"
        commission_value = user.role.commission_value if user.role else 0.0
    if side == "buy":
        return apply_role_pricing_formula(mesghal17_buy, "buy", commission_type, commission_value)
    return apply_role_pricing_formula(mesghal17_sell, "sell", commission_type, commission_value)


def create_order(db: Session, user: User, side: str, amount_type: str, value: float,
                  description: str, goldbridge_item_id: int, raw_item: dict) -> Order:
    is_coin = raw_item.get("type") == price_cards.COIN_ITEM_TYPE
    commission_type, commission_buy, commission_sell = price_cards.resolve_commission_for_user(
        db, user, goldbridge_item_id
    )
    if price_cards.is_motaferaghe_card(goldbridge_item_id) or price_cards.is_naghd_kartkhan_card(goldbridge_item_id):
        commission_value = commission_buy
    else:
        commission_value = commission_buy if side == "buy" else commission_sell

    if is_coin:
        if amount_type != "count":
            raise HTTPException(status_code=400, detail="سفارش سکه فقط بر اساس تعداد ثبت می‌شود")
        if value <= 0 or value != int(value):
            raise HTTPException(status_code=400, detail="تعداد باید عددی صحیح و بزرگتر از صفر باشد")

        mesghal17_raw_price = raw_item["buy"] if side == "buy" else raw_item["sell"]
        final_price = apply_pricing_formula(
            raw_item["buy"], raw_item["sell"], side, user, commission_type, commission_value
        )
        price_at_submit = final_price  # coins: no گرم۱۸ conversion, this IS the final per-coin price

        # No min/max quantity enforcement for coins yet (the existing
        # per-role limits are گرم۱۸/تومان-specific) - a reasonable sanity
        # cap prevents obviously-wrong input while a proper per-coin
        # limits setting doesn't exist yet.
        if value > 50:
            raise HTTPException(status_code=400, detail="حداکثر تعداد سفارش سکه در هر درخواست ۵۰ عدد است")
    else:
        if amount_type == "count":
            raise HTTPException(status_code=400, detail="این کارت بر اساس وزن یا مبلغ سفارش داده می‌شود، نه تعداد")

        source_type, source_buy = price_cards.source_buy_commission_for_user(
            db, user, goldbridge_item_id
        )
        mesghal17_raw_price, mesghal17_price, price_at_submit = _price_gold_order(
            raw_item, side, goldbridge_item_id, commission_type, commission_value, user,
            source_type, source_buy,
        )
        final_price = mesghal17_price

        limits = get_effective_limits(db, user)
        weight = value if amount_type == "weight" else value / price_at_submit

        if amount_type == "weight":
            if weight < limits["min_weight"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"حداقل مقدار سفارش {limits['min_weight']} گرم ۱۸ است",
                )
            if weight > limits["max_weight"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"حداکثر مقدار سفارش {limits['max_weight']} گرم ۱۸ است",
                )
        else:
            # مبلغ mode: enforce the same 1g (etc.) floor via converted weight at
            # this order's live side price, plus the live تومان min when available.
            if weight < limits["min_weight"]:
                min_toman = limits.get("min_amount") or round(limits["min_weight"] * price_at_submit)
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"حداقل مبلغ سفارش معادل {limits['min_weight']} گرم ۱۸ "
                        f"({int(min_toman):,} تومان) است"
                    ),
                )
            if weight > limits["max_weight"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"حداکثر مقدار سفارش معادل {limits['max_weight']} گرم ۱۸ است",
                )
            if limits["min_amount"] and value < limits["min_amount"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"حداقل مبلغ سفارش {int(limits['min_amount']):,} تومان است",
                )
            if limits["max_amount"] and value > limits["max_amount"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"حداکثر مبلغ سفارش {int(limits['max_amount']):,} تومان است",
                )

    order = Order(
        user_id=user.id,
        side=side,
        amount_type=amount_type,
        value=value,
        description=description or "",
        price_at_submit=price_at_submit,
        mesghal17_price_at_submit=final_price,
        mesghal17_raw_price_at_submit=mesghal17_raw_price,
        goldbridge_item_id=goldbridge_item_id,
        pending_deadline_at=_new_pending_deadline(db),
        retry_count=0,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def create_phone_order(
    db: Session,
    user_id: str,
    side: str,
    amount_type: str,
    value: float,
    mesghal17_price: float,
    description: str,
) -> Order:
    """
    Admin manually enters an order taken over the phone. The admin
    supplies the مثقال۱۷ price themselves (already negotiated with the
    customer during the call), so no role commission is layered on top -
    the entered price IS the final price. The order is created already
    ACCEPTED (it's already a confirmed trade, not something pending
    review), and the matching balance transaction is created immediately,
    same as a normal admin-accepted order.
    """
    user = get_user_or_404(db, user_id)

    gram18_price = mesghal17_to_gram18(mesghal17_price)

    weight = value if amount_type == "weight" else value / gram18_price
    if weight < settings.MIN_ORDER_WEIGHT or weight > settings.MAX_ORDER_WEIGHT:
        raise HTTPException(
            status_code=400,
            detail=f"مقدار باید بین {settings.MIN_ORDER_WEIGHT} و {settings.MAX_ORDER_WEIGHT} گرم ۱۸ باشد",
        )

    order = Order(
        user_id=user.id,
        side=side,
        amount_type=amount_type,
        value=value,
        description=description or "ثبت‌شده توسط ادمین (حواله تلفنی)",
        price_at_submit=gram18_price,
        mesghal17_price_at_submit=mesghal17_price,
        status=OrderStatusEnum.pending,
        is_manual=True,
    )
    db.add(order)
    db.commit()
    db.refresh(order)

    # immediately accept it - a phone order is already a confirmed trade
    return decide_order(db, order.id, "accepted")


def lacks_shop_balance(gold, cash) -> bool:
    """Neither money nor gold weight is above zero.

    One positive side is enough for the bot. Zero and negative on both
    sides means the account has nothing with the shop.
    """

    def positive(value) -> bool:
        try:
            return float(value) > 1e-6
        except (TypeError, ValueError):
            return False

    return not positive(gold) and not positive(cash)


def prefer_tahesab_balance(user, gold: float, cash: float, updated_at=None) -> dict:
    """Use Tahesab مانده when it has been pulled; otherwise the ledger sum."""
    if user is not None and getattr(user, "tahesab_balance_at", None) is not None:
        return {
            "gold_balance": float(user.tahesab_gold_balance or 0.0),
            "cash_balance": float(user.tahesab_cash_balance or 0.0),
            "updated_at": user.tahesab_balance_at,
        }
    return {
        "gold_balance": float(gold or 0.0),
        "cash_balance": float(cash or 0.0),
        "updated_at": updated_at,
    }


# One desk refresh asks for the same customer's balance once per order.
# The cache lives only for that refresh.
_balance_cache: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "user_balance_cache", default=None
)


@contextmanager
def cached_user_balances():
    """Reuse each customer's balance for the rest of this refresh."""
    token = _balance_cache.set({})
    try:
        yield
    finally:
        _balance_cache.reset(token)


def get_user_balance(db: Session, user_id: str) -> dict:
    """گرم۱۸ gold + cash.

    When Tahesab has been pulled for this user, that مانده is the source
    of truth (shop books). Otherwise fall back to the app ledger sum.
    """
    cache = _balance_cache.get()
    if cache is not None and user_id in cache:
        return cache[user_id]
    from app.models_db import User

    user = db.query(User).filter(User.id == user_id).first()
    if user is not None and getattr(user, "tahesab_balance_at", None) is not None:
        result_balance = prefer_tahesab_balance(user, 0.0, 0.0)
        if cache is not None:
            cache[user_id] = result_balance
        return result_balance

    result = (
        db.query(
            func.coalesce(func.sum(BalanceTransaction.gold_change), 0.0),
            func.coalesce(func.sum(BalanceTransaction.cash_change), 0.0),
            func.max(BalanceTransaction.created_at),
        )
        .filter(BalanceTransaction.user_id == user_id)
        .filter(BalanceTransaction.goldbridge_item_id.is_(None))
        .first()
    )
    gold_balance, cash_balance, updated_at = result
    result_balance = prefer_tahesab_balance(user, gold_balance, cash_balance, updated_at)
    if cache is not None:
        cache[user_id] = result_balance
    return result_balance


def get_user_coin_balances(db: Session, user_id: str) -> dict[int, float]:
    """{goldbridge_item_id: count} for every coin type this user has
    ever traded - each coin type is its own separate ledger, never
    mixed with another or with گرم۱۸ gold."""
    rows = (
        db.query(BalanceTransaction.goldbridge_item_id, func.coalesce(func.sum(BalanceTransaction.gold_change), 0.0))
        .filter(BalanceTransaction.user_id == user_id)
        .filter(BalanceTransaction.goldbridge_item_id.isnot(None))
        .group_by(BalanceTransaction.goldbridge_item_id)
        .all()
    )
    return {item_id: float(count) for item_id, count in rows}


def get_user_transactions(
    db: Session,
    user_id: str,
    limit: int = 20,
    since: datetime | None = None,
) -> list[BalanceTransaction]:
    query = db.query(BalanceTransaction).filter(BalanceTransaction.user_id == user_id)
    if since is not None:
        query = query.filter(BalanceTransaction.created_at > since)
    return (
        query.order_by(BalanceTransaction.created_at.desc())
        .limit(limit)
        .all()
    )


def cancel_order(db: Session, order_id: str, user_id: str) -> Order:
    """
    A customer cancelling their own order, while it's still pending (no
    admin decision yet). No balance transaction to undo since a pending
    order never affected the balance in the first place.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
    if order.user_id != user_id:
        raise HTTPException(status_code=403, detail="این سفارش متعلق به شما نیست")
    if order.status != OrderStatusEnum.pending:
        raise HTTPException(status_code=400, detail="فقط سفارش‌های در انتظار را می‌توان لغو کرد")

    order.status = OrderStatusEnum.cancelled
    order.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(order)
    return order


def retry_pending_order(db: Session, order_id: str, user_id: str) -> Order:
    """
    Customer bump of the admin-visibility countdown after it expired
    unanswered. Status stays pending; we just move pending_deadline_at
    forward and increment retry_count so the order reappears at the
    front of the admin queue (soonest deadline sorts first).
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
    if order.user_id != user_id:
        raise HTTPException(status_code=403, detail="این سفارش متعلق به شما نیست")
    if order.status != OrderStatusEnum.pending:
        raise HTTPException(status_code=400, detail="فقط سفارش‌های در انتظار را می‌توان دوباره ارسال کرد")
    if (order.retry_count or 0) >= settings.ORDER_MAX_RETRIES:
        raise HTTPException(
            status_code=400,
            detail="تعداد تلاش‌های مجاز تمام شده است. لطفا با پشتیبانی تماس بگیرید.",
        )

    # Only allow a retry once the current window has actually ended -
    # otherwise the customer could spam bumps while the admin is still
    # looking at the live countdown.
    remaining = order.seconds_remaining
    if remaining is not None and remaining > 0:
        raise HTTPException(
            status_code=400,
            detail="هنوز مهلت بررسی این سفارش به پایان نرسیده است",
        )

    order.retry_count = (order.retry_count or 0) + 1
    order.pending_deadline_at = _new_pending_deadline(db)
    order.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(order)
    return order


def is_active_pending(order: Order, now: datetime | None = None) -> bool:
    """True when a pending order is still inside its admin-visible window."""
    status = order.status.value if hasattr(order.status, "value") else order.status
    if status != OrderStatusEnum.pending.value:
        return False
    if not order.pending_deadline_at:
        return False
    return order.pending_deadline_at > (now or datetime.utcnow())


def decide_order(db: Session, order_id: str, status: str) -> Order:
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
    if order.status != OrderStatusEnum.pending:
        raise HTTPException(status_code=400, detail="این سفارش قبلا تصمیم‌گیری شده")

    # "rejected_price_change" is stored as status=rejected + reject_reason
    # so existing rejected filters / reports keep working.
    if status == "rejected_price_change":
        order.status = OrderStatusEnum.rejected
        order.reject_reason = "price_change"
    elif status == "rejected":
        order.status = OrderStatusEnum.rejected
        order.reject_reason = None
    elif status == "accepted":
        order.status = OrderStatusEnum.accepted
        order.reject_reason = None
    else:
        raise HTTPException(status_code=400, detail="وضعیت نامعتبر است")

    order.updated_at = datetime.utcnow()

    if status == "accepted" and order.user_id:
        is_coin = order.amount_type.value == "count"
        quantity = order_quantity(order)
        gold_qty = quantity
        if (not is_coin) and price_cards.is_motaferaghe_card(order.goldbridge_item_id):
            # Physical متفرقه is عیار 740; مانده طلا is گرم ۱۸ / 750.
            gold_qty = motaferaghe_weight_to_ayar750(quantity)
        gold_change = gold_qty if order.side.value == "buy" else -gold_qty

        total_toman = order_total_toman(order)
        # buy: customer received it, now owes the shop -> negative
        # sell: shop received it, now owes the customer cash -> positive
        cash_change = -total_toman if order.side.value == "buy" else total_toman

        unit_label = "عدد سکه" if is_coin else "گرم ۱۸"
        txn = BalanceTransaction(
            user_id=order.user_id,
            gold_change=gold_change,
            cash_change=cash_change,
            reason=TransactionReasonEnum.order_accepted,
            note=(
                f"سفارش {order.side.value} به مقدار {quantity:.4f} {unit_label} "
                f"به ارزش {total_toman:,.0f} تومان"
            ),
            related_order_id=order.id,
            # Coin trades get their OWN ledger (goldbridge_item_id set);
            # gold trades always go into the single universal گرم۱۸
            # ledger regardless of which gold card priced them.
            goldbridge_item_id=order.goldbridge_item_id if is_coin else None,
        )
        db.add(txn)
        # Same commit as accept: flag + outbox row. If Windows is offline
        # the job stays pending until the agent is online again.
        order.tahesab_sync_needed = True
        try:
            from app.services import tahesab
            if tahesab.is_configured():
                tahesab.sync_accepted_order_to_tahesab(db, order)
        except Exception:
            logger.exception(
                "[tahesab] queue on accept failed for %s — catch-up will retry",
                order.id,
            )

    db.commit()
    db.refresh(order)
    return order


def resubmit_order_at_new_price(db: Session, order_id: str, user: User) -> Order:
    """
    Re-open an order at the CURRENT live quote when:
      - admin rejected for market-move (reject_reason=price_change), OR
      - the pending countdown expired unanswered and the market moved.

    Status goes back to pending with a fresh countdown; prices are
    rewritten to match what the price card shows right now.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
    if order.user_id != user.id:
        raise HTTPException(status_code=403, detail="این سفارش متعلق به شما نیست")

    rejected_for_price = (
        order.status == OrderStatusEnum.rejected and order.reject_reason == "price_change"
    )
    pending_expired = (
        order.status == OrderStatusEnum.pending
        and not is_active_pending(order)
        and (order.retry_count or 0) < settings.ORDER_MAX_RETRIES
    )
    if not rejected_for_price and not pending_expired:
        raise HTTPException(
            status_code=400,
            detail="فقط سفارش‌های رد‌شده به‌دلیل تغییر مظنه یا منقضی‌شده بدون پاسخ را می‌توان با مظنه جدید ارسال کرد",
        )
    if not order.goldbridge_item_id:
        raise HTTPException(status_code=400, detail="این سفارش قابل قیمت‌گذاری مجدد نیست")

    card = price_cards.get_card_state(db, order.goldbridge_item_id)
    src = (
        price_cards.get_card_state(db, int(card.price_source_item_id))
        if card and getattr(card, "price_source_item_id", None)
        else None
    )
    raw_item = price_cards.resolve_effective_item(
        card, price_cards.get_raw_item(order.goldbridge_item_id), db, source_card=src
    )
    if not raw_item or raw_item.get("buy") is None or raw_item.get("sell") is None:
        raise HTTPException(status_code=503, detail="قیمت لحظه‌ای در دسترس نیست، لطفا کمی صبر کنید.")

    if card and not price_cards.resolve_can_order_for_user(db, user, card, raw_item):
        raise HTTPException(
            status_code=403,
            detail="دسته‌بندی شما مجاز به ثبت سفارش روی قیمت دستی این کارت نیست.",
        )

    side = order.side.value
    is_coin = raw_item.get("type") == price_cards.COIN_ITEM_TYPE
    commission_type, commission_buy, commission_sell = price_cards.resolve_commission_for_user(
        db, user, order.goldbridge_item_id
    )
    if price_cards.is_motaferaghe_card(order.goldbridge_item_id) or price_cards.is_naghd_kartkhan_card(order.goldbridge_item_id):
        commission_value = commission_buy
    else:
        commission_value = commission_buy if side == "buy" else commission_sell
    if is_coin:
        mesghal17_raw_price = raw_item["buy"] if side == "buy" else raw_item["sell"]
        final_price = apply_pricing_formula(
            raw_item["buy"], raw_item["sell"], side, user, commission_type, commission_value
        )
        price_at_submit = final_price
    else:
        source_type, source_buy = price_cards.source_buy_commission_for_user(
            db, user, order.goldbridge_item_id
        )
        mesghal17_raw_price, final_price, price_at_submit = _price_gold_order(
            raw_item, side, order.goldbridge_item_id, commission_type, commission_value, user,
            source_type, source_buy,
        )

    order.price_at_submit = price_at_submit
    order.mesghal17_price_at_submit = final_price
    order.mesghal17_raw_price_at_submit = mesghal17_raw_price
    order.status = OrderStatusEnum.pending
    order.reject_reason = None
    order.bot_include = False
    order.retry_count = (order.retry_count or 0) + (1 if pending_expired else 0)
    if rejected_for_price:
        order.retry_count = 0
    order.pending_deadline_at = _new_pending_deadline(db)
    order.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(order)
    return order


# ---------------- مدیریت کاربران (ادمین) ----------------

def list_users_with_balance(db: Session, search: str | None = None) -> list[dict]:
    """Every user, with their current گرم۱۸ gold/cash balance computed
    alongside (coin-ledger transactions excluded - see
    get_user_coin_balances for those, shown separately)."""
    query = db.query(
        User,
        func.coalesce(func.sum(BalanceTransaction.gold_change), 0.0),
        func.coalesce(func.sum(BalanceTransaction.cash_change), 0.0),
    ).outerjoin(
        BalanceTransaction,
        (BalanceTransaction.user_id == User.id) & (BalanceTransaction.goldbridge_item_id.is_(None)),
    )

    if search:
        like = f"%{search}%"
        query = query.filter(
            (User.phone_number.ilike(like))
            | (User.full_name.ilike(like))
            | (User.user_code.ilike(like))
        )

    query = query.group_by(User.id).order_by(User.created_at.desc())

    results = []
    for user, gold, cash in query.all():
        reg_key = user.registration_key
        results.append({
            "id": user.id,
            "user_code": user.user_code,
            "phone_number": user.phone_number,
            "full_name": user.full_name,
            "is_blocked": user.is_blocked,
            "is_trading_banned": user.is_trading_banned,
            "created_at": user.created_at,
            **{k: v for k, v in prefer_tahesab_balance(user, gold, cash).items() if k != "updated_at"},
            "role": user.role,
            "is_online": user.is_online,
            "registration_status": reg_key.status.value if reg_key else None,
            "referrer": user.referrer,
            "max_devices": user.max_devices or 1,
            "device_count": len(user.devices) if user.devices is not None else 0,
        })
    return results


def order_customer_fields(db: Session, order: Order) -> dict:
    """
    Extra fields (customer name/code/phone + their CURRENT balance) to
    merge into an order's admin-facing JSON representation. The balance
    is a live snapshot at read time, not stored on the order itself.
    """
    if not order.user:
        return {
            "customer_name": None, "customer_code": None, "customer_phone": None,
            "customer_gold_balance": None, "customer_cash_balance": None,
        }
    balance = get_user_balance(db, order.user_id)
    return {
        "customer_name": order.user.full_name,
        "customer_code": order.user.user_code,
        "customer_phone": order.user.phone_number,
        "customer_gold_balance": balance["gold_balance"],
        "customer_cash_balance": balance["cash_balance"],
    }


def order_to_dict(db: Session, order: Order) -> dict:
    """Full JSON-ready representation of an order, admin-enriched. Used
    for WebSocket broadcasts (new_order / order_updated events)."""
    return json.loads(enrich_order_out(order, order_customer_fields(db, order)).model_dump_json())


def order_to_admin_out(db: Session, order: Order) -> OrderOut:
    """Same as order_to_dict but returns the Pydantic model directly,
    for use as a FastAPI response_model return value."""
    return enrich_order_out(order, order_customer_fields(db, order))


def order_to_customer_out(order: Order) -> OrderOut:
    """Customer-facing OrderOut with countdown fields populated."""
    return enrich_order_out(order)


def get_user_or_404(db: Session, user_id: str) -> User:
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر پیدا نشد")
    return user


def adjust_balance(db: Session, user_id: str, gold_change: float, cash_change: float, note: str) -> BalanceTransaction:
    get_user_or_404(db, user_id)  # 404s if missing

    if not gold_change and not cash_change:
        raise HTTPException(status_code=400, detail="حداقل یکی از مقادیر طلا یا نقدی باید غیرصفر باشد")

    txn = BalanceTransaction(
        user_id=user_id,
        gold_change=gold_change or 0,
        cash_change=cash_change or 0,
        reason=TransactionReasonEnum.admin_adjustment,
        note=note or "",
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)
    return txn


def _get_admin_adjustment_or_404(db: Session, user_id: str, txn_id: str) -> BalanceTransaction:
    get_user_or_404(db, user_id)
    txn = (
        db.query(BalanceTransaction)
        .filter(BalanceTransaction.id == txn_id, BalanceTransaction.user_id == user_id)
        .first()
    )
    if not txn:
        raise HTTPException(status_code=404, detail="تراکنش پیدا نشد")
    if txn.reason != TransactionReasonEnum.admin_adjustment:
        raise HTTPException(
            status_code=400,
            detail="فقط تنظیمات دستی ادمین قابل ویرایش/حذف هستند",
        )
    return txn


def update_admin_adjustment(
    db: Session,
    user_id: str,
    txn_id: str,
    gold_change: float,
    cash_change: float,
    note: str,
) -> BalanceTransaction:
    """Edit a manual admin balance row. Balance is the sum of rows, so
    changing gold/cash here immediately changes the user's computed balance."""
    txn = _get_admin_adjustment_or_404(db, user_id, txn_id)
    if not gold_change and not cash_change:
        raise HTTPException(status_code=400, detail="حداقل یکی از مقادیر طلا یا نقدی باید غیرصفر باشد")
    txn.gold_change = gold_change or 0
    txn.cash_change = cash_change or 0
    txn.note = note or ""
    db.commit()
    db.refresh(txn)
    return txn


def delete_admin_adjustment(db: Session, user_id: str, txn_id: str) -> None:
    """Remove a manual admin balance row (reverses its effect on the sum)."""
    txn = _get_admin_adjustment_or_404(db, user_id, txn_id)
    db.delete(txn)
    db.commit()


def set_user_blocked(db: Session, user_id: str, is_blocked: bool) -> User:
    user = get_user_or_404(db, user_id)
    user.is_blocked = is_blocked
    if is_blocked and user.registration_key:
        from app.models_db import RegistrationKeyStatusEnum
        user.registration_key.status = RegistrationKeyStatusEnum.banned
    db.commit()
    db.refresh(user)
    return user


def set_user_trading_banned(db: Session, user_id: str, is_trading_banned: bool) -> User:
    user = get_user_or_404(db, user_id)
    user.is_trading_banned = is_trading_banned
    db.commit()
    db.refresh(user)
    return user