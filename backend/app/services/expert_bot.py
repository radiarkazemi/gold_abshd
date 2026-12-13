"""
Expert-desk bot.

While the switch is on, the bot reads each order's locked مثقال after
the customer's commission is set aside. A buy and a sell are submitted
only when those prices are the same market: the raw buy and the raw
sell differ by the board's own buy/sell gap, which is the remaining
spread. Example: a buy at 111,040,000 and a sell at 110,870,000.

If the price is different, that order stays pending until the opposite
side arrives at that same price. The bot does not submit it on its own.
After a pair is submitted, the grams that do not cancel are announced
as پوشش تهران. The bot never creates that hedge and never rejects.
"""
import asyncio
import json
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models_db import AppSetting, ExpertHedgeSideEnum, Order, ShopBookIntake
from app.services import expert_desk, price_cards
from app.services.orders import (
    cached_user_balances,
    decide_order,
    get_user_balance,
    is_active_pending,
    lacks_shop_balance,
    weight_equivalent,
)

logger = logging.getLogger(__name__)

ENABLED_KEY = "expert_bot_enabled"
STATE_KEY = "expert_bot_state"
_lock = threading.Lock()
_bot_accepted_ids: list[str] = []
_bot_accepted_lock = threading.Lock()
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def note_bot_accept(order_id: str) -> None:
    """Remember an accept so the admin orders page can drop that request."""
    with _bot_accepted_lock:
        _bot_accepted_ids.append(str(order_id))


def drain_bot_accepts() -> list[str]:
    with _bot_accepted_lock:
        ids = list(_bot_accepted_ids)
        _bot_accepted_ids.clear()
        return ids


def is_enabled(db: Session) -> bool:
    row = db.query(AppSetting).filter(AppSetting.key == ENABLED_KEY).first()
    return bool(row and row.value == "true")


def public_state(db: Session) -> dict:
    raw = _read_state(db)
    raw["enabled"] = is_enabled(db)
    return raw


def set_enabled(db: Session, enabled: bool, *, by: str | None = None) -> dict:
    _write_flag(db, enabled)
    who = (by or "").strip()
    if not enabled:
        state = _read_state(db)
        state["enabled"] = False
        state["message"] = "ربات خاموش است. هیچ معامله‌ای تایید یا رد نمی‌شود."
        state["ran_at"] = datetime.utcnow().isoformat()
        _push_history(state, "ربات خاموش شد" + (f" توسط {who}" if who else "") + ".")
        _write_state(db, state)
        return public_state(db)
    state = _read_state(db)
    _push_history(state, "ربات روشن شد" + (f" توسط {who}" if who else "") + ".")
    _write_state(db, state)
    return run_once(db)


def run_once(db: Session) -> dict:
    """One netting pass. No-op when the switch is off or a pass is already running."""
    if not _lock.acquire(blocking=False):
        return public_state(db)
    try:
        if not is_enabled(db):
            return public_state(db)
        return _tick(db)
    finally:
        _lock.release()


KIND_ORDER = ("abshode", "kartkhan", "motaferaghe")


def market_key(side: str, quote: float, spread: float, kind: str = "abshode") -> int:
    """One number for a buy and a sell from the same board.

    ``quote`` is the locked raw مثقال (commission already removed).
    ``spread`` is the board's raw buy minus raw sell. A sell is shifted
    up by that spread so it lines up with the buy from the same moment.

    متفرقه and نقد کارتخوان are priced from the main-card buy, so their
    quote already is that buy. They are not shifted again.
    """
    base = round(float(quote))
    if kind in ("motaferaghe", "kartkhan"):
        return base
    if side == "sell":
        return base + round(float(spread))
    return base


def _kind_rank(kind: str | None) -> int:
    try:
        return KIND_ORDER.index(kind or "abshode")
    except ValueError:
        return 0


def _pair_allowance(buy_kind: str, sell_kind: str, gaps: dict) -> int:
    """Toman the price may move against the shop after the quotes are aligned.

    One number covers both ways. آبشده with آبشده uses that number when
    either side is already locked. A متفرقه side with آبشده uses the sell
    entry. کارتخوان with آبشده, and کارتخوان with متفرقه, use their own.
    """
    buy_kind = buy_kind or "abshode"
    sell_kind = sell_kind or "abshode"
    pair = {buy_kind, sell_kind}
    if pair == {"abshode"}:
        raw = gaps.get("abshode_abshode")
    elif pair == {"abshode", "motaferaghe"}:
        raw = gaps.get("abshode_motaferaghe")
    elif pair == {"abshode", "kartkhan"}:
        raw = gaps.get("abshode_kartkhan")
    elif pair == {"motaferaghe", "kartkhan"}:
        raw = gaps.get("motaferaghe_kartkhan")
    else:
        raw = 0
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _gap_allowed(gap: int, allowance: int) -> bool:
    """True when sell_key - buy_key may still be paired.

    A gap of zero is the same مظنه. A negative gap means the later price
    moved in the shop's favor and has no ceiling. A positive gap is the
    move against the shop: it must stay under the saved اختلاف. Landing
    on that number is already out.
    """
    if gap <= 0:
        return True
    return gap < max(0, allowance)


