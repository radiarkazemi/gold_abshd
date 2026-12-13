from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query

from sqlalchemy.orm import Session

from app.db import get_db
from app.admin_auth import require_permission
from app.schemas.expert import (
    TehranDealerOut,
    TehranDealerCreateIn,
    TehranDealerUpdateIn,
    TehranDealersSyncOut,
    ExpertHedgeOut,
    ExpertHedgeCreateIn,
    ExpertDeskOut,
    ExpertDayReportOut,
    ExpertBotState,
    ExpertBotToggleIn,
    ExpertMotaferagheAyarIn,
    ExpertPriceGapsIn,
    ShopIntakeIn,
    ShopIntakeOut,
)
from app.services import expert_desk, expert_bot

router = APIRouter(prefix="/api/admin/expert", tags=["admin-expert"])


@router.get("/desk", response_model=ExpertDeskOut)
async def get_expert_desk(
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    return expert_desk.get_desk(db)


@router.post("/bot", response_model=ExpertBotState)
async def set_expert_bot(
    payload: ExpertBotToggleIn,
    db: Session = Depends(get_db),
    admin=Depends(require_permission("expert")),
):
    """Turn the desk bot on or off. On runs one pass immediately."""
    return expert_bot.set_enabled(db, payload.enabled, by=admin.get("username"))


@router.post("/motaferaghe-ayar")
async def set_motaferaghe_ayar(
    payload: ExpertMotaferagheAyarIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    """عیار متفرقه for the 750 conversion on this desk. Tahesab stays at 740."""
    from app.services.motaferaghe_ayar import set_ayar

    ayar = set_ayar(db, payload.ayar)
    return {"ayar": ayar}


@router.post("/price-gaps")
async def set_price_gaps(
    payload: ExpertPriceGapsIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    """اختلاف مجاز از مظنه جفت‌شده، for the bot's second price band."""
    from app.services.expert_price_gap import set_gaps

    return set_gaps(
        db,
        {
            "abshode_abshode": payload.abshode_abshode,
            "abshode_motaferaghe": payload.abshode_motaferaghe,
            "abshode_kartkhan": payload.abshode_kartkhan,
            "motaferaghe_kartkhan": payload.motaferaghe_kartkhan,
        },
    )


@router.get("/tehran-report", response_model=ExpertDayReportOut)
async def get_tehran_day_report(
    day: date = Query(..., description="Gregorian YYYY-MM-DD (Tehran calendar day)"),
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    if day > date.today() + timedelta(days=1):
        raise HTTPException(status_code=400, detail="تاریخ نامعتبر است")
    return expert_desk.get_day_report(db, day)


@router.get("/dealers", response_model=list[TehranDealerOut])
async def get_dealers(
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    return expert_desk.list_dealers(db)


@router.post("/dealers/sync-tahesab", response_model=TehranDealersSyncOut)
async def sync_dealers_from_tahesab(
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    """Force-pull آبشده فروشان group members from Tahesab into the desk list."""
    return expert_desk.sync_dealers_from_tahesab(db)


@router.post("/dealers", response_model=TehranDealerOut)
async def add_dealer(
    payload: TehranDealerCreateIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    return expert_desk.create_dealer(
        db, payload.name, payload.phone, payload.notes, payload.sort_order
    )


@router.patch("/dealers/{dealer_id}", response_model=TehranDealerOut)
async def edit_dealer(
    dealer_id: str,
    payload: TehranDealerUpdateIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    return expert_desk.update_dealer(
        db,
        dealer_id,
        name=payload.name,
        phone=payload.phone,
        notes=payload.notes,
        is_active=payload.is_active,
        sort_order=payload.sort_order,
    )


@router.post("/shop-intake")
async def add_shop_intake(
    payload: ShopIntakeIn,
    db: Session = Depends(get_db),
    admin=Depends(require_permission("expert")),
):
    """Add shop-counter gold (عیار ۷۵۰) onto today's آبشده or متفرقه مانده."""
    row = expert_desk.add_shop_intake(
        db,
        payload.book,
        payload.weight_gram18,
        created_by=admin.get("username"),
    )
    return expert_desk.shop_intake_out(row)


@router.patch("/shop-intake/{intake_id}", response_model=ShopIntakeOut)
async def edit_shop_intake(
    intake_id: str,
    payload: ShopIntakeIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    """Change the book or the grams on a shop weight added today."""
    row = expert_desk.update_shop_intake(db, intake_id, payload.book, payload.weight_gram18)
    return expert_desk.shop_intake_out(row)


@router.delete("/shop-intake/{intake_id}")
async def remove_shop_intake(
    intake_id: str,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    expert_desk.delete_shop_intake(db, intake_id)
    return {"ok": True}


@router.post("/hedges", response_model=ExpertHedgeOut)
async def add_hedge(
    payload: ExpertHedgeCreateIn,
    db: Session = Depends(get_db),
    admin=Depends(require_permission("expert")),
):
    return expert_desk.create_hedge(
        db,
        dealer_id=payload.dealer_id,
        related_order_id=payload.related_order_id,
        side=payload.side,
        weight_gram18=payload.weight_gram18,
        price_mesghal17=payload.price_mesghal17,
        note=payload.note,
        created_by=admin.get("username"),
        book=payload.book,
    )


@router.delete("/hedges/{hedge_id}")
async def remove_hedge(
    hedge_id: str,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("expert")),
):
    expert_desk.delete_hedge(db, hedge_id)
    return {"ok": True}
