"""
Expert desk: live open-order board + Tehran melted-gold dealer hedges.

Buy/sell cards (گرم۱۸) show PENDING (waiting) orders only.
مانده برای تهران nets ACCEPTED orders from the Tehran calendar day
(Asia/Tehran midnight). A waiting order does not move this balance
until it is submitted.
  - ACCEPTED today only (pending and rejected never count)
  - Customer BUY  → cover by buying from Tehran
  - Customer SELL → cover by selling to Tehran
  - When nothing is left open and Tehran hedges cover the remainder, the
    balance reads 0.
  - Yesterday's accepted weight does NOT carry into today's مانده after
    Tehran midnight (use گزارش روزهای قبل for prior days).

Tehran dealers are loaded from Tahesab group «آبشده فروش». Applying a
پوشش / همپوشانی also queues a gold sanad on that dealer's Tahesab card.
"""
import logging
from datetime import datetime, timedelta, date, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

logger = logging.getLogger(__name__)

from app.models_db import (
    Order,
    OrderStatusEnum,
    OrderSideEnum,
    TehranDealer,
    ExpertHedge,
    ExpertHedgeSideEnum,
    ShopBookIntake,
)
from app.services.orders import (
    cached_user_balances,
    order_to_dict,
    weight_equivalent,
    order_total_toman,
    order_customer_fields,
)
from app.services import tahesab

TEHRAN_TZ = ZoneInfo("Asia/Tehran")
_last_orphan_void_at: datetime | None = None
_last_removed_asnad_pull: datetime | None = None


def list_dealers(
    db: Session,
    active_only: bool = False,
    *,
    tahesab_only: bool = True,
) -> list[TehranDealer]:
    """List آبشده‌فروش‌ها. Default: only rows linked to Tahesab (manual app rows hidden)."""
    q = db.query(TehranDealer)
    if tahesab_only:
        q = q.filter(TehranDealer.tahesab_moshtari_id.isnot(None))
    if active_only:
        q = q.filter(TehranDealer.is_active == True)  # noqa: E712
    return q.order_by(TehranDealer.sort_order, TehranDealer.name).all()


def create_dealer(db: Session, name: str, phone: str | None, notes: str | None, sort_order: int = 0) -> TehranDealer:
    raise HTTPException(
        status_code=400,
        detail="افزودن دستی غیرفعال است — آبشده‌فروش فقط از گروه ته‌حساب «آبشده فروش» می‌آید",
    )


def update_dealer(
    db: Session,
    dealer_id: str,
    *,
    name: str | None = None,
    phone: str | None = None,
    notes: str | None = None,
    is_active: bool | None = None,
    sort_order: int | None = None,
) -> TehranDealer:
    row = db.query(TehranDealer).filter(TehranDealer.id == dealer_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="آبشده‌فروش پیدا نشد")
    if name is not None:
        name = name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="نام نمی‌تواند خالی باشد")
        clash = (
            db.query(TehranDealer)
            .filter(TehranDealer.name == name, TehranDealer.id != dealer_id)
            .first()
        )
        if clash:
            raise HTTPException(status_code=400, detail="این نام قبلا ثبت شده است")
        row.name = name
    if phone is not None:
        row.phone = phone or None
    if notes is not None:
        row.notes = notes or None
    if is_active is not None:
        row.is_active = bool(is_active)
    if sort_order is not None:
        row.sort_order = int(sort_order)
    db.commit()
    db.refresh(row)
    return row


BOOKS = (
    ("abshode", "آبشده"),
    ("kartkhan", "نقد کارتخوان"),
    ("motaferaghe", "متفرقه"),
)

# Walk-in shop gold can be added to these two مانده cards only.
SHOP_INTAKE_BOOKS = ("abshode", "motaferaghe")


def shop_intake_open_weight(lots, book: str) -> float:
    """Grams still on the book after cross-book matches."""
    total = 0.0
    for lot in lots:
        if getattr(lot, "book", None) != book:
            continue
        left = float(getattr(lot, "weight_gram18", 0) or 0) - float(
            getattr(lot, "consumed_weight", 0) or 0
        )
        if left > 0:
            total += left
    return total