def plan_tick(
    rows: list[dict],
    *,
    spread: float = 0.0,
    tehran_weight: float = 0.0,
    tehran_direction: str = "balanced",
    remains: list[dict] | None = None,
    gaps: dict | None = None,
) -> dict:
    """
    Decide which pending rows to accept.

    A row is {id, side, weight, quote, price_status, kind}. آبشده is
    taken before نقد کارتخوان, and نقد کارتخوان before متفرقه, for the
    exact مظنه and for a price inside the saved اختلاف at the same time.
    An exact متفرقه does not jump ahead of an آبشده pair inside that
    اختلاف. Inside one kind the exact مظنه still beats a different price,
    and a remaining balance beats an order still in line. The اختلاف
    limits only the move against the shop. A later price in the shop's
    favor has no ceiling, and a gap equal to the اختلاف is already out.
    """
    del tehran_weight, tehran_direction  # kept so older callers still run
    held = []
    groups: dict[int, dict[str, list]] = {}
    remain_units: list[dict] = []
    for rem in remains or []:
        if rem.get("quote") is None:
            continue
        side = rem.get("side")
        if side not in ("buy", "sell"):
            continue
        kind = rem.get("kind") or "abshode"
        weight = float(rem.get("weight") or 0)
        if weight <= 1e-9:
            continue
        key = market_key(side, rem["quote"], spread, kind)
        remain_units.append(
            {
                "order": {"id": rem["id"]} if rem.get("id") else None,
                "left": weight,
                "key": key,
                "kind": kind,
                "side": side,
                "remain": True,
            }
        )

    for row in rows:
        if row.get("price_status") == "unknown" or row.get("quote") is None:
            held.append(row)
            continue
        side = row.get("side")
        if side not in ("buy", "sell"):
            continue
        kind = row.get("kind") or "abshode"
        key = market_key(side, row["quote"], spread, kind)
        groups.setdefault(key, {"buy": [], "sell": []})[side].append(row)

    accept: list[dict] = []
    accepted_ids: set = set()
    covers: list[dict] = []
    keys = set(groups) | {unit["key"] for unit in remain_units}
    gaps = gaps or {}
    seq = 0

    def next_seq() -> int:
        nonlocal seq
        seq += 1
        return seq

    for unit in remain_units:
        unit["seq"] = next_seq()

    def _closest_pair(buys: list[dict], sells: list[dict]):
        best = None
        for sell in sells:
            if sell["left"] <= 1e-9:
                continue
            for buy in buys:
                if buy["left"] <= 1e-9:
                    continue
                gap = abs(sell["key"] - buy["key"])
                if best is None or gap < best[0]:
                    best = (gap, buy, sell)
        return best

    # A book's own buys and sells already net on its card, at every price.
    # Only the surplus side is free for a new order. Otherwise a 5g buy
    # is swallowed by a sell that existing buys already use, and the
    # leftover never reaches متفرقه.
    for kind in KIND_ORDER:
        book_buys = [u for u in remain_units if u["kind"] == kind and u["side"] == "buy"]
        book_sells = [u for u in remain_units if u["kind"] == kind and u["side"] == "sell"]
        while True:
            found = _closest_pair(book_buys, book_sells)
            if found is None:
                break
            _, buy, sell = found
            take = min(buy["left"], sell["left"])
            if take <= 1e-9:
                break
            buy["left"] -= take
            sell["left"] -= take

    def note_cover(buy: dict, sell: dict, take: float) -> None:
        if buy["kind"] == sell["kind"] or take <= 1e-9:
            return
        buy_order = buy.get("order")
        sell_order = sell.get("order")
        covers.append(
            {
                "buy_id": buy_order["id"] if buy_order else None,
                "sell_id": sell_order["id"] if sell_order else None,
                "weight": take,
                "buy_new": not buy.get("remain"),
                "sell_new": not sell.get("remain"),
            }
        )

    def units(key: int, side: str) -> list[dict]:
        built: list[dict] = []
        pending = list(groups.get(key, {}).get(side, []))
        for kind in KIND_ORDER:
            for unit in remain_units:
                if (
                    unit["key"] == key
                    and unit["side"] == side
                    and unit["kind"] == kind
                    and unit["left"] > 1e-9
                ):
                    built.append(unit)
            for row in pending:
                if (row.get("kind") or "abshode") == kind:
                    built.append(
                        {
                            "order": row,
                            "left": float(row.get("weight") or 0),
                            "key": key,
                            "kind": kind,
                            "side": side,
                            "remain": False,
                            "seq": next_seq(),
                        }
                    )
        return built

    side_units = {
        key: {"buy": units(key, "buy"), "sell": units(key, "sell")} for key in keys
    }

    # Exact مظنه and the saved اختلاف are one list. Kind comes first, so
    # an آبشده sell inside the اختلاف is used before an exact متفرقه.
    # Inside one kind the exact price still wins, then a nearer price.
    open_buys = [unit for bucket in side_units.values() for unit in bucket["buy"]]
    open_sells = [unit for bucket in side_units.values() for unit in bucket["sell"]]
    while True:
        best = None
        for sell in open_sells:
            if sell["left"] <= 1e-9:
                continue
            for buy in open_buys:
                if buy["left"] <= 1e-9:
                    continue
                gap = sell["key"] - buy["key"]
                allowance = _pair_allowance(buy["kind"], sell["kind"], gaps)
                if not _gap_allowed(gap, allowance):
                    continue
                rank = (
                    _kind_rank(buy["kind"]),
                    _kind_rank(sell["kind"]),
                    0 if gap == 0 else 1,
                    0 if buy.get("remain") else 1,
                    0 if sell.get("remain") else 1,
                    abs(gap),
                    buy.get("seq", 0),
                    sell.get("seq", 0),
                )
                if best is None or rank < best[0]:
                    best = (rank, buy, sell)
        if best is None:
            break
        _, buy, sell = best
        take = min(buy["left"], sell["left"])
        if take <= 1e-9:
            break
        buy["left"] -= take
        sell["left"] -= take
        note_cover(buy, sell, take)
        for unit in (buy, sell):
            order = unit["order"]
            if order is not None and not unit.get("remain") and order["id"] not in accepted_ids:
                accepted_ids.add(order["id"])
                accept.append(order)

    waiting = []
    for bucket in groups.values():
        for side in ("buy", "sell"):
            for row in bucket[side]:
                if row["id"] not in accepted_ids:
                    waiting.append(row)
    if accept:
        reason = None
    elif waiting:
        reason = "one_side"
    elif held:
        reason = "price_only"
    else:
        reason = "no_eligible"
    accept.sort(key=lambda row: (_kind_rank(row.get("kind")), 0 if row.get("side") == "buy" else 1))
    return {
        "accept": accept,
        "held": held,
        "waiting": waiting,
        "skipped_reason": reason,
        "from_tehran": False,
        "covers": covers,
    }


