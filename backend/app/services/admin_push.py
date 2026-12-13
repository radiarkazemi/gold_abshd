"""
Web Push for admin devices (mobile PWA + desktop Action Center).

When an admin installs the PWA / grants notification permission, the
browser stores a push subscription. On new_order / new_kyc we fan out
a push so the phone can show a banner + play the OS notification sound
even if the admin tab is backgrounded or the screen is locked.

VAPID keys are auto-generated once and persisted in app_settings
(override via GOLDAPP_VAPID_* env vars when desired).
"""
from __future__ import annotations

import base64
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from types import SimpleNamespace

# Hung FCM/web-push must not stall the customer's order POST.
WEBPUSH_TIMEOUT_SECONDS = 8
# A phone that has not opened the panel in this long no longer has a live
# subscription. Sending to those first is why the current phone waited ~20s.
PUSH_FRESH_DAYS = 3
# Enough for the phones and desktops in use today, started together.
PUSH_PER_ADMIN = 8

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

VAPID_PRIVATE_KEY_SETTING = "vapid_private_key"
VAPID_PUBLIC_KEY_SETTING = "vapid_public_key"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _setting_get(db: Session, key: str) -> str | None:
    from app.models_db import AppSetting

    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row and row.value else None


def _setting_set(db: Session, key: str, value: str) -> None:
    from app.models_db import AppSetting

    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if not row:
        row = AppSetting(key=key, value=value)
        db.add(row)
    else:
        row.value = value
        row.updated_at = datetime.utcnow()
    db.commit()


def _generate_vapid_keypair() -> tuple[str, str]:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization

    private_key = ec.generate_private_key(ec.SECP256R1())
    priv_bytes = private_key.private_numbers().private_value.to_bytes(32, "big")
    pub_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(priv_bytes), _b64url(pub_bytes)


def get_vapid_keys(db: Session) -> tuple[str, str]:
    """Return (private_key, public_key) as URL-safe base64 strings."""
    priv = os.getenv("GOLDAPP_VAPID_PRIVATE_KEY") or _setting_get(db, VAPID_PRIVATE_KEY_SETTING)
    pub = os.getenv("GOLDAPP_VAPID_PUBLIC_KEY") or _setting_get(db, VAPID_PUBLIC_KEY_SETTING)
    if priv and pub:
        return priv, pub

    priv, pub = _generate_vapid_keypair()
    if not os.getenv("GOLDAPP_VAPID_PRIVATE_KEY"):
        _setting_set(db, VAPID_PRIVATE_KEY_SETTING, priv)
        _setting_set(db, VAPID_PUBLIC_KEY_SETTING, pub)
        logger.info("[push] generated and stored VAPID keypair in app_settings")
    return priv, pub


def get_vapid_public_key(db: Session) -> str:
    _, pub = get_vapid_keys(db)
    return pub


def _vapid_claims() -> dict:
    mailto = os.getenv("GOLDAPP_VAPID_MAILTO", "mailto:admin@ghasrtala.ir")
    if not mailto.startswith("mailto:"):
        mailto = f"mailto:{mailto}"
    return {"sub": mailto}


def upsert_subscription(
    db: Session,
    *,
    admin_username: str,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str | None = None,
) -> None:
    from app.models_db import AdminPushSubscription

    if not endpoint or not p256dh or not auth:
        raise ValueError("incomplete push subscription")

    row = db.query(AdminPushSubscription).filter(AdminPushSubscription.endpoint == endpoint).first()
    if not row:
        row = AdminPushSubscription(endpoint=endpoint)
        db.add(row)
    row.admin_username = admin_username
    row.p256dh = p256dh
    row.auth = auth
    row.user_agent = (user_agent or "")[:500] or None
    row.last_seen_at = datetime.utcnow()
    db.commit()


def remove_subscription(db: Session, *, endpoint: str, admin_username: str | None = None) -> None:
    from app.models_db import AdminPushSubscription

    q = db.query(AdminPushSubscription).filter(AdminPushSubscription.endpoint == endpoint)
    if admin_username:
        q = q.filter(AdminPushSubscription.admin_username == admin_username)
    q.delete(synchronize_session=False)
    db.commit()


def _push_headers() -> dict:
    # Urgency high asks FCM to wake the phone now.
    # Do not set Topic. FCM holds a topic message for about a minute so it
    # can replace it, which is why alerts were arriving late. Each alert
    # already has its own notification tag, so nothing needs collapsing.
    return {"Urgency": "high"}


def _send_one(row, payload: dict, vapid_private: str) -> tuple[bool, bool]:
    """POST one subscription. Returns (delivered, subscription_gone)."""
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        logger.warning("[push] pywebpush not installed — skipping")
        return False, False

    subscription_info = {
        "endpoint": row.endpoint,
        "keys": {"p256dh": row.p256dh, "auth": row.auth},
    }
    try:
        # TTL must be long enough for a phone that is briefly offline.
        # 120s caused drops when FCM could not wake the phone quickly;
        # 24h keeps the message queued until the device comes online.
        webpush(
            subscription_info=subscription_info,
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=vapid_private,
            vapid_claims=_vapid_claims(),
            ttl=86400,
            timeout=WEBPUSH_TIMEOUT_SECONDS,
            headers=_push_headers(),
        )
        return True, False
    except WebPushException as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status in (404, 410):
            logger.info("[push] dropping expired subscription for %s", row.admin_username)
            return False, True
        logger.warning("[push] send failed for %s: %s", row.admin_username, e)
        return False, False
    except Exception as e:
        logger.warning("[push] send failed for %s: %s", row.admin_username, e)
        return False, False