def consume_shop_intakes(lots, totals: dict) -> None:
    """Move cross-book grams off the shop lot that filled them."""
    for lot in lots:
        extra = float(totals.get(getattr(lot, "id", None)) or 0)
        if extra <= 1e-9:
            continue
        lot.consumed_weight = float(getattr(lot, "consumed_weight", 0) or 0) + extra


def shop_intake_added_weight(lots, book: str) -> float:
    """Grams typed in today, before a later match reduces them."""
    return sum(
        float(getattr(lot, "weight_gram18", 0) or 0)
        for lot in lots
        if getattr(lot, "book", None) == book
    )


def apply_shop_intake(open_buy, open_sell, free_buy, free_sell, intake) -> tuple[float, float]:
    """Shop gold sits on the sell side. A free Tehran hedge then eats that side."""
    buy = max(0.0, float(open_buy) - float(free_buy))
    sell = max(0.0, float(open_sell) + float(intake) - float(free_sell))
    return buy, sell


def shop_intakes_today(db: Session) -> list[ShopBookIntake]:
    start, end = _tehran_today_bounds_utc_naive()
    return (
        db.query(ShopBookIntake)
        .filter(ShopBookIntake.created_at >= start, ShopBookIntake.created_at < end)
        .order_by(ShopBookIntake.created_at.asc())
        .all()
    )


def live_intake_quote(db: Session, book: str) -> float | None:
    """Raw مثقال for a shop lot, so the bot can pair it with an app order.

    آبشده uses the main card's sell. متفرقه uses that card's buy, the same
    quote a متفرقه order locks.
    """
    from app.services import price_cards

    if book == "motaferaghe":
        item_id = price_cards.SPECIAL_CARD_MOTAFEREGHE_ID
        field = "buy"
    else:
        item_id = price_cards._effective_main_source_id()
        field = "sell"
    try:
        card = price_cards.get_card_state(db, int(item_id))
        raw = price_cards.get_raw_item(int(item_id))
        source_id = getattr(card, "price_source_item_id", None) if card else None
        src_card = price_cards.get_card_state(db, int(source_id)) if source_id else None
        effective = price_cards.resolve_effective_item(card, raw, db, source_card=src_card)
    except Exception:
        logger.exception("[expert] shop intake price failed for %s", book)
        return None
    if not effective:
        return None
    val = effective.get(field)
    if val is None:
        return None
    return float(val)


def _shop_intake_grams(weight_gram18: float) -> float:
    try:
        grams = float(weight_gram18)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="وزن نامعتبر است")
    if grams != grams or grams <= 0 or grams > 100_000:
        raise HTTPException(status_code=400, detail="وزن باید بیشتر از صفر و تا ۱۰۰٬۰۰۰ گرم باشد")
    return grams


def _require_shop_book(book: str) -> str:
    if book not in SHOP_INTAKE_BOOKS:
        raise HTTPException(status_code=400, detail="فقط مانده آبشده و متفرقه وزن فروشگاه می‌گیرد")
    return book