def _take_from_overlap(rows: list[dict], weight: float) -> list[dict]:
    """Whole orders that fit in the open Tehran grams, in desk order."""
    remaining = float(weight)
    chosen = []
    for row in rows:
        w = float(row.get("weight") or 0)
        if w > 1e-9 and w <= remaining + 1e-6:
            chosen.append(row)
            remaining -= w
    return chosen


def net_overlap(buy_open: float, sell_open: float) -> tuple[float, str]:
    """Same sign as the desk: sell surplus → sell to Tehran, buy surplus → buy from Tehran."""
    net = float(sell_open) - float(buy_open)
    if abs(net) < 0.001:
        return 0.0, "balanced"
    if net > 0:
        return net, "sell_to_tehran"
    return abs(net), "buy_from_tehran"


def build_message(
    *,
    accepted: list[dict],
    held: list[dict],
    skipped_reason: str | None,
    overlap_weight: float,
    overlap_direction: str,
    matched: float,
    from_tehran: bool = False,
    waiting: list[dict] | None = None,
) -> str:
    parts: list[str] = []
    if accepted:
        buy_rows = [r for r in accepted if r.get("side") == "buy"]
        sell_rows = [r for r in accepted if r.get("side") == "sell"]
        buy_w = sum(float(r.get("weight") or 0) for r in buy_rows)
        sell_w = sum(float(r.get("weight") or 0) for r in sell_rows)
        parts.append(
            "تایید خودکار: "
            f"{_fa_int(len(buy_rows))} خرید به جمع {_fa_g(buy_w)} گرم و "
            f"{_fa_int(len(sell_rows))} فروش به جمع {_fa_g(sell_w)} گرم. "
            f"تهاتر داخلی {_fa_g(matched)} گرم."
        )
        if any(r.get("kind") not in (None, "abshode") for r in accepted):
            parts.append(
                "اولویت با آبشده است، بعد نقد کارتخوان، و در آخر متفرقه. "
                "اختلاف ذخیره‌شده هم‌زمان با همان مظنه سنجیده می‌شود و متفرقه همان قیمت "
                "از آبشده داخل اختلاف جلو نمی‌زند."
            )
        if from_tehran:
            parts.append("این وزن از مانده باز تهران کم شد.")
    elif skipped_reason == "one_side":
        parts.append(
            "برای این مظنه هنوز سفارش مخالف با همان قیمت نیامده. "
            "ربات صبر می‌کند و چیزی را تایید نمی‌کند."
        )
    elif skipped_reason == "larger_than_tehran":
        parts.append("وزن معامله از مانده باز تهران بیشتر است. ربات آن را تایید نمی‌کند.")
    elif skipped_reason == "price_only":
        parts.append("معاملات در انتظار تغییر مظنه دارند و کنار گذاشته شده‌اند.")
    elif skipped_reason == "accept_failed":
        parts.append("تایید خودکار انجام نشد.")
    else:
        parts.append("معامله در انتظاری برای تهاتر نیست.")
    if waiting:
        parts.append(
            f"{_fa_int(len(waiting))} معامله با قیمت دیگر مانده تا سفارش مخالف با همان مظنه بیاید."
        )
    if held:
        parts.append(
            f"{_fa_int(len(held))} معامله کنار گذاشته شد تا تغییر مظنه را دستی تایید یا رد کنید. "
            "بعد از تایید، وزن آن در همپوشانی می‌آید."
        )
    parts.append(_overlap_sentence(overlap_weight, overlap_direction))
    return " ".join(parts)


