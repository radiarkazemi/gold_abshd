"""
Registration keys: issued by the admin when creating a new user,
required (along with the user's phone number) for that user's first
login. Once a key is used to activate an account on a device, it's
bound to that device_id and can't be used to activate anywhere else.

Key format: XXXX-XXXX-XXXX (uppercase letters + digits, no ambiguous
characters like 0/O or 1/I) - easy to read aloud or write down when
handing it to someone in person.
"""
import random
import string
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models_db import RegistrationKey, RegistrationKeyStatusEnum, User, Role

SAFE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
KEY_DEFAULT_TTL_DAYS = 14


def _generate_key() -> str:
    def chunk():
        return "".join(random.choices(SAFE_ALPHABET, k=4))
    return f"{chunk()}-{chunk()}-{chunk()}"


def issue_registration_key(db: Session, user: User, ttl_days: int = KEY_DEFAULT_TTL_DAYS) -> RegistrationKey:
    reg_key = RegistrationKey(
        key=_generate_key(),
        user_id=user.id,
        expires_at=datetime.utcnow() + timedelta(days=ttl_days),
    )
    db.add(reg_key)
    db.commit()
    db.refresh(reg_key)
    return reg_key


def validate_key_for_activation(db: Session, user: User, key_str: str) -> RegistrationKey:
    """
    Checks a registration key is valid for activating this specific user
    (but does NOT bind it to a device yet - that only happens after the
    OTP is actually verified, so a wrong/guessed key can't lock a device
    to someone else's account).
    """
    reg_key = (
        db.query(RegistrationKey)
        .filter(RegistrationKey.key == key_str.strip().upper(), RegistrationKey.user_id == user.id)
        .first()
    )
    if not reg_key:
        raise HTTPException(status_code=400, detail="کد ثبت‌نام نامعتبر است")
    if reg_key.status == RegistrationKeyStatusEnum.banned:
        raise HTTPException(status_code=403, detail="این کد مسدود شده است")
    if reg_key.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="کد ثبت‌نام منقضی شده است")
    if reg_key.status == RegistrationKeyStatusEnum.active:
        raise HTTPException(status_code=400, detail="این کد قبلا استفاده شده است")
    return reg_key


def activate_key(db: Session, reg_key: RegistrationKey, device_id: str, device_info: str = ""):
    """Mark the registration key as used. Device registration itself is
    handled by services.devices.register_or_touch_device."""
    reg_key.status = RegistrationKeyStatusEnum.active
    reg_key.activated_at = datetime.utcnow()
    reg_key.device_id = device_id

    user = reg_key.user
    user.device_id = device_id
    user.device_info = device_info or ""

    db.commit()


def expiry_end_of_tehran_day(day: date) -> datetime:
    """Last second of that Iran calendar day, stored as naive UTC."""
    end = datetime.combine(day, time(23, 59, 59), tzinfo=ZoneInfo("Asia/Tehran"))
    return end.astimezone(timezone.utc).replace(tzinfo=None)


def credit_days_left(expires_at: datetime | None, today: date | None = None) -> int:
    """Whole Tehran days from today until the expiry date. Past dates are 0."""
    if expires_at is None:
        return 0
    exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
    exp_day = exp.astimezone(ZoneInfo("Asia/Tehran")).date()
    if today is None:
        today = datetime.now(ZoneInfo("Asia/Tehran")).date()
    return max(0, (exp_day - today).days)


def set_user_credit(db: Session, user: User, credit_days: int | None, max_devices: int) -> RegistrationKey | None:
    """Set the device cap, and the registration credit as a number of days from today."""
    max_devices = int(max_devices)
    if max_devices < 1:
        raise HTTPException(status_code=400, detail="تعداد دستگاه باید حداقل ۱ باشد")
    if max_devices > 20:
        raise HTTPException(status_code=400, detail="تعداد دستگاه نمی‌تواند بیشتر از ۲۰ باشد")
    key = user.registration_key
    if credit_days is not None:
        credit_days = int(credit_days)
        if credit_days < 1:
            raise HTTPException(status_code=400, detail="اعتبار باید حداقل ۱ روز باشد")
        if credit_days > 3650:
            raise HTTPException(status_code=400, detail="اعتبار نمی‌تواند بیشتر از ۳۶۵۰ روز باشد")
        if key is None:
            raise HTTPException(status_code=400, detail="کد ثبت‌نامی برای این کاربر نیست")
        today = datetime.now(ZoneInfo("Asia/Tehran")).date()
        key.expires_at = expiry_end_of_tehran_day(today + timedelta(days=credit_days))
        db.add(key)
    user.max_devices = max_devices
    db.add(user)
    db.commit()
    if key is not None:
        db.refresh(key)
    db.refresh(user)
    return key


def ban_registration_key(db: Session, user: User):
    """Bans the user's key (if any) alongside blocking the user themself."""
    if user.registration_key:
        user.registration_key.status = RegistrationKeyStatusEnum.banned
    db.commit()


