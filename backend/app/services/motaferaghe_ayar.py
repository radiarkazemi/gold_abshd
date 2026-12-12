"""عیار used when the expert desk turns متفرقه grams into عیار 750.

Tahesab خرید متفرقه stays on عیار 740 with the physical weight. Tahesab
does its own 740 → 750 conversion. This setting is only for the desk
and the bot, because the shop sometimes buys the scrap at 740 and
sometimes at 745.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.gold_conversion import ABSHODE_AYAR, weight_at_ayar_to_750
from app.models_db import AppSetting

AYAR_KEY = "expert_motaferaghe_ayar"
DEFAULT_AYAR = 745.0
MIN_AYAR = 700.0
MAX_AYAR = 750.0
# Always what DoNewSanadBuySaleGOLD sends for خرید متفرقه.
TAHESAB_AYAR = 740.0


def get_ayar(db: Session) -> float:
    row = db.query(AppSetting).filter(AppSetting.key == AYAR_KEY).first()
    raw = getattr(row, "value", None) if row is not None else None
    if raw is None or not str(raw).strip():
        return DEFAULT_AYAR
    try:
        ayar = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_AYAR
    if ayar < MIN_AYAR or ayar > MAX_AYAR:
        return DEFAULT_AYAR
    return ayar


def set_ayar(db: Session, ayar: float) -> float:
    value = float(ayar)
    if value < MIN_AYAR or value > MAX_AYAR:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=400,
            detail=f"عیار متفرقه باید بین {int(MIN_AYAR)} و {int(MAX_AYAR)} باشد",
        )
    now = datetime.utcnow()
    row = db.query(AppSetting).filter(AppSetting.key == AYAR_KEY).first()
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    if row:
        row.value = text
        row.updated_at = now
    else:
        db.add(AppSetting(key=AYAR_KEY, value=text, updated_at=now))
    db.commit()
    return get_ayar(db)


def to_desk_weight(physical_weight: float, ayar: float) -> float:
    return weight_at_ayar_to_750(physical_weight, ayar)


def abshode_ayar() -> float:
    return ABSHODE_AYAR
