from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, WebSocket, WebSocketDisconnect, Query, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload
import logging

from app.db import get_db
from app.ws_manager import manager
from app.admin_auth import verify_admin_ws_token, require_permission
from app.models_db import Order, OrderStatusEnum
from app.schemas.order import OrderOut, OrderDecisionIn
from app.schemas.admin import PhoneOrderCreateIn
from app.services.orders import (
    cached_user_balances,
    decide_order as decide_order_db,
    create_phone_order as create_phone_order_db,
    order_to_dict,
    order_to_admin_out,
)
from app.services.expert_bot import allow_order_for_bot, is_enabled as expert_bot_enabled
from app.services import tahesab

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/orders", tags=["admin-orders"])


@router.get("", response_model=list[OrderOut])
async def list_orders(status: str | None = None, db: Session = Depends(get_db), _admin=Depends(require_permission("orders"))):
    """
    Pending queue is urgency-sorted: soonest-expiring countdown first,
    and orders whose visibility window has already ended are hidden
    until the customer retries. Other status filters keep newest-first
    chronological order.
    """
    query = db.query(Order).options(joinedload(Order.user))
    if status:
        query = query.filter(Order.status == OrderStatusEnum(status))
        if status == "pending":
            now = datetime.utcnow()
            query = query.filter(
                Order.pending_deadline_at.isnot(None),
                Order.pending_deadline_at > now,
            )
            orders = query.order_by(Order.pending_deadline_at.asc()).all()
            with cached_user_balances():
                return [order_to_admin_out(db, o) for o in orders]

    orders = query.order_by(Order.created_at.desc()).all()
    with cached_user_balances():
        return [order_to_admin_out(db, o) for o in orders]


@router.get("/count")
async def order_count(
    status: str | None = None,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("orders")),
):
    """How many orders, without building each row. The desk stat uses this."""
    query = db.query(func.count(Order.id))
    if status:
        query = query.filter(Order.status == OrderStatusEnum(status))
        if status == "pending":
            now = datetime.utcnow()
            query = query.filter(
                Order.pending_deadline_at.isnot(None),
                Order.pending_deadline_at > now,
            )
    return {"count": int(query.scalar() or 0)}


@router.get("/bot-status")
async def expert_bot_status(
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("orders")),
):
    return {"enabled": expert_bot_enabled(db)}


@router.post("/{order_id}/bot-include", response_model=OrderOut)
async def include_order_in_bot(
    order_id: str,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("orders")),
):
    order = allow_order_for_bot(db, order_id)
    await manager.broadcast_to_admins({"type": "order_updated", "order": order_to_dict(db, order)})
    return order_to_admin_out(db, order)


@router.post("/{order_id}/decide", response_model=OrderOut)
async def decide_order(
    order_id: str,
    decision: OrderDecisionIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("orders")),
):
    order = decide_order_db(db, order_id, decision.status)
    if decision.status == "accepted" and tahesab.is_configured():
        logger.info("[tahesab] accept order=%s — queue moshtari/sanad now", order.id)
        try:
            tahesab.sync_accepted_order_to_tahesab(db, order)
        except Exception:
            logger.exception("[tahesab] inline accept sync failed for %s", order.id)
        background_tasks.add_task(tahesab.sync_accepted_order_isolated, order.id)
    await manager.broadcast_to_admins({"type": "order_updated", "order": order_to_dict(db, order)})
    return order_to_admin_out(db, order)


@router.post("/phone", response_model=OrderOut)
async def create_phone_order_endpoint(
    payload: PhoneOrderCreateIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("phone-order")),
):
    order = create_phone_order_db(
        db,
        user_id=payload.user_id,
        side=payload.side,
        amount_type=payload.amount_type,
        value=payload.value,
        mesghal17_price=payload.mesghal17_price,
        description=payload.description,
    )
    # Phone orders are created already-accepted; sync sanad the same way.
    if order.status.value == "accepted" and tahesab.is_configured():
        logger.info("[tahesab] phone order=%s — queue moshtari/sanad now", order.id)
        try:
            tahesab.sync_accepted_order_to_tahesab(db, order)
        except Exception:
            logger.exception("[tahesab] inline phone-order sync failed for %s", order.id)
        background_tasks.add_task(tahesab.sync_accepted_order_isolated, order.id)
    await manager.broadcast_to_admins({"type": "order_updated", "order": order_to_dict(db, order)})
    return order_to_admin_out(db, order)


# The admin WebSocket lives here too since it's tightly coupled to order
# notifications (new_order / order_updated events), even though the URL
# itself is /ws/admin, not under /api/admin/orders.
ws_router = APIRouter(tags=["admin-orders"])


@ws_router.websocket("/ws/admin")
async def ws_admin(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
):
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        try:
            verify_admin_ws_token(token, device_id, db)
        except HTTPException:
            await websocket.close(code=4401)
            return
    finally:
        db.close()

    await manager.connect_admin(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect_admin(websocket)