def _run_tick_in_session() -> None:
    """One pass on its own connection, off the request loop."""
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        if is_enabled(db):
            run_once(db)
    finally:
        db.close()


async def loop() -> None:
    """Background pass. The switch defaults off, so this sleeps until an admin turns it on.

    The pass runs on a worker thread. A tick that reads the whole day must
    not freeze price updates and order placement on the client and the desk.
    """
    await asyncio.sleep(5)
    logger.info("[expert-bot] loop started")
    while True:
        try:
            await asyncio.to_thread(_run_tick_in_session)
        except Exception:
            logger.exception("[expert-bot] tick failed")
        try:
            await _broadcast_bot_accepts()
        except Exception:
            logger.exception("[expert-bot] admin notify failed")
        await asyncio.sleep(4)


async def _broadcast_bot_accepts() -> None:
    """Tell every open admin orders page that the bot accepted these orders.

    The desk and the سفارش‌ها page only drop a row when they hear
    order_updated. The bot used to commit the accept and stay quiet.
    """
    ids = drain_bot_accepts()
    if not ids:
        return
    from app.db import SessionLocal
    from app.services.orders import order_to_dict
    from app.ws_manager import manager

    db = SessionLocal()
    try:
        orders = db.query(Order).filter(Order.id.in_(ids)).all()
        payloads = [order_to_dict(db, order) for order in orders]
    finally:
        db.close()
    for payload in payloads:
        await manager.broadcast_to_admins({"type": "order_updated", "order": payload})


def _apply_covers(db: Session, covers: list[dict], accepted_now: set) -> None:
    """Take cross-book grams off both orders so each مانده actually moves.

    A cover is skipped when the new order on that side was not accepted.
    """
    totals: dict[str, float] = {}
    for cover in covers:
        buy_id = cover.get("buy_id")
        sell_id = cover.get("sell_id")
        if cover.get("buy_new") and buy_id not in accepted_now:
            continue
        if cover.get("sell_new") and sell_id not in accepted_now:
            continue
        weight = float(cover.get("weight") or 0)
        if weight <= 1e-9:
            continue
        for order_id in (buy_id, sell_id):
            if order_id:
                totals[order_id] = totals.get(order_id, 0.0) + weight
    if not totals:
        return
    rows = db.query(Order).filter(Order.id.in_(list(totals))).all()
    for row in rows:
        row.bot_covered_weight = float(row.bot_covered_weight or 0) + totals[row.id]
    lots = db.query(ShopBookIntake).filter(ShopBookIntake.id.in_(list(totals))).all()
    expert_desk.consume_shop_intakes(lots, totals)
    db.commit()


