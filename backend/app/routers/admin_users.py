from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from datetime import datetime, time
import asyncio
import json
import logging
import time as time_mod
import uuid

from app.db import get_db
from app.admin_auth import require_permission
from app.models_db import Order, BalanceTransaction, User
from app.schemas.admin import (
    UserSummaryOut, UserDetailOut, TransactionOut, BalanceAdjustIn, BlockUserIn,
    TradingBanUserIn, AdminCreateUserIn, AdminCreateUserOut, UserExpiryIn, UserExpiryOut,
    AdminProvisionTahesabIn, AdminProvisionTahesabOut,
    AdminTahesabLookupIn, AdminTahesabLookupOut,
    TermsAcceptanceSummaryOut, TermsAcceptancesReportOut, BalanceTransactionUpdateIn,
)
from app.services.registration import create_user_with_key, credit_days_left, delete_user, set_user_credit
from app.services import tahesab
from app.services.devices import list_user_devices, revoke_user_device, count_user_devices
from app.services.terms import (
    list_user_terms_acceptances,
    acceptance_to_dict,
    count_user_terms_acceptances,
)
from app.services.orders import (
    get_user_balance,
    get_user_or_404,
    list_users_with_balance,
    adjust_balance as adjust_balance_db,
    update_admin_adjustment as update_admin_adjustment_db,
    delete_admin_adjustment as delete_admin_adjustment_db,
    set_user_blocked,
    set_user_trading_banned,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/users", tags=["admin-users"])


def _user_summary(db: Session, user: User) -> UserSummaryOut:
    balance = get_user_balance(db, user.id)
    reg_key = user.registration_key
    return UserSummaryOut(
        id=user.id,
        user_code=user.user_code,
        phone_number=user.phone_number,
        full_name=user.full_name,
        is_blocked=user.is_blocked,
        is_trading_banned=user.is_trading_banned,
        created_at=user.created_at,
        gold_balance=balance["gold_balance"],
        cash_balance=balance["cash_balance"],
        role=user.role,
        is_online=user.is_online,
        registration_status=reg_key.status.value if reg_key else None,
        referrer=user.referrer,
        max_devices=user.max_devices or 1,
        device_count=count_user_devices(db, user),
    )


def _opening_sides(gold_side: str, cash_side: str) -> tuple[str, str]:
    gold_side = (gold_side or "creditor").strip().lower()
    cash_side = (cash_side or "creditor").strip().lower()
    if gold_side not in ("debtor", "creditor") or cash_side not in ("debtor", "creditor"):
        raise HTTPException(status_code=400, detail="سمت مانده باید بدهکار یا بستانکار باشد")
    return gold_side, cash_side


def _signed_amount(amount: float, side: str) -> float:
    value = abs(float(amount or 0))
    if value == 0:
        return 0.0
    return -value if side == "debtor" else value


def _parse_tahesab_code(raw) -> int:
    try:
        code = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="کد مشتری ته‌حساب الزامی است")
    if code <= 0:
        raise HTTPException(status_code=400, detail="کد مشتری ته‌حساب باید بزرگ‌تر از صفر باشد")
    return code


async def _wait_outbox(db: Session, oid: str, timeout: float):
    from app.models_db import TahesabOutbox

    deadline = time_mod.monotonic() + timeout
    while time_mod.monotonic() < deadline:
        await asyncio.sleep(0.45)
        db.expire_all()
        job = db.query(TahesabOutbox).filter(TahesabOutbox.id == oid).first()
        if job is None:
            return None
        if job.status in ("done", "error"):
            return job
    return None


def _job_payload(job) -> dict | None:
    if job is None or job.status != "done":
        return None
    try:
        data = json.loads(job.result_json or "null")
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def _lookup_mande(db: Session, code: int) -> dict | None:
    """Current مانده for one code. None when Tahesab does not answer in time."""
    if not tahesab.is_bridge_mode():
        data = tahesab.call_method_direct(tahesab.MANDE_METHOD, [str(int(code))])
        rows = tahesab.parse_mande_rows(data)
        return next((row for row in rows if int(row["code"]) == int(code)), None)

    oid = tahesab.enqueue_method(
        db,
        tahesab.MANDE_METHOD,
        [str(int(code))],
        ref_type=tahesab.MANDE_LOOKUP_REF,
        ref_id=f"{code}-{uuid.uuid4().hex[:10]}",
    )
    if not oid:
        return None
    db.commit()
    job = await _wait_outbox(db, oid, 12)
    rows = tahesab.parse_mande_rows(_job_payload(job))
    return next((row for row in rows if int(row["code"]) == int(code)), None)


