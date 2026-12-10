from pydantic import BaseModel
from datetime import datetime
from typing import Optional

from app.schemas.order import OrderOut


class RoleOut(BaseModel):
    id: str
    name: str
    commission_type: str
    commission_value: float
    min_weight: Optional[float] = None
    max_weight: Optional[float] = None
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    price_label_mode: str = "mesghal_and_gram18"  # "mesghal_and_gram18" | "gram18_only"
    created_at: datetime

    class Config:
        from_attributes = True


class RoleCreateIn(BaseModel):
    name: str
    # Fees are managed per-card on قیمت‌ها; role commission kept as unused fallback (default 0).
    commission_type: str = "fixed"  # "fixed" | "percentage"
    commission_value: float = 0
    min_weight: Optional[float] = None
    max_weight: Optional[float] = None
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    price_label_mode: str = "mesghal_and_gram18"


class RoleUpdateIn(BaseModel):
    # Optional so category edits can update limits/price_label without touching fees.
    commission_type: Optional[str] = None
    commission_value: Optional[float] = None
    min_weight: Optional[float] = None
    max_weight: Optional[float] = None
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    price_label_mode: Optional[str] = None  # None = leave unchanged - see services/roles.py


class RegistrationKeyOut(BaseModel):
    key: str
    status: str
    expires_at: datetime
    activated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AdminCreateUserIn(BaseModel):
    phone_number: str
    full_name: str
    role_id: str
    national_id: str
    notes: Optional[str] = None
    referrer: Optional[str] = None
    key_ttl_days: int = 14
    max_devices: int = 1
    # Existing Tahesab account code. Becomes the app customer code too.
    tahesab_code: int
    # Queue DoNewMoshtari with this code. Off when the account already exists.
    create_in_tahesab: bool = False
    # مانده از قبل. Positive amounts; side says بدهکار or بستانکار.
    opening_gold_grams: float = 0
    opening_gold_side: str = "creditor"  # debtor | creditor
    opening_cash_toman: float = 0
    opening_cash_side: str = "creditor"


class AdminCreateUserOut(BaseModel):
    user_id: str
    user_code: str
    phone_number: str
    registration_key: str  # shown ONCE at creation time - hand this to the user
    expires_at: datetime
    max_devices: int = 1
    tahesab_code: int | None = None


class AdminProvisionTahesabIn(BaseModel):
    """Create the Tahesab customer only. Does not create an app user."""

    tahesab_code: int
    full_name: str
    phone_number: str = ""
    national_id: str = ""
    referrer: str = ""
    opening_gold_grams: float = 0
    opening_gold_side: str = "creditor"
    opening_cash_toman: float = 0
    opening_cash_side: str = "creditor"


class AdminProvisionTahesabOut(BaseModel):
    tahesab_code: int
    queued: bool
    message: str


class AdminTahesabLookupIn(BaseModel):
    tahesab_code: int


class AdminTahesabLookupOut(BaseModel):
    tahesab_code: int
    full_name: str
    phone_number: str = ""
    national_id: str = ""
    referrer: str = ""
    group_name: str = ""
    role_id: str | None = None
    gold_grams: float = 0
    gold_side: str = "creditor"
    cash_toman: float = 0
    cash_side: str = "creditor"
    has_balance: bool = False


class AdminUpdateUserIn(BaseModel):
    full_name: Optional[str] = None
    role_id: Optional[str] = None
    national_id: Optional[str] = None
    notes: Optional[str] = None
    referrer: Optional[str] = None
    max_devices: Optional[int] = None


class PhoneOrderCreateIn(BaseModel):
    user_id: str
    side: str                  # "buy" | "sell"
    amount_type: str           # "weight" | "amount"
    value: float
    mesghal17_price: float     # admin-entered, already-negotiated price
    description: Optional[str] = ""


class UserSummaryOut(BaseModel):
    id: str
    user_code: str
    phone_number: str
    full_name: Optional[str] = None
    is_blocked: bool
    is_trading_banned: bool = False
    created_at: datetime
    gold_balance: float
    cash_balance: float
    role: Optional[RoleOut] = None
    is_online: bool = False
    registration_status: Optional[str] = None  # pending | active | banned | None (no key issued)
    referrer: Optional[str] = None
    max_devices: int = 1
    device_count: int = 0


class TransactionOut(BaseModel):
    id: str
    gold_change: float
    cash_change: float
    reason: str
    note: str
    related_order_id: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class UserDeviceOut(BaseModel):
    id: str
    device_id: str
    device_info: Optional[str] = None
    created_at: datetime
    last_seen_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class TermsAcceptanceSummaryOut(BaseModel):
    id: str
    terms_version: str
    terms_content_hash: str
    device_id: str
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    fingerprint: dict = {}
    signature_hash: str
    accepted_at: datetime
    accepted_at_client: Optional[datetime] = None


class TermsAcceptancesReportOut(BaseModel):
    user_id: str
    user_code: str
    phone_number: str
    full_name: Optional[str] = None
    total: int
    sort: str = "desc"
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    items: list[TermsAcceptanceSummaryOut] = []


class UserDetailOut(BaseModel):
    id: str
    user_code: str
    phone_number: str
    full_name: Optional[str] = None
    national_id: Optional[str] = None
    notes: Optional[str] = None
    is_blocked: bool
    is_trading_banned: bool = False
    referrer: Optional[str] = None
    created_at: datetime
    gold_balance: float
    cash_balance: float
    role: Optional[RoleOut] = None
    is_online: bool = False
    device_info: Optional[str] = None
    max_devices: int = 1
    devices: list[UserDeviceOut] = []
    registration_key: Optional[RegistrationKeyOut] = None
    terms_acceptance_count: int = 0
    orders: list[OrderOut]
    transactions: list[TransactionOut]


class BalanceAdjustIn(BaseModel):
    gold_change: float = 0
    cash_change: float = 0
    note: str = ""


class BalanceTransactionUpdateIn(BaseModel):
    gold_change: float = 0
    cash_change: float = 0
    note: str = ""


class BlockUserIn(BaseModel):
    is_blocked: bool


class TradingBanUserIn(BaseModel):
    is_trading_banned: bool


class AdminLoginIn(BaseModel):
    username: str
    password: str
    device_id: str = ""
    device_info: str = ""


class AdminLoginOut(BaseModel):
    """
    For the super-admin, or a sub-admin whose OTP step just succeeded:
    token is set, requires_verification is False.

    For a sub-admin right after a correct password (before OTP): token
    is None, requires_verification is True, admin_user_id identifies
    which account to complete verification for at
    POST /api/admin/auth/verify, and is_first_activation tells the
    frontend whether to also ask for the registration key.
    """
    token: str | None = None
    requires_verification: bool = False
    admin_user_id: str | None = None
    is_first_activation: bool = False
    is_super: bool = True
    display_name: str = ""
    permissions: list[str] = []
    debug_code: str | None = None  # only set when GOLDAPP_DEBUG_OTP=true (dev/no real SMS provider)


class AdminVerifyIn(BaseModel):
    admin_user_id: str
    code: str
    registration_key: str | None = None
    device_id: str = ""
    device_info: str = ""