def _tick(db: Session) -> dict:
    from fastapi import HTTPException

    pending_ids = [o.id for o in expert_desk._pending_orders(db)]
    pending = []
    by_id = {}
    if pending_ids:
        loaded = (
            db.query(Order)
            .options(joinedload(Order.user))
            .filter(Order.id.in_(pending_ids))
            .all()
        )
        by_id = {o.id: o for o in loaded}
        pending = [by_id[i] for i in pending_ids if i in by_id]
    gold = [o for o in pending if _is_gold(o)]
    coins = [o for o in pending if not _is_gold(o)]

    rows = []
    briefs = {}
    with cached_user_balances():
        for order in gold:
            if not _bot_may_accept(db, order):
                continue
            live = _live_raw_price(db, order)
            kind = _order_kind(order)
            weight = _desk_weight(db, order)
            raw = order.mesghal17_raw_price_at_submit
            row = {
                "id": order.id,
                "side": order.side.value if hasattr(order.side, "value") else order.side,
                "kind": kind,
                "weight": weight,
                "price_status": "unknown" if raw is None else "ok",
                "quote": None if raw is None else round(float(raw)),
                "live_price": live,
                "submitted_price": raw,
            }
            rows.append(row)
            briefs[order.id] = _brief(order, row)

        spread = _desk_spread(db, gold)
        from app.services.expert_price_gap import get_gaps

        plan = plan_tick(rows, spread=spread, remains=_open_remains(db), gaps=get_gaps(db))
        accepted_briefs = []
        errors = []
        accepted_now: set = set()
        for row in plan["accept"]:
            current = by_id.get(row["id"])
            if current is None or not is_active_pending(current):
                continue
            if not _bot_may_accept(db, current):
                continue
            try:
                decide_order(db, row["id"], "accepted")
                accepted_briefs.append(briefs[row["id"]])
                accepted_now.add(row["id"])
                note_bot_accept(row["id"])
            except HTTPException as exc:
                errors.append(f"{row['id']}: {exc.detail}")
            except Exception as exc:
                db.rollback()
                logger.exception("[expert-bot] accept failed for %s", row["id"])
                errors.append(f"{row['id']}: {exc}")
    _apply_covers(db, plan.get("covers") or [], accepted_now)

    held_ids = {r["id"] for r in plan["held"]}
    buy_open, sell_open, buy_gross, sell_gross = _book_open(db)
    overlap_w, overlap_dir = net_overlap(buy_open, sell_open)
    matched = min(buy_gross, sell_gross)
    skipped = plan["skipped_reason"]
    if plan["accept"] and not accepted_briefs:
        skipped = "accept_failed"
    message = build_message(
        accepted=[
            {
                "side": b["side"],
                "weight": b["weight_gram18"],
                "kind": b.get("kind"),
            }
            for b in accepted_briefs
        ],
        held=plan["held"],
        skipped_reason=skipped,
        overlap_weight=overlap_w,
        overlap_direction=overlap_dir,
        matched=matched,
        from_tehran=bool(plan.get("from_tehran")) and bool(accepted_briefs),
        waiting=plan.get("waiting") or [],
    )
    if coins:
        message += f" {_fa_int(len(coins))} سفارش سکه را ربات دست نمی‌زند."
    if errors:
        message += " خطا در تایید: " + "؛ ".join(errors)

    prev = _read_state(db)
    fingerprint = {
        "accept": sorted(b["id"] for b in accepted_briefs),
        "held": sorted(held_ids),
        "skipped": skipped,
        "overlap": round(overlap_w, 3),
        "direction": overlap_dir,
        "errors": errors,
    }
    state = {
        "enabled": True,
        "ran_at": datetime.utcnow().isoformat(),
        "skipped_reason": skipped,
        "message": message,
        "matched_weight": matched,
        "overlap": {
            "weight_gram18": overlap_w,
            "direction": overlap_dir,
        },
        "accepted": accepted_briefs or prev.get("accepted") or [],
        "held_price": [briefs[r["id"]] for r in plan["held"] if r["id"] in briefs],
        "history": list(prev.get("history") or []),
        "fingerprint": fingerprint,
    }
    if fingerprint != prev.get("fingerprint"):
        _push_history(state, message)
    _write_state(db, state)
    return public_state(db)


def _bot_may_accept(db: Session, order: Order) -> bool:
    """The bot leaves an order that has no positive money and no positive gold.

    A human can still accept it. One side above zero is enough.
    """
    user_id = getattr(order, "user_id", None)
    if not user_id:
        return False
    balance = get_user_balance(db, user_id)
    return not lacks_shop_balance(balance.get("gold_balance"), balance.get("cash_balance"))


def _order_kind(order: Order) -> str:
    return expert_desk.order_book(order)


def _desk_weight(db: Session, order: Order) -> float:
    """Grams the desk nets. متفرقه is converted to عیار 750."""
    physical = float(weight_equivalent(order))
    if _order_kind(order) != "motaferaghe":
        return physical
    from app.services.motaferaghe_ayar import get_ayar, to_desk_weight

    return to_desk_weight(physical, get_ayar(db))