async def _lookup_tahesab_customer(db: Session, code: int) -> dict | None:
    """The Tahesab card for this code, or None when that code is free.

    Raises 503 when the bridge does not answer. A returned card includes
    the name and group (آبشده فروشان or any other kind).
    """
    if not tahesab.is_configured():
        raise HTTPException(
            status_code=503,
            detail="اتصال ته‌حساب فعال نیست. تا وقتی مشتری در ته‌حساب نباشد، کاربر اپ ساخته نمی‌شود.",
        )
    if not tahesab.is_bridge_mode():
        data = tahesab.call_method_direct("DoListMoshtari", tahesab.moshtari_by_code_params(code))
        return tahesab.moshtari_identity(data, code)

    oid = tahesab.enqueue_method(
        db,
        "DoListMoshtari",
        tahesab.moshtari_by_code_params(code),
        ref_type=tahesab.MOSHTARI_LOOKUP_REF,
        ref_id=f"{code}-{uuid.uuid4().hex[:10]}",
    )
    if not oid:
        raise HTTPException(status_code=503, detail="صف بررسی کد ته‌حساب ساخته نشد")
    db.commit()
    job = await _wait_outbox(db, oid, 22)
    if job is None:
        raise HTTPException(
            status_code=503,
            detail="پل ته‌حساب در این مدت جواب نداد. پنجره مشکی CMD را باز نگه دارید و دوباره ثبت کنید.",
        )
    if job.status == "error":
        if tahesab.moshtari_empty_error(job.last_error):
            return None
        raise HTTPException(
            status_code=503,
            detail="ته‌حساب به جستجوی این کد جواب نداد. پنجره پل باید باز باشد.",
        )
    return tahesab.moshtari_identity(_job_payload(job), code)


def _app_user_holding_code(db: Session, code: int):
    from sqlalchemy import or_

    return (
        db.query(User)
        .filter(or_(User.tahesab_moshtari_id == int(code), User.user_code == str(code)))
        .first()
    )


@router.post("/tahesab/lookup", response_model=AdminTahesabLookupOut)
async def lookup_tahesab_customer(
    payload: AdminTahesabLookupIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("add-user")),
):
    """Read one Tahesab customer into the new-user form. Does not create an app user."""
    code = _parse_tahesab_code(payload.tahesab_code)
    holder = _app_user_holding_code(db, code)
    if holder:
        raise HTTPException(
            status_code=409,
            detail=(
                f"کد {code} روی کاربر «{holder.full_name or holder.user_code}» است. "
                "دو نفر نمی‌توانند یک کد داشته باشند."
            ),
        )
    identity = await _lookup_tahesab_customer(db, code)
    if not identity:
        raise HTTPException(
            status_code=404,
            detail="این کد در ته‌حساب پیدا نشد. اول مشتری را در ته‌حساب بسازید، بعد جستجو کنید.",
        )
    role = tahesab._role_for_tahesab_group(db, identity.get("group_name") or "")
    mande = await _lookup_mande(db, code)
    gold = cash = 0.0
    gold_side = cash_side = "creditor"
    has_balance = False
    if mande:
        has_balance = True
        gold, gold_side = tahesab.signed_balance_parts(float(mande.get("vazni") or 0))
        cash, cash_side = tahesab.signed_balance_parts(
            tahesab._unscale_amount(float(mande.get("mali") or 0))
        )
    return AdminTahesabLookupOut(
        tahesab_code=code,
        full_name=(identity.get("name") or "").strip(),
        phone_number=identity.get("tel") or "",
        national_id=identity.get("national_id") or "",
        referrer=identity.get("referrer") or "",
        group_name=(identity.get("group_name") or "").strip(),
        role_id=getattr(role, "id", None),
        gold_grams=gold,
        gold_side=gold_side,
        cash_toman=cash,
        cash_side=cash_side,
        has_balance=has_balance,
    )