def _generate_user_code(db: Session) -> str:
    """
    Short, human-readable customer code (like "کد ۱۰۴۳" in the reference
    app) - sequential starting at 1000, so codes stay short even with
    many users. Loops past any (rare) collision from a deleted user.
    """
    count = db.query(User).count()
    candidate = 1000 + count + 1
    while db.query(User).filter(User.user_code == str(candidate)).first():
        candidate += 1
    return str(candidate)


def create_user_with_key(
    db: Session,
    phone_number: str,
    full_name: str,
    role_id: str,
    national_id: str | None = None,
    notes: str | None = None,
    referrer: str | None = None,
    key_ttl_days: int = KEY_DEFAULT_TTL_DAYS,
    max_devices: int = 1,
    user_code: str | None = None,
    tahesab_moshtari_id: int | None = None,
) -> tuple[User, RegistrationKey]:
    """
    Admin-only user provisioning: creates the account and issues its
    registration key in one step. The key is shown to the admin ONCE -
    it's their job to hand it to the actual person.
    """
    phone_number = phone_number.strip().replace(" ", "")

    if not national_id or not national_id.strip():
        raise HTTPException(status_code=400, detail="کد ملی الزامی است")

    max_devices = int(max_devices or 1)
    if max_devices < 1:
        raise HTTPException(status_code=400, detail="تعداد دستگاه باید حداقل ۱ باشد")
    if max_devices > 20:
        raise HTTPException(status_code=400, detail="تعداد دستگاه نمی‌تواند بیشتر از ۲۰ باشد")

    existing = db.query(User).filter(User.phone_number == phone_number).first()
    if existing:
        raise HTTPException(status_code=400, detail="کاربری با این شماره قبلا ثبت شده است")

    role = db.query(Role).filter(Role.id == role_id).first()
    if not role:
        raise HTTPException(status_code=400, detail="دسته‌بندی انتخاب‌شده پیدا نشد")

    chosen = (user_code or "").strip()
    if chosen:
        if not chosen.isdigit() or int(chosen) <= 0:
            raise HTTPException(status_code=400, detail="کد مشتری ته‌حساب باید عدد باشد")
        if db.query(User).filter(User.user_code == chosen).first():
            raise HTTPException(status_code=400, detail="این کد مشتری قبلاً در اپ ثبت شده است")
    else:
        chosen = _generate_user_code(db)

    if tahesab_moshtari_id is not None:
        taken = (
            db.query(User)
            .filter(User.tahesab_moshtari_id == int(tahesab_moshtari_id))
            .first()
        )
        if taken:
            raise HTTPException(status_code=400, detail="این کد ته‌حساب قبلاً به مشتری دیگری وصل شده است")

    user = User(
        user_code=chosen,
        phone_number=phone_number,
        full_name=full_name,
        role_id=role_id,
        national_id=national_id,
        notes=notes,
        referrer=referrer,
        max_devices=max_devices,
        tahesab_moshtari_id=int(tahesab_moshtari_id) if tahesab_moshtari_id is not None else None,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    reg_key = issue_registration_key(db, user, key_ttl_days)
    return user, reg_key


def delete_user(db: Session, user_id: str) -> None:
    """
    Hard-delete a customer and related rows/files. Prefer this only when
    the admin intentionally wants the phone number reusable.
    """
    import os
    from app.config import settings
    from app.models_db import (
        Order, BalanceTransaction, TransferRequest, RegistrationKey,
        UserDevice, OtpCode,
    )

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر پیدا نشد")

    def _unlink(path: str | None):
        if not path:
            return
        # Paths are stored relative to their upload dir or as relative paths
        candidates = [path]
        for base in (
            settings.UPLOAD_DIR,
            getattr(settings, "KYC_UPLOAD_DIR", "uploads/kyc"),
            getattr(settings, "TRANSFER_UPLOAD_DIR", "uploads/transfers"),
        ):
            candidates.append(os.path.join(base, path))
        for candidate in candidates:
            try:
                if os.path.isfile(candidate):
                    os.remove(candidate)
            except OSError:
                pass

    _unlink(user.kyc_document_path)
    _unlink(getattr(user, "kyc_id_front_path", None))
    _unlink(getattr(user, "kyc_id_back_path", None))
    _unlink(getattr(user, "kyc_birth_cert_path", None))

    orders = db.query(Order).filter(Order.user_id == user_id).all()
    for order in orders:
        _unlink(order.receipt_path)

    transfers = db.query(TransferRequest).filter(TransferRequest.user_id == user_id).all()
    for tr in transfers:
        _unlink(tr.receipt_path)

    # Transactions reference orders - remove first.
    db.query(BalanceTransaction).filter(BalanceTransaction.user_id == user_id).delete(synchronize_session=False)
    db.query(TransferRequest).filter(TransferRequest.user_id == user_id).delete(synchronize_session=False)
    db.query(Order).filter(Order.user_id == user_id).delete(synchronize_session=False)
    db.query(UserDevice).filter(UserDevice.user_id == user_id).delete(synchronize_session=False)
    db.query(RegistrationKey).filter(RegistrationKey.user_id == user_id).delete(synchronize_session=False)
    db.query(OtpCode).filter(OtpCode.phone_number == user.phone_number).delete(synchronize_session=False)
    db.delete(user)
    db.commit()