def _desk_spread(db: Session, gold: list[Order]) -> int:
    """Board gap from an آبشده card. متفرقه and کارتخوان are priced off the buy."""
    for order in gold:
        if _order_kind(order) == "abshode":
            return _board_spread(db, order)
    return 0


def card_surplus(rows: list[dict], free: dict | None = None) -> list[dict]:
    """The weight each card still shows, sitting on the newest orders.

    A Tehran hedge with no order is removed from the oldest grams. What is
    left of buys and sells then nets, and only the surplus side is offered,
    taken from the newest orders. An old sell the card has already netted
    is not a remain a new buy can use.
    """
    free = free or {}
    grouped: dict[tuple, list] = {}
    for row in rows:
        weight = float(row.get("weight") or 0)
        if weight <= 1e-9 or row.get("quote") is None:
            continue
        side = row.get("side")
        if side not in ("buy", "sell"):
            continue
        kind = row.get("kind") or "abshode"
        grouped.setdefault((kind, side), []).append(
            {
                "id": row.get("id"),
                "side": side,
                "kind": kind,
                "weight": weight,
                "quote": row.get("quote"),
                "created_at": row.get("created_at") or "",
            }
        )
    for key, group in grouped.items():
        group.sort(key=lambda item: item["created_at"])
        hedge = float(free.get(key) or 0)
        for item in group:
            take = min(hedge, item["weight"])
            item["weight"] -= take
            hedge -= take
    remains = []
    kinds = {key[0] for key in grouped}
    for kind in kinds:
        buys = [item for item in grouped.get((kind, "buy"), []) if item["weight"] > 1e-9]
        sells = [item for item in grouped.get((kind, "sell"), []) if item["weight"] > 1e-9]
        sell_weight = sum(item["weight"] for item in sells)
        buy_weight = sum(item["weight"] for item in buys)
        if sell_weight > buy_weight + 0.001:
            pool = sells
            left = sell_weight - buy_weight
        elif buy_weight > sell_weight + 0.001:
            pool = buys
            left = buy_weight - sell_weight
        else:
            continue
        for item in sorted(pool, key=lambda row: row["created_at"], reverse=True):
            take = min(left, item["weight"])
            if take <= 0.001:
                continue
            remains.append(
                {
                    "id": item["id"],
                    "side": item["side"],
                    "kind": item["kind"],
                    "weight": take,
                    "quote": item["quote"],
                }
            )
            left -= take
            if left <= 1e-9:
                break
    return remains


def _open_remains(db: Session) -> list[dict]:
    """Card surplus only, on the newest orders, at the locked raw مظنه."""
    accepted = [o for o in expert_desk._accepted_today_orders(db) if _is_gold(o)]
    cache: dict[str, float] = {}
    expert_desk._prime_hedge_cache(db, [order.id for order in accepted], cache)
    rows = []
    for order in accepted:
        hedged = expert_desk._order_hedged_weight(db, order.id, cache)
        covered = float(getattr(order, "bot_covered_weight", 0) or 0)
        weight = max(0.0, _desk_weight(db, order) - hedged - covered)
        raw = order.mesghal17_raw_price_at_submit
        if weight <= 1e-6 or raw is None:
            continue
        side = order.side.value if hasattr(order.side, "value") else order.side
        created = order.created_at.isoformat() if order.created_at else ""
        rows.append(
            {
                "id": order.id,
                "side": side,
                "kind": _order_kind(order),
                "weight": weight,
                "quote": round(float(raw)),
                "created_at": created,
            }
        )
    for lot in expert_desk.shop_intakes_today(db):
        left = max(0.0, float(lot.weight_gram18 or 0) - float(lot.consumed_weight or 0))
        if left <= 1e-6:
            continue
        quote = lot.quote if lot.quote is not None else expert_desk.live_intake_quote(db, lot.book)
        created = lot.created_at.isoformat() if lot.created_at else ""
        rows.append(
            {
                "id": lot.id,
                "side": "sell",
                "kind": lot.book,
                "weight": left,
                "quote": None if quote is None else round(float(quote)),
                "created_at": created,
            }
        )
    hedges = expert_desk._visible_hedges(expert_desk._hedges_today(db))
    free: dict[tuple, float] = {}
    for hedge in hedges:
        if hedge.related_order_id:
            continue
        book = expert_desk.hedge_book(hedge)
        hedge_side = hedge.side.value if hasattr(hedge.side, "value") else hedge.side
        if hedge_side == ExpertHedgeSideEnum.buy_from_dealer.value:
            order_side = "buy"
        elif hedge_side == ExpertHedgeSideEnum.sell_to_dealer.value:
            order_side = "sell"
        else:
            continue
        key = (book, order_side)
        free[key] = free.get(key, 0.0) + float(hedge.weight_gram18)
    return card_surplus(rows, free)