def _devices_to_notify(rows: list) -> tuple[list, list[str]]:
    """Newest subscriptions first. Old endpoints are returned so they can be dropped.

    iOS mints a new endpoint often and the old rows were never removed, so a
    push walked hundreds of dead phones before it reached the one in hand.
    """
    cutoff = datetime.utcnow() - timedelta(days=PUSH_FRESH_DAYS)
    fresh = []
    drop: list[str] = []
    for row in rows:
        seen = getattr(row, "last_seen_at", None)
        endpoint = getattr(row, "endpoint", None)
        if seen is None or seen < cutoff:
            if endpoint:
                drop.append(endpoint)
            continue
        fresh.append(row)
    fresh.sort(key=lambda row: row.last_seen_at, reverse=True)
    kept = []
    per_admin: dict[str, int] = {}
    for row in fresh:
        name = getattr(row, "admin_username", None) or ""
        per_admin[name] = per_admin.get(name, 0) + 1
        if per_admin[name] <= PUSH_PER_ADMIN:
            kept.append(row)
    return kept, drop


def broadcast_admin_push(db: Session, payload: dict) -> int:
    """Send a push payload to current admin devices. Returns send count.

    The phones that registered most recently are posted first, together.
    A slow or dead endpoint must not hold the next phone back.
    """
    from app.models_db import AdminPushSubscription

    rows = list(db.query(AdminPushSubscription).all())
    if not rows:
        return 0
    fresh, stale = _devices_to_notify(rows)
    if stale:
        try:
            (
                db.query(AdminPushSubscription)
                .filter(AdminPushSubscription.endpoint.in_(stale))
                .delete(synchronize_session=False)
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("[push] failed to drop stale subscriptions")
    if not fresh:
        return 0
    try:
        priv, _pub = get_vapid_keys(db)
    except Exception as e:
        logger.warning("[push] cannot load VAPID keys: %s", e)
        return 0

    # Plain copies so worker threads never touch the SQLAlchemy session.
    jobs = [
        SimpleNamespace(
            endpoint=row.endpoint,
            p256dh=row.p256dh,
            auth=row.auth,
            admin_username=row.admin_username,
        )
        for row in fresh
    ]

    def _run(job):
        ok, expired = _send_one(job, payload, priv)
        return job.endpoint, ok, expired

    sent = 0
    gone: list[str] = []
    workers = min(PUSH_PER_ADMIN, len(jobs))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run, job) for job in jobs]
        for fut in as_completed(futures):
            try:
                endpoint, ok, expired = fut.result()
            except Exception:
                logger.exception("[push] worker failed")
                continue
            if ok:
                sent += 1
            if expired:
                gone.append(endpoint)
    if gone:
        try:
            (
                db.query(AdminPushSubscription)
                .filter(AdminPushSubscription.endpoint.in_(gone))
                .delete(synchronize_session=False)
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("[push] failed to drop expired subscriptions")
    return sent


def _fmt_num(value) -> str:
    try:
        return f"{float(value):,.0f}"
    except Exception:
        return str(value)


def notify_new_order(db: Session, order: dict | None) -> int:
    order = order or {}
    side = "خرید" if order.get("side") == "buy" else "فروش" if order.get("side") == "sell" else "سفارش"
    name = order.get("customer_name") or "مشتری"
    code = order.get("customer_code")
    code_s = f" #{code}" if code is not None else ""
    unit = "گرم ۱۸" if order.get("amount_type") == "weight" else "تومان"
    value = order.get("value")
    value_s = f"\n{_fmt_num(value)} {unit}" if value is not None else ""
    body = f"{side} — {name}{code_s}{value_s}"
    return broadcast_admin_push(
        db,
        {
            "title": "سفارش جدید — آبشده قصر طلا",
            "body": body,
            "tag": f"order-{order.get('id')}" if order.get("id") else "new-order",
            "type": "new_order",
            "icon": "/gt-icon-192.png",
            "badge": "/gt-icon-192.png",
            "image": "/gt-icon-192.png",
            "vibrate": [280, 120, 180, 120, 280, 120, 400],
            "data": {"type": "new_order", "orderId": order.get("id"), "url": "/admin-hs-panel/"},
        },
    )


def notify_new_order_isolated(order: dict | None) -> int:
    """Own DB session so FastAPI can run this after the HTTP response."""
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        return notify_new_order(db, order)
    except Exception:
        logger.exception("[push] isolated new-order notify failed")
        return 0
    finally:
        db.close()


def notify_new_kyc_isolated(user: dict | None) -> int:
    """Own DB session so FastAPI can run this after the HTTP response."""
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        return notify_new_kyc(db, user)
    except Exception:
        logger.exception("[push] isolated new-kyc notify failed")
        return 0
    finally:
        db.close()


def notify_new_kyc(db: Session, user: dict | None) -> int:
    user = user or {}
    name = user.get("full_name") or "مشتری"
    code = user.get("user_code")
    code_s = f" #{code}" if code is not None else ""
    phone = user.get("phone_number")
    phone_s = f"\n{phone}" if phone else ""
    return broadcast_admin_push(
        db,
        {
            "title": "درخواست احراز هویت — آبشده قصر طلا",
            "body": f"{name}{code_s}{phone_s}",
            "tag": f"kyc-{user.get('user_id')}" if user.get("user_id") else "new-kyc",
            "type": "new_kyc",
            "icon": "/gt-icon-192.png",
            "badge": "/gt-icon-192.png",
            "image": "/gt-icon-192.png",
            "vibrate": [160, 80, 160, 80, 280],
            "data": {"type": "new_kyc", "userId": user.get("user_id"), "url": "/admin-hs-panel/"},
        },
    )
