from pydantic import BaseModel
from datetime import datetime
from typing import Optional


class TehranDealerOut(BaseModel):
    id: str
    name: str
    phone: Optional[str] = None
    notes: Optional[str] = None
    is_active: bool = True
    sort_order: int = 0
    tahesab_moshtari_id: Optional[int] = None
    tahesab_synced_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        from_attributes = True


class TehranDealersSyncOut(BaseModel):
    ok: bool = False
    reason: Optional[str] = None
    created: int = 0
    updated: int = 0
    deactivated: int = 0
    total: Optional[int] = None
    group: Optional[str] = None
    gid: Optional[int] = None
    pending_refresh: bool = False
    outbox_id: Optional[str] = None
    dealers: list[TehranDealerOut] = []


class TehranDealerCreateIn(BaseModel):
    name: str
    phone: Optional[str] = None
    notes: Optional[str] = None
    sort_order: int = 0


class TehranDealerUpdateIn(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None


class ExpertHedgeRelatedOrder(BaseModel):
    id: str
    side: str
    status: str
    customer_name: Optional[str] = None
    customer_code: Optional[str] = None
    weight_gram18: float = 0.0
    physical_weight: Optional[float] = None
    goldbridge_item_id: Optional[int] = None
    motaferaghe_ayar: Optional[float] = None
    mesghal17_price_at_submit: Optional[float] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ExpertHedgeOut(BaseModel):
    id: str
    dealer_id: str
    dealer_name: str
    dealer_moshtari_id: Optional[int] = None
    side: str  # buy_from_dealer | sell_to_dealer
    weight_gram18: float
    price_mesghal17: Optional[float] = None  # فی معامله با تهران (مثقال ۱۷)
    related_order_id: Optional[str] = None
    related_order: Optional[ExpertHedgeRelatedOrder] = None
    note: Optional[str] = None
    created_by: Optional[str] = None
    created_at: datetime
    tahesab_factor_code: Optional[str] = None
    tahesab_sync_needed: bool = False
    book: Optional[str] = None


class ExpertHedgeCreateIn(BaseModel):
    dealer_id: str
    # Optional: if set, side is inferred from the order (sell→sell_to_dealer, buy→buy_from_dealer)
    related_order_id: Optional[str] = None
    # Required when related_order_id is null; ignored (overridden) when order is set unless provided as override
    side: Optional[str] = None  # buy_from_dealer | sell_to_dealer
    weight_gram18: Optional[float] = None  # defaults to full order weight when order-linked
    price_mesghal17: Optional[float] = None  # فی مثقال معامله با تهران
    book: Optional[str] = None  # abshode | kartkhan | motaferaghe
    note: Optional[str] = None


class ExpertSideTotals(BaseModel):
    count: int = 0
    weight: float = 0.0
    money: float = 0.0
    pending_count: int = 0
    accepted_count: int = 0


class ExpertSuggestedCover(BaseModel):
    side: str  # buy_from_dealer | sell_to_dealer
    weight_gram18: float
    net_direction: str  # sell_to_tehran | buy_from_tehran
    book: str = "abshode"


class ExpertBookTotals(BaseModel):
    key: str
    title: str
    net_weight: float = 0.0
    net_direction: str = "balanced"
    open_buy_weight: float = 0.0
    open_sell_weight: float = 0.0
    matched_weight: float = 0.0
    suggested_cover: Optional[ExpertSuggestedCover] = None
    # Grams typed onto this مانده today from the shop counter.
    shop_added_weight: float = 0.0


class ExpertUncoveredPending(BaseModel):
    buy_weight: float = 0.0
    sell_weight: float = 0.0
    buy_count: int = 0
    sell_count: int = 0


class ExpertDeskTotals(BaseModel):
    buy: ExpertSideTotals  # کارت خرید — فقط در انتظار
    sell: ExpertSideTotals  # کارت فروش — فقط در انتظار
    pending_count: int = 0
    accepted_count: int = 0  # accepted in session (used for Tehran net, not buy/sell cards)
    # مانده تهران: accepted today only, after hedges. Pending does not move it.
    # sell open - buy open. >0 → sell to Tehran; <0 → buy from Tehran.
    net_weight: float = 0.0
    net_direction: str = "balanced"  # balanced | sell_to_tehran | buy_from_tehran
    hedged_buy_weight: float = 0.0
    hedged_sell_weight: float = 0.0
    open_buy_weight: float = 0.0
    open_sell_weight: float = 0.0
    matched_weight: float = 0.0  # internal buy/sell offset in the session
    suggested_cover: Optional[ExpertSuggestedCover] = None
    books: list[ExpertBookTotals] = []
    uncovered_pending: ExpertUncoveredPending = ExpertUncoveredPending()


class ExpertBotOrderBrief(BaseModel):
    id: str
    side: str
    kind: Optional[str] = None
    weight_gram18: float = 0.0
    customer_name: Optional[str] = None
    customer_code: Optional[str] = None
    reason: Optional[str] = None
    submitted_price: Optional[float] = None
    live_price: Optional[float] = None


class ExpertBotOverlap(BaseModel):
    weight_gram18: float = 0.0
    direction: str = "balanced"  # balanced | sell_to_tehran | buy_from_tehran


class ExpertBotState(BaseModel):
    enabled: bool = False
    ran_at: Optional[datetime] = None
    skipped_reason: Optional[str] = None
    message: str = ""
    matched_weight: float = 0.0
    overlap: ExpertBotOverlap = ExpertBotOverlap()
    accepted: list[ExpertBotOrderBrief] = []
    held_price: list[ExpertBotOrderBrief] = []
    history: list[str] = []


class ExpertBotToggleIn(BaseModel):
    enabled: bool


class ExpertPriceGaps(BaseModel):
    abshode_abshode: int = 120_000
    abshode_motaferaghe: int = 120_000
    abshode_kartkhan: int = 120_000
    motaferaghe_kartkhan: int = 120_000


class ExpertPriceGapsIn(BaseModel):
    abshode_abshode: int
    abshode_motaferaghe: int
    abshode_kartkhan: int
    motaferaghe_kartkhan: int


class ShopIntakeOut(BaseModel):
    id: str
    book: str
    weight_gram18: float
    consumed_weight: float = 0.0
    open_weight: float = 0.0
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None


class ExpertDeskOut(BaseModel):
    buy_orders: list[dict]  # pending only — board left column
    sell_orders: list[dict]  # pending only — board right column
    accepted_buy_orders: list[dict] = []
    accepted_sell_orders: list[dict] = []
    totals: ExpertDeskTotals
    dealers: list[TehranDealerOut]
    hedges: list[ExpertHedgeOut]
    session_day: Optional[str] = None  # Tehran YYYY-MM-DD for مانده
    session_hours: Optional[int] = None  # legacy; desk is calendar-day based now
    dealers_sync: Optional[dict] = None
    abshode_sellers_group: Optional[str] = None
    bot: ExpertBotState = ExpertBotState()
    # عیار the desk uses to show متفرقه as عیار 750. Tahesab stays on 740.
    motaferaghe_ayar: float = 745.0
    price_gaps: ExpertPriceGaps = ExpertPriceGaps()
    shop_intakes: list[ShopIntakeOut] = []


class ExpertMotaferagheAyarIn(BaseModel):
    ayar: float


class ShopIntakeIn(BaseModel):
    book: str
    weight_gram18: float


class ExpertDayReportOut(BaseModel):
    date: str  # YYYY-MM-DD (Tehran calendar day, Gregorian key)
    hedges: list[ExpertHedgeOut] = []
    accepted_orders: list[dict] = []
    hedge_count: int = 0
    accepted_count: int = 0