def _book_open(db: Session) -> tuple[float, float, float, float]:
    """Overlap uses accepted آبشده only. The other two books have their own مانده."""
    accepted = [
        o
        for o in expert_desk._accepted_today_orders(db)
        if _is_gold(o) and _order_kind(o) == "abshode"
    ]
    hedges = expert_desk._hedges_today(db)
    cache: dict[str, float] = {}
    expert_desk._prime_hedge_cache(db, [order.id for order in accepted], cache)

    def open_weight(order: Order) -> float:
        hedged = expert_desk._order_hedged_weight(db, order.id, cache)
        covered = float(getattr(order, "bot_covered_weight", 0) or 0)
        return max(0.0, _desk_weight(db, order) - hedged - covered)

    def side_of(order: Order) -> str:
        return order.side.value if hasattr(order.side, "value") else order.side

    buy_open = sum(open_weight(o) for o in accepted if side_of(o) == "buy")
    sell_open = sum(open_weight(o) for o in accepted if side_of(o) == "sell")
    buy_gross = sum(_desk_weight(db, o) for o in accepted if side_of(o) == "buy")
    sell_gross = sum(_desk_weight(db, o) for o in accepted if side_of(o) == "sell")
    free_buy = sum(
        float(h.weight_gram18)
        for h in hedges
        if h.side == ExpertHedgeSideEnum.buy_from_dealer
        and not h.related_order_id
        and expert_desk.hedge_book(h) == "abshode"
    )
    free_sell = sum(
        float(h.weight_gram18)
        for h in hedges
        if h.side == ExpertHedgeSideEnum.sell_to_dealer
        and not h.related_order_id
        and expert_desk.hedge_book(h) == "abshode"
    )
    manual_sell = expert_desk.shop_intake_open_weight(
        expert_desk.shop_intakes_today(db), "abshode"
    )
    open_buy, open_sell = expert_desk.apply_shop_intake(
        buy_open, sell_open, free_buy, free_sell, manual_sell
    )
    return (
        open_buy,
        open_sell,
        buy_gross,
        sell_gross,
    )


def allow_order_for_bot(db: Session, order_id: str) -> Order:
    """Kept for older clients. A moved quote is no longer pulled into the net."""
    from fastapi import HTTPException

    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
    status = order.status.value if hasattr(order.status, "value") else order.status
    if status != "pending":
        raise HTTPException(status_code=400, detail="فقط سفارش در انتظار را می‌توان به ربات داد")
    order.bot_include = True
    # Fresh window so the click itself cannot eat the last seconds.
    from app.services.order_limits import get_pending_seconds

    order.pending_deadline_at = datetime.utcnow() + timedelta(seconds=get_pending_seconds(db))
    order.updated_at = datetime.utcnow()
    db.add(order)
    db.commit()
    db.refresh(order)
    try:
        run_once(db)
    except Exception:
        logger.exception("[expert-bot] immediate pass after تایید برای بات failed")
    db.refresh(order)
    return order


def _commission_allowance(order: Order) -> float:
    """Toman the shop added or subtracted for this customer. That gap is the known spread."""
    raw = getattr(order, "mesghal17_raw_price_at_submit", None)
    final = getattr(order, "mesghal17_price_at_submit", None)
    if raw is None or final is None:
        return 0.0
    return abs(float(final) - float(raw))


def _price_status(db: Session, order: Order) -> tuple[str, float | None]:
    submitted = getattr(order, "mesghal17_raw_price_at_submit", None)
    live = _live_raw_price(db, order)
    if submitted is None or live is None:
        return "unknown", live
    gap = abs(round(float(live)) - round(float(submitted)))
    # Buy 111,040,000 and sell 110,870,000 are the same market: the
    # difference is this customer's commission, not تغییر مظنه.
    # A move larger than that fee stays for a person.
    if gap <= _commission_allowance(order) + 1e-6:
        return "ok", live
    return "changed", live


def _effective_item(db: Session, item_id: int) -> dict | None:
    try:
        card = price_cards.get_card_state(db, int(item_id))
        raw = price_cards.get_raw_item(int(item_id))
        source_id = getattr(card, "price_source_item_id", None) if card else None
        src_card = price_cards.get_card_state(db, int(source_id)) if source_id else None
        return price_cards.resolve_effective_item(card, raw, db, source_card=src_card)
    except Exception:
        logger.exception("[expert-bot] live price failed for item %s", item_id)
        return None


