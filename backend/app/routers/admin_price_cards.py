from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
import logging

from app.db import get_db
from app.admin_auth import require_permission
from app.schemas.price_cards import (
    AdminPriceCardOut,
    SetCardEnabledIn,
    SetCardOrderableIn,
    SetCardOverrideIn,
    SetCardManualPriceIn,
    SetCardRoleCommissionIn,
    MainDayPriceIn,
    MainDayPriceOut,
)
from app.services import price_cards
from app.ws_manager import manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/price-cards", tags=["admin-price-cards"])


@router.get("/main-day-price", response_model=MainDayPriceOut)
async def get_main_day_price(_admin=Depends(require_permission("prices"))):
    return price_cards.main_day_price_state()


@router.put("/main-day-price", response_model=MainDayPriceOut)
async def put_main_day_price(
    payload: MainDayPriceIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("prices")),
):
    try:
        state = price_cards.set_main_day_price(db, payload.enabled, payload.buy, payload.sell)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        await manager.broadcast_price(price_cards.build_broadcast_payload())
    except Exception:
        logger.warning("immediate price broadcast after day-price save failed", exc_info=True)
    return state


@router.get("", response_model=list[AdminPriceCardOut])
async def list_cards(db: Session = Depends(get_db), _admin=Depends(require_permission("prices"))):
    return price_cards.list_admin_cards(db)


@router.put("/{goldbridge_item_id}/enabled", response_model=list[AdminPriceCardOut])
async def set_enabled(
    goldbridge_item_id: int,
    payload: SetCardEnabledIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("prices")),
):
    price_cards.set_card_enabled(
        db, goldbridge_item_id, payload.is_enabled, payload.display_name, payload.sort_order
    )
    return price_cards.list_admin_cards(db)


@router.put("/{goldbridge_item_id}/orderable", response_model=list[AdminPriceCardOut])
async def set_orderable(
    goldbridge_item_id: int,
    payload: SetCardOrderableIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("prices")),
):
    try:
        price_cards.set_card_orderable_sides(db, goldbridge_item_id, payload.orderable_buy, payload.orderable_sell)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return price_cards.list_admin_cards(db)


@router.put("/{goldbridge_item_id}/override", response_model=list[AdminPriceCardOut])
async def set_override(
    goldbridge_item_id: int,
    payload: SetCardOverrideIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("prices")),
):
    try:
        price_cards.set_card_override(db, goldbridge_item_id, payload.override_source_restriction)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return price_cards.list_admin_cards(db)


@router.put("/{goldbridge_item_id}/manual-price", response_model=list[AdminPriceCardOut])
async def set_manual_price(
    goldbridge_item_id: int,
    payload: SetCardManualPriceIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("prices")),
):
    try:
        price_cards.set_card_manual_price(
            db,
            goldbridge_item_id,
            payload.use_manual_price,
            payload.manual_buy,
            payload.manual_sell,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    cards = price_cards.list_admin_cards(db)
    try:
        await manager.broadcast_price(price_cards.build_broadcast_payload())
    except Exception:
        logger.warning("immediate price broadcast after manual save failed", exc_info=True)
    return cards


@router.put("/{goldbridge_item_id}/role-commission", response_model=list[AdminPriceCardOut])
async def set_role_commission(
    goldbridge_item_id: int,
    payload: SetCardRoleCommissionIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("prices")),
):
    try:
        price_cards.set_card_role_commission(
            db,
            goldbridge_item_id,
            payload.role_id,
            payload.commission_type,
            payload.commission_value,
            payload.can_order,
            commission_buy_value=payload.commission_buy_value,
            commission_sell_value=payload.commission_sell_value,
            is_visible=payload.is_visible,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return price_cards.list_admin_cards(db)
