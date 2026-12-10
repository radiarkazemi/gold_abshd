import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.admin_auth import get_current_admin, require_permission
from app.schemas.admin import RoleOut, RoleUpdateIn
from app.services import tahesab
from app.services.roles import list_roles, update_role_commission

router = APIRouter(prefix="/api/admin/roles", tags=["admin-roles"])


class RolesFromTahesabOut(BaseModel):
    created: list[str]
    existing: list[str]
    removed: list[str]
    groups: list[str]
    source: str
    roles: list[RoleOut]


def _can_refresh_groups(admin: dict = Depends(get_current_admin)) -> dict:
    if admin.get("is_super"):
        return admin
    perms = admin.get("permissions") or []
    if "prices" in perms or "roles" in perms:
        return admin
    raise HTTPException(status_code=403, detail="شما به این بخش دسترسی ندارید")


async def _wait_outbox(db: Session, oid: str, timeout: float):
    from app.models_db import TahesabOutbox

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(0.45)
        db.expire_all()
        job = db.query(TahesabOutbox).filter(TahesabOutbox.id == oid).first()
        if job is None:
            return None
        if job.status in ("done", "error"):
            return job
    return None


def _merge_group_names(*lists: list[str]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for group in lists:
        for name in group:
            key = tahesab._normalize_person_name(name)
            if not key or key in seen:
                continue
            seen.add(key)
            names.append(name)
    return names


@router.get("", response_model=list[RoleOut])
async def get_roles(db: Session = Depends(get_db), _admin=Depends(require_permission("roles"))):
    return list_roles(db)


@router.post("/from-tahesab", response_model=RolesFromTahesabOut)
async def refresh_roles_from_tahesab(
    db: Session = Depends(get_db),
    _admin=Depends(_can_refresh_groups),
):
    """Read Tahesab groups and create only the categories that are missing.

    Existing categories keep their commission and price display.
    """
    gorooh_names: list[str] = []
    if tahesab.is_configured() and not tahesab.is_bridge_mode():
        gorooh_names = [row["name"] for row in tahesab.list_gorooh_direct()]
    elif tahesab.is_bridge_mode():
        oid = tahesab.enqueue_method(
            db,
            "DoListGorooh",
            [],
            ref_type=tahesab.GOROOH_LIST_REF,
            ref_id="groups",
        )
        if oid:
            db.commit()
            job = await _wait_outbox(db, oid, 16)
            if job is not None and job.status == "done":
                try:
                    payload = json.loads(job.result_json or "null")
                except json.JSONDecodeError:
                    payload = None
                gorooh_names = tahesab.group_names_from_gorooh_payload(payload)

    customer_names = tahesab.group_names_from_recent_customers(db)
    names = _merge_group_names(gorooh_names, customer_names)
    if not names:
        raise HTTPException(
            status_code=503,
            detail="گروهی از ته‌حساب نرسید. پنجره پل را باز نگه دارید و دوباره بازخوانی کنید.",
        )
    stats = tahesab.ensure_roles_from_group_names(db, names)
    source = "gorooh" if gorooh_names else "customers"
    return RolesFromTahesabOut(
        created=stats["created"],
        existing=stats["existing"],
        removed=stats["removed"],
        groups=names,
        source=source,
        roles=list_roles(db),
    )


@router.post("", response_model=RoleOut)
async def add_role(_admin=Depends(require_permission("roles"))):
    raise HTTPException(
        status_code=400,
        detail="گروه فقط از گروه‌های ته‌حساب ساخته می‌شود. بازخوانی از ته‌حساب را بزنید.",
    )


@router.patch("/{role_id}", response_model=RoleOut)
async def edit_role_commission(role_id: str, payload: RoleUpdateIn, db: Session = Depends(get_db), _admin=Depends(require_permission("roles"))):
    return update_role_commission(
        db, role_id,
        commission_type=payload.commission_type,
        commission_value=payload.commission_value,
        min_weight=payload.min_weight, max_weight=payload.max_weight,
        min_amount=payload.min_amount, max_amount=payload.max_amount,
        price_label_mode=payload.price_label_mode,
    )