def _board_spread(db: Session, order: Order) -> int:
    """Raw buy minus raw sell on this order's card. Commission is not in these quotes."""
    item_id = getattr(order, "goldbridge_item_id", None)
    if not item_id:
        return 0
    effective = _effective_item(db, int(item_id))
    if not effective:
        return 0
    buy = effective.get("buy")
    sell = effective.get("sell")
    if buy is None or sell is None:
        return 0
    return int(round(float(buy)) - round(float(sell)))


def _live_raw_price(db: Session, order: Order) -> float | None:
    item_id = order.goldbridge_item_id
    if not item_id:
        return None
    effective = _effective_item(db, int(item_id))
    if not effective:
        return None
    if price_cards.is_motaferaghe_card(int(item_id)) or price_cards.is_naghd_kartkhan_card(int(item_id)):
        val = effective.get("buy")
    else:
        side = order.side.value if hasattr(order.side, "value") else order.side
        val = effective.get("buy") if side == "buy" else effective.get("sell")
    if val is None:
        return None
    return float(val)


def _is_gold(order: Order) -> bool:
    kind = order.amount_type.value if hasattr(order.amount_type, "value") else order.amount_type
    return kind != "count"


def _brief(order: Order, row: dict) -> dict:
    cust = {"customer_name": None, "customer_code": None}
    user = getattr(order, "user", None)
    if user is not None:
        cust = {
            "customer_name": user.full_name,
            "customer_code": user.user_code,
        }
    reason = None
    if row.get("price_status") == "changed":
        reason = "price_change"
    elif row.get("price_status") == "unknown":
        reason = "no_live_price"
    return {
        "id": order.id,
        "side": row["side"],
        "kind": row.get("kind") or "abshode",
        "weight_gram18": float(row["weight"]),
        "customer_name": cust.get("customer_name"),
        "customer_code": cust.get("customer_code"),
        "reason": reason,
        "submitted_price": order.mesghal17_raw_price_at_submit,
        "live_price": row.get("live_price"),
    }


def _overlap_sentence(weight: float, direction: str) -> str:
    if direction == "sell_to_tehran":
        return (
            f"همپوشانی تهران: {_fa_g(weight)} گرم فروش به آبشده تهران. "
            "این پوشش را دستی ثبت کنید."
        )
    if direction == "buy_from_tehran":
        return (
            f"همپوشانی تهران: {_fa_g(weight)} گرم خرید از آبشده تهران. "
            "این پوشش را دستی ثبت کنید."
        )
    return "همپوشانی تهران: صفر. پوشش تهران دستی است."


def _empty_state() -> dict:
    return {
        "enabled": False,
        "ran_at": None,
        "skipped_reason": None,
        "message": "ربات خاموش است.",
        "matched_weight": 0.0,
        "overlap": {"weight_gram18": 0.0, "direction": "balanced"},
        "accepted": [],
        "held_price": [],
        "history": [],
        "fingerprint": None,
    }


def _read_state(db: Session) -> dict:
    row = db.query(AppSetting).filter(AppSetting.key == STATE_KEY).first()
    base = _empty_state()
    if not row or not row.value:
        return base
    try:
        saved = json.loads(row.value)
    except json.JSONDecodeError:
        return base
    if isinstance(saved, dict):
        base.update(saved)
    return base


def _write_state(db: Session, state: dict) -> None:
    payload = json.dumps(state, ensure_ascii=False, default=str)
    now = datetime.utcnow()
    row = db.query(AppSetting).filter(AppSetting.key == STATE_KEY).first()
    if row:
        row.value = payload
        row.updated_at = now
    else:
        db.add(AppSetting(key=STATE_KEY, value=payload, updated_at=now))
    db.commit()


def _write_flag(db: Session, enabled: bool) -> None:
    now = datetime.utcnow()
    row = db.query(AppSetting).filter(AppSetting.key == ENABLED_KEY).first()
    value = "true" if enabled else "false"
    if row:
        row.value = value
        row.updated_at = now
    else:
        db.add(AppSetting(key=ENABLED_KEY, value=value, updated_at=now))
    db.commit()


def _push_history(state: dict, text: str) -> None:
    line = f"{_tehran_clock()} {text}"
    history = [line, *(state.get("history") or [])]
    state["history"] = history[:20]


def _tehran_clock() -> str:
    local = datetime.now(expert_desk.TEHRAN_TZ)
    return _fa_clock(local.hour, local.minute)


def _fa_clock(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}".translate(_FA_DIGITS)


def _fa_int(n: int) -> str:
    return str(int(n)).translate(_FA_DIGITS)


def _fa_g(n: float) -> str:
    text = f"{float(n):.3f}".rstrip("0").rstrip(".")
    if not text:
        text = "0"
    return text.translate(_FA_DIGITS)