@router.post("/tahesab", response_model=AdminProvisionTahesabOut)
async def provision_tahesab_customer(
    payload: AdminProvisionTahesabIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("add-user")),
):
    """Queue the Tahesab customer and مانده از قبل. Does not create an app user."""
    code = _parse_tahesab_code(payload.tahesab_code)
    name = (payload.full_name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="نام مشتری برای ساخت در ته‌حساب لازم است")
    if not tahesab.is_configured():
        raise HTTPException(status_code=503, detail="اتصال ته‌حساب فعال نیست")
    gold_side, cash_side = _opening_sides(payload.opening_gold_side, payload.opening_cash_side)
    gold = _signed_amount(payload.opening_gold_grams, gold_side)
    cash = _signed_amount(payload.opening_cash_toman, cash_side)
    holder = _app_user_holding_code(db, code)
    if holder:
        raise HTTPException(
            status_code=409,
            detail=(
                f"کد {code} روی کاربر «{holder.full_name or holder.user_code}» است. "
                "دو نفر نمی‌توانند یک کد داشته باشند."
            ),
        )
    existing = await _lookup_tahesab_customer(db, code)
    if existing:
        raise HTTPException(status_code=409, detail=tahesab.code_taken_message(existing))
    try:
        queued = tahesab.create_moshtari(
            name=name,
            tel=payload.phone_number or "",
            code_meli=payload.national_id or "",
            moaref=payload.referrer or "",
            moshtari_code=code,
            db=db,
            ref_id=None,
        )
        if gold != 0 or cash != 0:
            tahesab.queue_opening_balance(
                db,
                code,
                gold_grams=gold,
                cash_toman=cash,
                ref_id=None,
            )
        db.commit()
    except Exception:
        logger.exception("[tahesab] provision customer %s failed", code)
        db.rollback()
        raise HTTPException(status_code=500, detail="ثبت در صف ته‌حساب ناموفق بود")
    if queued is None:
        raise HTTPException(status_code=503, detail="صف ته‌حساب این مشتری را نگرفت")
    return AdminProvisionTahesabOut(
        tahesab_code=code,
        queued=True,
        message="مشتری در صف ته‌حساب قرار گرفت. وقتی در ته‌حساب ساخته شد، کاربر اپ را با همین کد ثبت کنید.",
    )


@router.post("", response_model=AdminCreateUserOut)
async def create_user(
    payload: AdminCreateUserIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("add-user")),
):
    tahesab_code = _parse_tahesab_code(payload.tahesab_code)
    if payload.create_in_tahesab:
        raise HTTPException(
            status_code=400,
            detail="ساخت مشتری در ته‌حساب جدا از ثبت اپ است. اول همان کد را در ته‌حساب بسازید.",
        )
    identity = await _lookup_tahesab_customer(db, tahesab_code)
    if not identity:
        raise HTTPException(
            status_code=400,
            detail="این کد در ته‌حساب پیدا نشد. اول مشتری را در ته‌حساب بسازید، بعد کاربر اپ را ثبت کنید.",
        )
    conflict = tahesab.other_person_on_code(payload.full_name, identity)
    if conflict:
        raise HTTPException(status_code=409, detail=conflict)

    user, reg_key = create_user_with_key(
        db,
        phone_number=payload.phone_number,
        full_name=payload.full_name,
        role_id=payload.role_id,
        national_id=payload.national_id,
        notes=payload.notes,
        referrer=payload.referrer,
        key_ttl_days=payload.key_ttl_days,
        max_devices=payload.max_devices,
        user_code=str(tahesab_code),
        tahesab_moshtari_id=tahesab_code,
    )
    tahesab.assign_user_tahesab_group(db, user, identity.get("group_name"))
    return AdminCreateUserOut(
        user_id=user.id,
        user_code=user.user_code,
        phone_number=user.phone_number,
        registration_key=reg_key.key,
        expires_at=reg_key.expires_at,
        max_devices=user.max_devices or 1,
        tahesab_code=tahesab_code,
    )


