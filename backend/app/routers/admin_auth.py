from fastapi import APIRouter, HTTPException, Request, Depends, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.rate_limit import limiter
from app.db import get_db
from app.schemas.admin import AdminLoginIn, AdminLoginOut, AdminVerifyIn
from app.admin_auth import (
    create_admin_token,
    get_current_admin,
    attach_admin_session,
    clear_admin_session,
)
from app.permissions import PERMISSION_SCOPES
from app.models_db import AdminUser
from app.services.admin_accounts import (
    verify_sub_admin_password,
    verify_login_otp,
    get_sub_admin,
    admin_user_permissions,
    log_activity,
    mark_login,
)
from app.services.admin_devices import register_or_touch_admin_device

router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])


def _issue_admin_session(db: Session, admin: AdminUser, device_id: str, device_info: str):
    """Password already matched. Issue the panel session."""
    register_or_touch_admin_device(db, admin, device_id, device_info or "")
    mark_login(db, admin)
    perms = list(PERMISSION_SCOPES.keys()) if admin.is_super else admin_user_permissions(admin)
    log_activity(db, admin.username, bool(admin.is_super), "login")
    token = create_admin_token(
        admin.username,
        is_super=bool(admin.is_super),
        admin_user_id=admin.id,
        permissions=None if admin.is_super else perms,
        device_id=device_id,
    )
    body = AdminLoginOut(
        token=token,
        requires_verification=False,
        is_super=bool(admin.is_super),
        display_name=admin.full_name or ("مدیر اصلی" if admin.is_super else admin.username),
        permissions=perms,
    )
    resp = JSONResponse(content=jsonable_encoder(body))
    attach_admin_session(resp, token, device_id)
    return resp


@router.post("/login", response_model=AdminLoginOut)
@limiter.limit("40/15minute")
async def admin_login(request: Request, payload: AdminLoginIn, db: Session = Depends(get_db)):
    # Single unified check now - the super-admin is just an AdminUser
    # row with is_super=True (auto-seeded once from .env on first
    # startup - see services.admin_accounts.ensure_super_admin_seeded).
    # .env is never read for login itself, only as that one-time seed.
    admin = verify_sub_admin_password(db, payload.username, payload.password)
    if not admin:
        raise HTTPException(status_code=401, detail="نام کاربری یا رمز عبور اشتباه است")

    # SMS is still a server-log placeholder, so a second admin could not
    # finish login. Activated accounts enter with the password. The
    # super-admin path is the same.
    if admin.is_super or admin.activated_at is not None:
        return _issue_admin_session(db, admin, payload.device_id, payload.device_info or "")

    # First activation still needs the registration key. SMS is not sent.
    return AdminLoginOut(
        token=None,
        requires_verification=True,
        admin_user_id=admin.id,
        is_first_activation=True,
        is_super=False,
        display_name=admin.full_name or admin.username,
        permissions=admin_user_permissions(admin),
        debug_code=None,
    )


@router.post("/verify", response_model=AdminLoginOut)
@limiter.limit("40/15minute")
async def admin_verify(request: Request, payload: AdminVerifyIn, db: Session = Depends(get_db)):
    """Step 2 for a sub-admin: SMS code (and, on first login, the
    registration key handed out at account creation)."""
    sub_admin = get_sub_admin(db, payload.admin_user_id)
    if not sub_admin or not sub_admin.is_active:
        raise HTTPException(status_code=404, detail="حساب پیدا نشد")

    try:
        sub_admin = verify_login_otp(
            db,
            sub_admin,
            payload.code,
            payload.registration_key,
            require_otp=False,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    register_or_touch_admin_device(
        db, sub_admin, payload.device_id, payload.device_info or ""
    )
    mark_login(db, sub_admin)
    perms = admin_user_permissions(sub_admin)
    log_activity(db, sub_admin.username, False, "login")

    token = create_admin_token(
        sub_admin.username,
        is_super=False,
        admin_user_id=sub_admin.id,
        permissions=perms,
        device_id=payload.device_id,
    )
    body = AdminLoginOut(
        token=token,
        requires_verification=False,
        is_super=False,
        display_name=sub_admin.full_name or sub_admin.username,
        permissions=perms,
    )
    resp = JSONResponse(content=jsonable_encoder(body))
    attach_admin_session(resp, token, payload.device_id)
    return resp


@router.get("/me", response_model=AdminLoginOut)
async def admin_me(
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_admin),
    x_admin_device_id: str | None = Header(default=None, alias="X-Admin-Device-Id"),
):
    """Refresh identity + JWT from the live DB row.

    Newly promoted main admins (or newly granted scopes) pick up access
    on the next soft page load without clearing browser data.
    """
    device_id = (x_admin_device_id or admin.get("device_id") or "").strip()
    admin_user_id = admin.get("admin_user_id")
    row = get_sub_admin(db, admin_user_id) if admin_user_id else None
    if not row:
        row = (
            db.query(AdminUser)
            .filter(AdminUser.username == admin.get("username"), AdminUser.is_active == True)  # noqa: E712
            .first()
        )
    if not row or not row.is_active:
        raise HTTPException(status_code=401, detail="نشست ادمین نامعتبر است")

    if row.is_super:
        perms = list(PERMISSION_SCOPES.keys())
        token = create_admin_token(
            row.username,
            is_super=True,
            admin_user_id=row.id,
            permissions=perms,
            device_id=device_id,
        )
        body = AdminLoginOut(
            token=token,
            requires_verification=False,
            is_super=True,
            display_name=row.full_name or "مدیر اصلی",
            permissions=perms,
        )
    else:
        perms = admin_user_permissions(row)
        token = create_admin_token(
            row.username,
            is_super=False,
            admin_user_id=row.id,
            permissions=perms,
            device_id=device_id,
        )
        body = AdminLoginOut(
            token=token,
            requires_verification=False,
            is_super=False,
            display_name=row.full_name or row.username,
            permissions=perms,
        )
    resp = JSONResponse(content=jsonable_encoder(body))
    attach_admin_session(resp, token, device_id)
    return resp


@router.post("/logout")
async def admin_logout(response: Response):
    clear_admin_session(response)
    return {"ok": True}
