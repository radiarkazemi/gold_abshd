"""How far a pair may sit from the aligned مظنه and still be accepted.

The number is تومان on the مثقال, and it limits only a move against
the shop. A later price in the shop's favor has no ceiling. آبشده به
آبشده is one number for both directions. آبشده به متفرقه is the
scrap-sell pair. کارتخوان به آبشده pairs a card sale with an آبشده
buy. کارتخوان به متفرقه pairs a card sale with a scrap buy.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.models_db import AppSetting

GAP_KEYS = {
    "abshode_abshode": "expert_gap_abshode_abshode",
    "abshode_motaferaghe": "expert_gap_abshode_motaferaghe",
    "abshode_kartkhan": "expert_gap_abshode_kartkhan",
    "motaferaghe_kartkhan": "expert_gap_motaferaghe_kartkhan",
}
DEFAULT_GAP = 120_000
MAX_GAP = 20_000_000


def _clean(raw) -> int:
    if raw is None or not str(raw).strip():
        return DEFAULT_GAP
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return DEFAULT_GAP
    if value < 0 or value > MAX_GAP:
        return DEFAULT_GAP
    return value


def get_gaps(db: Session) -> dict:
    out = {}
    for name, key in GAP_KEYS.items():
        row = db.query(AppSetting).filter(AppSetting.key == key).first()
        raw = getattr(row, "value", None) if row is not None else None
        out[name] = _clean(raw)
    return out


def set_gaps(db: Session, values: dict) -> dict:
    from fastapi import HTTPException

    cleaned = {}
    for name in GAP_KEYS:
        try:
            value = int(float(values.get(name)))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="اختلاف قیمت باید عدد باشد")
        if value < 0 or value > MAX_GAP:
            raise HTTPException(
                status_code=400,
                detail=f"اختلاف قیمت باید بین ۰ و {MAX_GAP:,} تومان باشد",
            )
        cleaned[name] = value
    now = datetime.utcnow()
    for name, key in GAP_KEYS.items():
        text = str(cleaned[name])
        row = db.query(AppSetting).filter(AppSetting.key == key).first()
        if row:
            row.value = text
            row.updated_at = now
        else:
            db.add(AppSetting(key=key, value=text, updated_at=now))
    db.commit()
    return get_gaps(db)