@router.get("", response_model=list[UserSummaryOut])
async def list_users(search: str | None = None, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    return list_users_with_balance(db, search)


@router.get("/{user_id}", response_model=UserDetailOut)
async def get_user_detail(user_id: str, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    user = get_user_or_404(db, user_id)
    balance = get_user_balance(db, user_id)

    orders = (
        db.query(Order)
        .filter(Order.user_id == user_id)
        .order_by(Order.created_at.desc())
        .all()
    )
    transactions = (
        db.query(BalanceTransaction)
        .filter(BalanceTransaction.user_id == user_id)
        .order_by(BalanceTransaction.created_at.desc())
        .all()
    )

    return UserDetailOut(
        id=user.id,
        user_code=user.user_code,
        phone_number=user.phone_number,
        full_name=user.full_name,
        national_id=user.national_id,
        notes=user.notes,
        is_blocked=user.is_blocked,
        is_trading_banned=user.is_trading_banned,
        referrer=user.referrer,
        created_at=user.created_at,
        gold_balance=balance["gold_balance"],
        cash_balance=balance["cash_balance"],
        role=user.role,
        is_online=user.is_online,
        device_info=user.device_info,
        max_devices=user.max_devices or 1,
        devices=list_user_devices(db, user),
        registration_key=user.registration_key,
        terms_acceptance_count=count_user_terms_acceptances(db, user_id),
        orders=orders,
        transactions=transactions,
    )


@router.get("/{user_id}/terms-acceptances", response_model=TermsAcceptancesReportOut)
async def get_user_terms_acceptances(
    user_id: str,
    date_from: str | None = Query(None, description="YYYY-MM-DD"),
    date_to: str | None = Query(None, description="YYYY-MM-DD"),
    sort: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(500, ge=1, le=2000),
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("users")),
):
    user = get_user_or_404(db, user_id)

    from_dt = None
    to_dt = None
    if date_from:
        from_dt = datetime.strptime(date_from, "%Y-%m-%d")
    if date_to:
        to_dt = datetime.combine(datetime.strptime(date_to, "%Y-%m-%d").date(), time(23, 59, 59))

    rows = list_user_terms_acceptances(
        db,
        user_id,
        limit=limit,
        date_from=from_dt,
        date_to=to_dt,
        sort=sort,
    )
    items = [TermsAcceptanceSummaryOut(**acceptance_to_dict(row)) for row in rows]
    return TermsAcceptancesReportOut(
        user_id=user.id,
        user_code=user.user_code,
        phone_number=user.phone_number,
        full_name=user.full_name,
        total=len(items),
        sort=sort,
        date_from=date_from,
        date_to=date_to,
        items=items,
    )


@router.post("/{user_id}/adjust-balance", response_model=TransactionOut)
async def adjust_user_balance(user_id: str, payload: BalanceAdjustIn, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    txn = adjust_balance_db(db, user_id, payload.gold_change,
                            payload.cash_change, payload.note)
    return txn


@router.patch("/{user_id}/transactions/{txn_id}", response_model=TransactionOut)
async def update_user_transaction(
    user_id: str,
    txn_id: str,
    payload: BalanceTransactionUpdateIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("users")),
):
    return update_admin_adjustment_db(
        db, user_id, txn_id, payload.gold_change, payload.cash_change, payload.note,
    )


@router.delete("/{user_id}/transactions/{txn_id}")
async def delete_user_transaction(
    user_id: str,
    txn_id: str,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("users")),
):
    delete_admin_adjustment_db(db, user_id, txn_id)
    return {"ok": True}


@router.post("/{user_id}/block", response_model=UserSummaryOut)
async def block_user(user_id: str, payload: BlockUserIn, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    user = set_user_blocked(db, user_id, payload.is_blocked)
    return _user_summary(db, user)


@router.post("/{user_id}/trading-ban", response_model=UserSummaryOut)
async def ban_user_trading(user_id: str, payload: TradingBanUserIn, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    user = set_user_trading_banned(db, user_id, payload.is_trading_banned)
    return _user_summary(db, user)


@router.patch("/{user_id}/expiry", response_model=UserExpiryOut)
async def edit_user_expiry(
    user_id: str,
    payload: UserExpiryIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("users")),
):
    """The app may change the registration credit (days) and the device cap."""
    user = get_user_or_404(db, user_id)
    key = set_user_credit(db, user, payload.credit_days, payload.max_devices)
    expires_at = key.expires_at if key is not None else None
    return UserExpiryOut(
        expires_at=expires_at,
        max_devices=user.max_devices or 1,
        credit_days=credit_days_left(expires_at),
    )


@router.patch("/{user_id}")
async def edit_user(user_id: str, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    raise HTTPException(
        status_code=400,
        detail="فقط اعتبار کد ثبت‌نام و تعداد دستگاه از اپ قابل تغییر است.",
    )


@router.delete("/{user_id}")
async def remove_user(user_id: str, db: Session = Depends(get_db), _admin=Depends(require_permission("users"))):
    delete_user(db, user_id)
    return {"ok": True}


@router.delete("/{user_id}/devices/{device_row_id}")
async def remove_user_device(
    user_id: str,
    device_row_id: str,
    db: Session = Depends(get_db),
    _admin=Depends(require_permission("users")),
):
    user = get_user_or_404(db, user_id)
    revoke_user_device(db, user, device_row_id)
    return {"ok": True, "devices": list_user_devices(db, user)}