def shop_intake_out(row: ShopBookIntake) -> dict:
    weight = float(row.weight_gram18 or 0)
    consumed = float(row.consumed_weight or 0)
    return {
        "id": row.id,
        "book": row.book,
        "weight_gram18": weight,
        "consumed_weight": consumed,
        "open_weight": max(0.0, weight - consumed),
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def _kick_bot_after_intake(db: Session) -> None:
    try:
        from app.services import expert_bot

        if expert_bot.is_enabled(db):
            expert_bot.run_once(db)
    except Exception:
        logger.exception("[expert] bot pass after shop intake failed")


def _shop_intake_today(db: Session, intake_id: str) -> ShopBookIntake:
    row = db.query(ShopBookIntake).filter(ShopBookIntake.id == intake_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="این وزن فروشگاه پیدا نشد")
    start, end = _tehran_today_bounds_utc_naive()
    created = row.created_at
    if created is None or created < start or created >= end:
        raise HTTPException(status_code=400, detail="فقط وزن امروز قابل ویرایش است")
    return row


def add_shop_intake(db: Session, book: str, weight_gram18: float, created_by: str | None = None) -> ShopBookIntake:
    """Add عیار ۷۵۰ grams the shop already holds onto today's مانده."""
    book = _require_shop_book(book)
    grams = _shop_intake_grams(weight_gram18)
    row = ShopBookIntake(
        book=book,
        weight_gram18=grams,
        consumed_weight=0.0,
        quote=live_intake_quote(db, book),
        created_by=(created_by or "").strip() or None,
        created_at=datetime.utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _kick_bot_after_intake(db)
    return row


def update_shop_intake(db: Session, intake_id: str, book: str, weight_gram18: float) -> ShopBookIntake:
    """Change today's shop row. The weight stays at least the grams already used."""
    row = _shop_intake_today(db, intake_id)
    book = _require_shop_book(book)
    grams = _shop_intake_grams(weight_gram18)
    consumed = float(row.consumed_weight or 0)
    if grams + 1e-9 < consumed:
        raise HTTPException(
            status_code=400,
            detail=f"حداقل وزن {consumed:.3f} گرم است، چون این مقدار در معامله استفاده شده",
        )
    if row.book != book:
        row.quote = live_intake_quote(db, book)
    row.book = book
    row.weight_gram18 = grams
    db.commit()
    db.refresh(row)
    _kick_bot_after_intake(db)
    return row


def delete_shop_intake(db: Session, intake_id: str) -> None:
    row = _shop_intake_today(db, intake_id)
    db.delete(row)
    db.commit()
    _kick_bot_after_intake(db)


def order_book(order) -> str:
    """Which مانده this order belongs to."""
    from app.services import price_cards

    if isinstance(order, dict):
        item_id = order.get("goldbridge_item_id")
    else:
        item_id = getattr(order, "goldbridge_item_id", None)
    if item_id and price_cards.is_motaferaghe_card(int(item_id)):
        return "motaferaghe"
    if item_id and price_cards.is_naghd_kartkhan_card(int(item_id)):
        return "kartkhan"
    return "abshode"


def hedge_book(hedge) -> str:
    order = getattr(hedge, "order", None)
    if order is not None:
        return order_book(order)
    stored = getattr(hedge, "book", None)
    if stored in ("abshode", "kartkhan", "motaferaghe"):
        return stored
    return "abshode"


def _motaferaghe_ayar(db: Session) -> float:
    from app.services.motaferaghe_ayar import get_ayar

    return get_ayar(db)


def _price_gaps(db: Session) -> dict:
    from app.services.expert_price_gap import get_gaps

    return get_gaps(db)


def _bot_state(db: Session) -> dict:
    try:
        from app.services.expert_bot import public_state

        return public_state(db)
    except Exception:
        logger.exception("[expert] bot state failed")
        return {"enabled": False, "message": "", "history": [], "held_price": [], "accepted": []}


def _tehran_today_bounds_utc_naive() -> tuple[datetime, datetime]:
    """Inclusive start / exclusive end of Tehran *today*, as naive UTC."""
    local_today = datetime.now(TEHRAN_TZ).date()
    return _tehran_day_bounds_utc_naive(local_today)


def _pending_orders(db: Session) -> list[Order]:
    """Pending orders still inside the countdown."""
    now = datetime.utcnow()
    return (
        db.query(Order)
        .options(joinedload(Order.user))
        .filter(
            Order.status == OrderStatusEnum.pending,
            Order.pending_deadline_at.isnot(None),
            Order.pending_deadline_at > now,
        )
        .order_by(Order.pending_deadline_at.asc())
        .all()
    )


def _accepted_today_orders(db: Session) -> list[Order]:
    """Accepted orders whose accept time falls on Tehran today."""
    start, end = _tehran_today_bounds_utc_naive()
    return (
        db.query(Order)
        .options(joinedload(Order.user))
        .filter(
            Order.status == OrderStatusEnum.accepted,
            Order.tahesab_removed_at.is_(None),
            Order.updated_at >= start,
            Order.updated_at < end,
        )
        .order_by(Order.updated_at.desc())
        .all()
    )


def _visible_hedges(hedges: list[ExpertHedge]) -> list[ExpertHedge]:
    """Drop Tehran rows whose app order was deleted in Tahesab."""
    kept = []
    for hedge in hedges:
        order = getattr(hedge, "order", None)
        if order is not None and getattr(order, "tahesab_removed_at", None):
            continue
        kept.append(hedge)
    return kept


def _sync_orders_removed_in_tahesab(db: Session, user_ids: list[str]) -> None:
    """Match today's app orders to جزئیات حساب and queue a fresh list."""
    global _last_removed_asnad_pull
    from app.models_db import User

    ids = [uid for uid in dict.fromkeys(user_ids) if uid]
    if not ids:
        return
    users = db.query(User).filter(User.id.in_(ids)).all()
    changed = 0
    for user in users:
        changed += tahesab.mark_orders_missing_from_asnad(
            db,
            user,
            tahesab.get_cached_asnad_rows(user),
            asnad_at=getattr(user, "tahesab_asnad_at", None),
        )
    now = datetime.utcnow()
    queued = 0
    if _last_removed_asnad_pull is None or (now - _last_removed_asnad_pull).total_seconds() >= 8:
        _last_removed_asnad_pull = now
        for user in users:
            if tahesab.request_asnad_refresh(db, user, force=False, max_age=8):
                queued += 1
    if changed or queued:
        db.commit()


def _hedges_today(db: Session) -> list[ExpertHedge]:
    start, end = _tehran_today_bounds_utc_naive()
    return (
        db.query(ExpertHedge)
        .options(
            joinedload(ExpertHedge.dealer),
            joinedload(ExpertHedge.order).joinedload(Order.user),
        )
        .filter(ExpertHedge.created_at >= start, ExpertHedge.created_at < end)
        .order_by(ExpertHedge.created_at.desc())
        .all()
    )


def _related_order_brief(db: Session, order: Order | None) -> dict | None:
    if not order:
        return None
    cust = order_customer_fields(db, order)
    weight, ayar = _desk_order_weight(db, order)
    return {
        "id": order.id,
        "side": order.side.value if hasattr(order.side, "value") else order.side,
        "status": order.status.value if hasattr(order.status, "value") else order.status,
        "customer_name": cust.get("customer_name"),
        "customer_code": cust.get("customer_code"),
        "weight_gram18": weight,
        "physical_weight": float(weight_equivalent(order)),
        "goldbridge_item_id": order.goldbridge_item_id,
        "motaferaghe_ayar": ayar,
        "mesghal17_price_at_submit": order.mesghal17_price_at_submit,
        "created_at": order.created_at,
        "updated_at": order.updated_at,
    }


def _dealer_out(d: TehranDealer) -> dict:
    return {
        "id": d.id,
        "name": d.name,
        "phone": d.phone,
        "notes": d.notes,
        "is_active": bool(d.is_active),
        "sort_order": int(d.sort_order or 0),
        "tahesab_moshtari_id": d.tahesab_moshtari_id,
        "tahesab_synced_at": d.tahesab_synced_at,
        "created_at": d.created_at,
    }


def _hedge_out(db: Session, h: ExpertHedge) -> dict:
    return {
        "id": h.id,
        "dealer_id": h.dealer_id,
        "dealer_name": h.dealer.name if h.dealer else "—",
        "dealer_moshtari_id": h.dealer.tahesab_moshtari_id if h.dealer else None,
        "side": h.side.value if hasattr(h.side, "value") else h.side,
        "weight_gram18": float(h.weight_gram18),
        "price_mesghal17": float(h.price_mesghal17) if h.price_mesghal17 is not None else None,
        "related_order_id": h.related_order_id,
        "related_order": _related_order_brief(db, h.order),
        "note": h.note,
        "created_by": h.created_by,
        "created_at": h.created_at,
        "tahesab_factor_code": h.tahesab_factor_code,
        "tahesab_sync_needed": bool(h.tahesab_sync_needed),
        "book": hedge_book(h),
    }


def _prime_hedge_cache(db: Session, order_ids: list[str], cache: dict[str, float]) -> None:
    """One query for every order's covered grams. Missing orders are zero."""
    missing = [order_id for order_id in order_ids if order_id not in cache]
    if not missing:
        return
    for order_id in missing:
        cache[order_id] = 0.0
    rows = (
        db.query(
            ExpertHedge.related_order_id,
            func.coalesce(func.sum(ExpertHedge.weight_gram18), 0),
        )
        .filter(ExpertHedge.related_order_id.in_(missing))
        .group_by(ExpertHedge.related_order_id)
        .all()
    )
    for order_id, total in rows:
        cache[order_id] = float(total or 0)


def _order_hedged_weight(db: Session, order_id: str, cache: dict[str, float] | None = None) -> float:
    if cache is not None and order_id in cache:
        return cache[order_id]
    rows = db.query(ExpertHedge).filter(ExpertHedge.related_order_id == order_id).all()
    total = sum(float(r.weight_gram18) for r in rows)
    if cache is not None:
        cache[order_id] = total
    return total


def _desk_order_weight(db: Session, order: Order) -> tuple[float, float | None]:
    """(weight on the desk, عیار used). متفرقه weight is the 750 equivalent."""
    from app.services import price_cards
    from app.services.motaferaghe_ayar import get_ayar, to_desk_weight

    physical = float(weight_equivalent(order))
    item_id = getattr(order, "goldbridge_item_id", None)
    if item_id and price_cards.is_motaferaghe_card(int(item_id)):
        ayar = get_ayar(db)
        return to_desk_weight(physical, ayar), ayar
    return physical, None


def _enrich_order(db: Session, order: Order, hedge_cache: dict[str, float]) -> dict:
    d = order_to_dict(db, order)
    physical = float(weight_equivalent(order))
    w, ayar = _desk_order_weight(db, order)
    hedged = _order_hedged_weight(db, order.id, hedge_cache)
    covered = float(getattr(order, "bot_covered_weight", 0) or 0)
    d["weight_gram18"] = w
    d["physical_weight"] = physical
    d["motaferaghe_ayar"] = ayar
    d["money_toman"] = order_total_toman(order)
    d["hedged_weight"] = hedged
    d["open_hedge_weight"] = max(0.0, w - hedged - covered)
    d["is_fully_hedged"] = hedged >= w - 1e-6
    return d


def _side_bucket(orders: list[dict]) -> dict:
    return {
        "count": len(orders),
        "weight": sum(float(o.get("weight_gram18") or 0) for o in orders),
        "money": sum(float(o.get("money_toman") or 0) for o in orders),
        "open_weight": sum(float(o.get("open_hedge_weight") or 0) for o in orders),
    }


def get_desk(db: Session) -> dict:
    try:
        _sync_orders_removed_in_tahesab(
            db, [o.user_id for o in _accepted_today_orders(db) if o.user_id]
        )
    except Exception:
        logger.exception("[expert] reconcile orders removed in Tahesab failed")

    hedge_cache: dict[str, float] = {}
    pending_rows = _pending_orders(db)
    accepted_rows = _accepted_today_orders(db)
    _prime_hedge_cache(db, [o.id for o in pending_rows] + [o.id for o in accepted_rows], hedge_cache)
    with cached_user_balances():
        pending = [_enrich_order(db, o, hedge_cache) for o in pending_rows]
        accepted = [_enrich_order(db, o, hedge_cache) for o in accepted_rows]

    pending_buy = [o for o in pending if o.get("side") == "buy"]
    pending_sell = [o for o in pending if o.get("side") == "sell"]
    accepted_buy = [o for o in accepted if o.get("side") == "buy"]
    accepted_sell = [o for o in accepted if o.get("side") == "sell"]

    # Top buy/sell cards: waiting orders only.
    pending_buy_bucket = _side_bucket(pending_buy)
    pending_sell_bucket = _side_bucket(pending_sell)

    hedges = _visible_hedges(_hedges_today(db))
    intakes = shop_intakes_today(db)

    def _book_snapshot(book_key: str, title: str) -> dict:
        buys = [o for o in accepted if order_book(o) == book_key and o.get("side") == "buy"]
        sells = [o for o in accepted if order_book(o) == book_key and o.get("side") == "sell"]
        buy_bucket = _side_bucket(buys)
        sell_bucket = _side_bucket(sells)
        free_buy = sum(
            float(h.weight_gram18)
            for h in hedges
            if hedge_book(h) == book_key
            and h.side == ExpertHedgeSideEnum.buy_from_dealer
            and not h.related_order_id
        )
        free_sell = sum(
            float(h.weight_gram18)
            for h in hedges
            if hedge_book(h) == book_key
            and h.side == ExpertHedgeSideEnum.sell_to_dealer
            and not h.related_order_id
        )
        manual = shop_intake_open_weight(intakes, book_key)
        book_open_buy, book_open_sell = apply_shop_intake(
            buy_bucket["open_weight"],
            sell_bucket["open_weight"],
            free_buy,
            free_sell,
            manual,
        )
        book_net = book_open_sell - book_open_buy
        if abs(book_net) < 0.001:
            book_dir = "balanced"
            book_net = 0.0
        elif book_net > 0:
            book_dir = "sell_to_tehran"
        else:
            book_dir = "buy_from_tehran"
        cover = None
        if book_dir == "sell_to_tehran":
            cover = {
                "book": book_key,
                "side": "sell_to_dealer",
                "weight_gram18": abs(book_net),
                "net_direction": book_dir,
            }
        elif book_dir == "buy_from_tehran":
            cover = {
                "book": book_key,
                "side": "buy_from_dealer",
                "weight_gram18": abs(book_net),
                "net_direction": book_dir,
            }
        return {
            "key": book_key,
            "title": title,
            "net_weight": book_net,
            "net_direction": book_dir,
            "open_buy_weight": book_open_buy,
            "open_sell_weight": book_open_sell,
            "matched_weight": min(buy_bucket["weight"], sell_bucket["weight"]),
            "suggested_cover": cover,
            "shop_added_weight": shop_intake_added_weight(intakes, book_key),
        }

    book_rows = [_book_snapshot(key, title) for key, title in BOOKS]
    abshode_book = book_rows[0]
    net = abshode_book["net_weight"]
    direction = abshode_book["net_direction"]
    open_buy = abshode_book["open_buy_weight"]
    open_sell = abshode_book["open_sell_weight"]
    matched = abshode_book["matched_weight"]
    suggested_cover = abshode_book["suggested_cover"]
    hedged_buy = sum(
        float(h.weight_gram18)
        for h in hedges
        if h.side == ExpertHedgeSideEnum.buy_from_dealer and hedge_book(h) == "abshode"
    )
    hedged_sell = sum(
        float(h.weight_gram18)
        for h in hedges
        if h.side == ExpertHedgeSideEnum.sell_to_dealer and hedge_book(h) == "abshode"
    )

    uncovered_buy = [o for o in pending_buy if float(o.get("open_hedge_weight") or 0) > 1e-6]
    uncovered_sell = [o for o in pending_sell if float(o.get("open_hedge_weight") or 0) > 1e-6]

    # Soft-refresh آبشده فروشان from Tahesab when cache is stale (never blocks desk).
    dealers_sync = {"ok": False, "reason": "skipped"}
    try:
        dealers_sync = tahesab.sync_abshode_sellers_from_tahesab(db, force=False)
    except Exception:
        logger.exception("[expert] soft sync آبشده فروشان failed")
    # Drop leftover app-only dealers even if Tahesab pull is pending/offline.
    try:
        tahesab.deactivate_manual_abshode_sellers(db)
    except Exception:
        logger.exception("[expert] deactivate manual آبشده‌فروش failed")
    # Re-queue DoDeleteSanad for hedges removed from the app before void shipped.
    global _last_orphan_void_at
    now = datetime.utcnow()
    if _last_orphan_void_at is None or (now - _last_orphan_void_at).total_seconds() >= 120:
        try:
            n = tahesab.enqueue_orphan_hedge_deletes(db)
            if n:
                db.commit()
            _last_orphan_void_at = now
        except Exception:
            logger.exception("[expert] orphan hedge void sweep failed")

    return {
        "buy_orders": pending_buy,
        "sell_orders": pending_sell,
        "accepted_buy_orders": accepted_buy,
        "accepted_sell_orders": accepted_sell,
        "totals": {
            "buy": {
                "count": pending_buy_bucket["count"],
                "weight": pending_buy_bucket["weight"],
                "money": pending_buy_bucket["money"],
                "pending_count": len(pending_buy),
                "accepted_count": len(accepted_buy),
            },
            "sell": {
                "count": pending_sell_bucket["count"],
                "weight": pending_sell_bucket["weight"],
                "money": pending_sell_bucket["money"],
                "pending_count": len(pending_sell),
                "accepted_count": len(accepted_sell),
            },
            "pending_count": len(pending),
            "accepted_count": len(accepted),
            "net_weight": net,
            "net_direction": direction,
            "hedged_buy_weight": hedged_buy,
            "hedged_sell_weight": hedged_sell,
            "open_buy_weight": open_buy,
            "open_sell_weight": open_sell,
            "matched_weight": matched,
            "suggested_cover": suggested_cover,
            "books": book_rows,
            "uncovered_pending": {
                "buy_weight": sum(float(o.get("open_hedge_weight") or 0) for o in uncovered_buy),
                "sell_weight": sum(float(o.get("open_hedge_weight") or 0) for o in uncovered_sell),
                "buy_count": len(uncovered_buy),
                "sell_count": len(uncovered_sell),
            },
        },
        "dealers": [_dealer_out(d) for d in list_dealers(db, active_only=False)],
        "hedges": [_hedge_out(db, h) for h in hedges],
        "session_day": datetime.now(TEHRAN_TZ).date().isoformat(),
        "dealers_sync": dealers_sync,
        "abshode_sellers_group": getattr(
            tahesab.settings, "TAHESAB_ABSHODE_SELLERS_GROUP", "آبشده فروش"
        ),
        "bot": _bot_state(db),
        "motaferaghe_ayar": _motaferaghe_ayar(db),
        "price_gaps": _price_gaps(db),
        "shop_intakes": [shop_intake_out(row) for row in reversed(intakes)],
    }


def create_hedge(
    db: Session,
    *,
    dealer_id: str,
    related_order_id: str | None,
    side: str | None,
    weight_gram18: float | None,
    price_mesghal17: float | None,
    note: str | None,
    created_by: str | None,
    book: str | None = None,
) -> dict:
    dealer = db.query(TehranDealer).filter(TehranDealer.id == dealer_id).first()
    if not dealer or not dealer.is_active:
        raise HTTPException(status_code=404, detail="آبشده‌فروش فعال پیدا نشد")
    if getattr(dealer, "tahesab_moshtari_id", None) is None:
        raise HTTPException(
            status_code=400,
            detail="این آبشده‌فروش از ته‌حساب نیست — فقط اعضای گروه «آبشده فروش» مجازند",
        )

    if price_mesghal17 is None or float(price_mesghal17) <= 0:
        raise HTTPException(status_code=400, detail="فی مثقال معامله با تهران الزامی است")
    price = float(price_mesghal17)

    if related_order_id:
        order = db.query(Order).filter(Order.id == related_order_id).first()
        if not order:
            raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
        if order.status not in (OrderStatusEnum.pending, OrderStatusEnum.accepted):
            raise HTTPException(status_code=400, detail="فقط سفارش‌های در انتظار یا تاییدشده قابل تخصیص هستند")
        hedge_side = (
            ExpertHedgeSideEnum.buy_from_dealer
            if order.side == OrderSideEnum.buy
            else ExpertHedgeSideEnum.sell_to_dealer
        )
        order_w, _ayar = _desk_order_weight(db, order)
        already = _order_hedged_weight(db, order.id)
        remaining = max(0.0, order_w - already)
        w = float(weight_gram18) if weight_gram18 is not None else remaining
        if w <= 0:
            raise HTTPException(status_code=400, detail="وزن باید بزرگتر از صفر باشد")
        if w > remaining + 1e-6:
            raise HTTPException(
                status_code=400,
                detail=f"حداکثر وزن قابل تخصیص برای این سفارش {remaining:.3f} گرم ۱۸ است",
            )
    else:
        if side not in ("buy_from_dealer", "sell_to_dealer"):
            raise HTTPException(status_code=400, detail="نوع معامله با آبشده‌فروش نامعتبر است")
        if weight_gram18 is None or float(weight_gram18) <= 0:
            raise HTTPException(status_code=400, detail="وزن باید بزرگتر از صفر باشد")
        hedge_side = ExpertHedgeSideEnum(side)
        w = float(weight_gram18)
        order = None

    row = ExpertHedge(
        dealer_id=dealer_id,
        side=hedge_side,
        weight_gram18=w,
        price_mesghal17=price,
        related_order_id=related_order_id,
        note=note or None,
        created_by=created_by,
        tahesab_sync_needed=True,
        book=order_book(order) if order is not None else (book if book in ("abshode", "kartkhan", "motaferaghe") else "abshode"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    row.dealer = dealer
    if related_order_id:
        row.order = (
            db.query(Order)
            .options(joinedload(Order.user))
            .filter(Order.id == related_order_id)
            .first()
        )

    # Mirror the hedge onto the dealer card in Tahesab (گروه آبشده فروشان).
    try:
        tahesab.sync_hedge_to_tahesab(db, row)
        db.refresh(row)
    except Exception:
        logger.exception("[expert] Tahesab hedge sync failed for %s", row.id)

    return _hedge_out(db, row)


def sync_dealers_from_tahesab(db: Session) -> dict:
    """Force-refresh آبشده فروشان → tehran_dealers."""
    result = tahesab.sync_abshode_sellers_from_tahesab(db, force=True)
    try:
        tahesab.deactivate_manual_abshode_sellers(db)
    except Exception:
        logger.exception("[expert] deactivate manual آبشده‌فروش failed")
    result["dealers"] = [_dealer_out(d) for d in list_dealers(db, active_only=False)]
    return result


def delete_hedge(db: Session, hedge_id: str) -> None:
    row = (
        db.query(ExpertHedge)
        .options(joinedload(ExpertHedge.dealer), joinedload(ExpertHedge.order))
        .filter(ExpertHedge.id == hedge_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="تراکنش پیدا نشد")
    # Void the dealer sanad in Tahesab (or cancel a still-queued create).
    # Do not drop the local row if a known Factor_Code failed to queue — otherwise
    # the sanad stays on the آبشده‌فروش card with no way to retry from the report.
    try:
        voided = tahesab.void_hedge_in_tahesab(db, row)
    except Exception as exc:
        logger.exception("[expert] Tahesab void failed for hedge %s", hedge_id)
        raise HTTPException(
            status_code=502,
            detail="حذف از ته‌حساب ناموفق بود — عامل ویندوز/API را بررسی کنید و دوباره تلاش کنید",
        ) from exc
    if (
        tahesab.is_configured()
        and voided.get("factor_code")
        and not voided.get("delete_queued")
        and not voided.get("cancelled_jobs")
    ):
        raise HTTPException(
            status_code=502,
            detail="حذف سند ته‌حساب در صف قرار نگرفت — عامل پل ته‌حساب را روشن کنید",
        )
    db.delete(row)
    db.commit()


def _tehran_day_bounds_utc_naive(day: date) -> tuple[datetime, datetime]:
    """Inclusive start / exclusive end of a Tehran calendar day, as naive UTC."""
    start_local = datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=TEHRAN_TZ)
    end_local = start_local + timedelta(days=1)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)
    return start_utc, end_utc


def get_day_report(db: Session, day: date) -> dict:
    """Hedges + accepted orders that occurred on a Tehran calendar day."""
    start, end = _tehran_day_bounds_utc_naive(day)
    hedges = (
        db.query(ExpertHedge)
        .options(
            joinedload(ExpertHedge.dealer),
            joinedload(ExpertHedge.order).joinedload(Order.user),
        )
        .filter(ExpertHedge.created_at >= start, ExpertHedge.created_at < end)
        .order_by(ExpertHedge.created_at.desc())
        .all()
    )
    accepted = (
        db.query(Order)
        .options(joinedload(Order.user))
        .filter(
            Order.status == OrderStatusEnum.accepted,
            Order.tahesab_removed_at.is_(None),
            Order.updated_at >= start,
            Order.updated_at < end,
        )
        .order_by(Order.updated_at.desc())
        .all()
    )
    try:
        _sync_orders_removed_in_tahesab(db, [o.user_id for o in accepted if o.user_id])
        accepted = [o for o in accepted if not getattr(o, "tahesab_removed_at", None)]
    except Exception:
        logger.exception("[expert] day-report reconcile failed")
    hedges = _visible_hedges(hedges)
    hedge_cache: dict[str, float] = {}
    _prime_hedge_cache(db, [o.id for o in accepted], hedge_cache)
    with cached_user_balances():
        accepted_out = [_enrich_order(db, o, hedge_cache) for o in accepted]
    return {
        "date": day.isoformat(),
        "hedges": [_hedge_out(db, h) for h in hedges],
        "accepted_orders": accepted_out,
        "hedge_count": len(hedges),
        "accepted_count": len(accepted_out),
    }
