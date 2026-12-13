"""Unit tests for Tahesab client (mocked httpx — no live Windows API)."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import tahesab


class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or ("" if payload is None else str(payload))

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def setup_function():
    tahesab.settings.TAHESAB_ENABLED = True
    tahesab.settings.TAHESAB_MODE = "direct"
    tahesab.settings.TAHESAB_BASE_URL = "https://203.0.113.10:8081"
    tahesab.settings.TAHESAB_TOKEN = "TESTTOKEN"
    tahesab.settings.TAHESAB_DBNAME = "DB"
    tahesab.settings.TAHESAB_VERIFY_SSL = False
    tahesab.settings.TAHESAB_AMOUNT_SCALE = 10
    tahesab.settings.TAHESAB_DEFAULT_GROUP = "اپلیکیشن"
    tahesab.settings.TAHESAB_ABSHODE_SELLERS_GROUP = "آبشده فروشان"
    tahesab.settings.TAHESAB_ABSHODE_SELLERS_STALE_SECONDS = 900
    tahesab.settings.TAHESAB_SABTE_KOL = 1
    tahesab.settings.TAHESAB_IS_ABSHODE = 1
    tahesab.settings.TAHESAB_TIMEOUT = 5
    tahesab._abshode_sellers_last_attempt = None


def test_is_configured_requires_enabled_and_token():
    tahesab.settings.TAHESAB_ENABLED = False
    assert tahesab.is_configured() is False
    tahesab.settings.TAHESAB_ENABLED = True
    tahesab.settings.TAHESAB_TOKEN = ""
    assert tahesab.is_configured() is False
    tahesab.settings.TAHESAB_TOKEN = "x"
    assert tahesab.is_configured() is True


def test_direct_target_rejects_loopback():
    tahesab.settings.TAHESAB_BASE_URL = "https://127.0.0.1:8081"
    assert tahesab.is_direct_target_ready() is False
    tahesab.settings.TAHESAB_BASE_URL = "https://203.0.113.10:8081"
    assert tahesab.is_direct_target_ready() is True


def test_agent_is_final_shop_and_waits_for_tahesab():
    from app.routers.tahesab_bridge import bridge_agent_bat, bridge_agent_script

    bat = bridge_agent_bat().body.decode("utf-8")
    assert "FINAL SHOP" in bat
    assert "TEST DB ONLY" not in bat
    assert "when Tahesab opens" in bat

    script = bridge_agent_script().body.decode("utf-8")
    assert "final shop books" in script
    assert "Test-TahesabReady" in script
    assert "Install-BridgeAutostart" in script
    assert "startup.ps1" in script
    assert "TEST books only" not in script
    assert '$TargetLabel -eq "TEST"' in script
    assert "Refusing duplicate customer code" in script
    assert "OK (no customer rows)" in script
    assert "rows = @($parsed)" in script


def test_startup_watcher_opens_the_bridge_when_the_tahesab_api_starts():
    from app.routers.tahesab_bridge import (
        bridge_install_autostart_bat,
        bridge_install_startup_bat,
        bridge_startup_script,
    )

    script = bridge_startup_script().body.decode("utf-8")
    assert "8081, 9550" in script
    assert "Tahesab-Sync-GhasrTala.bat" in script
    assert "WindowStyle Hidden" in script
    assert "param([switch]$Install)" in script
    assert "ONLOGON" in script

    installer = bridge_install_autostart_bat().body.decode("utf-8")
    assert "startup.ps1" in installer
    assert "-Install" in installer
    assert "API" in installer
    assert 'start "Tahesab Sync"' not in installer
    same = bridge_install_startup_bat().body
    assert same == bridge_install_autostart_bat().body


def test_db_guard_allows_test_blocks_main():
    tahesab.settings.TAHESAB_DBNAME = "DB"
    tahesab.settings.TAHESAB_ALLOWED_DBNAMES = "db"
    tahesab.settings.TAHESAB_BLOCKED_DBNAMES = "TahesabDB"
    ok, _ = tahesab.assert_target_db_allowed("db")
    assert ok is True
    ok, reason = tahesab.assert_target_db_allowed("TahesabDB")
    assert ok is False
    assert "blocked" in reason.lower() or "BLOCKED" in reason or "blocked" in reason
    ok, reason = tahesab.assert_target_db_allowed("OtherDB")
    assert ok is False


def test_lookup_card_keeps_phone_national_id_and_balance_side():
    rows = tahesab.parse_moshtari_detail_rows(
        {
            "DoListMoshtari": [
                {
                    "Code": 1032,
                    "Name": "پوشش از تهران",
                    "Tel": "9120001122",
                    "CodeMeli": "0012345678",
                    "Moaref": "احمد",
                    "GoroupName": "آبشده فروشان",
                }
            ]
        }
    )
    assert rows[0]["tel"] == "09120001122"
    assert rows[0]["national_id"] == "0012345678"
    assert rows[0]["referrer"] == "احمد"
    assert tahesab.signed_balance_parts(1.25) == (1.25, "creditor")
    assert tahesab.signed_balance_parts(-3) == (3, "debtor")


def test_customer_code_search_is_a_range_not_a_phone():
    assert tahesab.moshtari_by_code_params(1032) == [1032, 1032]
    assert tahesab.moshtari_empty_error("هیچ رکوردی یافت نشد")
    assert not tahesab.moshtari_empty_error("کد مشتری تکراری")


def test_payload_has_moshtari_code():
    assert tahesab.payload_has_moshtari_code(
        {"DoListMoshtari": [{"Code": 1500, "Name": "ali"}]},
        1500,
    )
    assert not tahesab.payload_has_moshtari_code({"ERROR": "هیچ رکوردی یافت نشد"}, 1500)
    assert not tahesab.payload_has_moshtari_code([{"Code": 12}], 1500)


def test_opening_balance_splits_opposite_signs():
    same = tahesab.opening_balance_legs(1.5, 1000)
    assert same == [{"is_bedehi_or_talab": 0, "vazn": 1.5, "toman": 1000.0}]
    split = tahesab.opening_balance_legs(-2.25, 500)
    assert split[0]["is_bedehi_or_talab"] == 0
    assert split[0]["toman"] == 500
    assert split[0]["vazn"] == 0
    assert split[1]["is_bedehi_or_talab"] == 1
    assert split[1]["vazn"] == 2.25
    assert tahesab.opening_balance_legs(0, 0) == []


@patch("app.services.tahesab.enqueue_method", return_value="job")
def test_queue_opening_balance_uses_talab_bedehi(mock_enqueue):
    db = MagicMock()
    n = tahesab.queue_opening_balance(db, 1500, gold_grams=-1, cash_toman=0, ref_id="u1")
    assert n == 1
    method, params = mock_enqueue.call_args.args[1], mock_enqueue.call_args.args[2]
    assert method == "DoNewSanadTalabBedehi"
    assert params[1] == 1500
    assert params[7] == 1  # طلب ما = بدهکار
    assert params[11] == 1.0
    assert params[9] == "مانده از قبل"


def test_sanad_missing_error_is_not_generic_api_failure():
    assert tahesab.sanad_missing_error("سند یافت نشد.") is True
    assert tahesab.sanad_missing_error("فاکتور پیدا نشد") is True
    # Tahesab's API window label for any failed call — must keep retrying real errors.
    assert tahesab.sanad_missing_error("ارسال ناموفق") is False
    assert tahesab.sanad_missing_error("timeout") is False


def test_db_guard_empty_dbname_is_not_allow_list_noise():
    """New-PC symptom: CheckHealth returns blank fields — call it out clearly."""
    tahesab.settings.TAHESAB_DBNAME = "DB"
    tahesab.settings.TAHESAB_ALLOWED_DBNAMES = "db"
    tahesab.settings.TAHESAB_BLOCKED_DBNAMES = "TahesabDB"
    ok, reason = tahesab.assert_target_db_allowed("")
    assert ok is False
    assert "empty DBName" in reason
    ok, reason = tahesab.assert_target_db_allowed(None)
    assert ok is False
    assert "empty DBName" in reason


def test_factor_code_length_and_prefix():
    code = tahesab._factor_code_for_order("a1b2c3d4-e5f6-7890-abcd-ef1234567890")
    assert code.startswith("GA")
    assert len(code) >= 20
    assert "-" not in code


@patch("app.services.tahesab.httpx.Client")
def test_call_method_direct_posts_ascii_unicode_escapes(mock_client_cls):
    client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = client
    client.post.return_value = _FakeResp(200, {"OK": 1043})

    data = tahesab.call_method_direct(
        "DoNewMoshtari",
        ["علی تست", "اپلیکیشن", "09121234567", "", "0012345678", "", "", -1, 1043, 0],
    )
    assert data == {"OK": 1043}
    args, kwargs = client.post.call_args
    assert args[0] == "https://203.0.113.10:8081"
    assert kwargs["headers"]["Authorization"] == "Bearer TESTTOKEN"
    assert "charset=utf-8" in kwargs["headers"]["Content-Type"]
    raw = kwargs["content"]
    assert isinstance(raw, (bytes, bytearray))
    assert raw.isascii()
    assert b"\\u0639" in raw or b"\\u0639" in raw  # ع
    assert b"\\u00d9" not in raw
    assert "علی تست".encode("utf-8") not in raw


def test_persian_for_tahesab_maps_yeh_keheh():
    assert tahesab._persian_for_tahesab("علی") == "علي"
    assert "\u06cc" not in tahesab._persian_for_tahesab("ته‌حساب")
    assert "\u200c" not in tahesab._persian_for_tahesab("ته‌حساب")


@patch("app.services.tahesab.enqueue_method", return_value="job-1")
def test_create_moshtari_always_queues(mock_enqueue):
    db = MagicMock()
    code = tahesab.create_moshtari(
        name="رضا",
        tel="0912",
        code_meli="1",
        moshtari_code=2001,
        db=db,
        ref_id="u1",
    )
    assert code == 2001
    mock_enqueue.assert_called_once()
    assert mock_enqueue.call_args[0][1] == "DoNewMoshtari"


def test_enqueue_flushes_without_commit():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    oid = tahesab.enqueue_method(db, "DoNewMoshtari", ["a"], ref_type="user", ref_id="u1")
    assert oid
    db.add.assert_called_once()
    db.flush.assert_called_once()
    db.commit.assert_not_called()


@patch("app.services.tahesab.call_method_direct")
def test_process_outbox_links_duplicate_phone(mock_direct):
    mock_direct.side_effect = [
        {"ERROR": "تلفن تکراری می باشد."},
        {"1": {"Code": 88, "Name": "x", "Tel": "09120001122"}},
    ]
    db = MagicMock()
    job = SimpleNamespace(
        id="j1",
        method="DoNewMoshtari",
        params_json='["n","g","09120001122","","1","","",-1,1025,0]',
        ref_type="user",
        ref_id="u1",
        attempts=0,
        status="pending",
        last_error=None,
        result_json=None,
    )
    with patch("app.services.tahesab.apply_bridge_result") as apply:
        status = tahesab.process_outbox_job(db, job)
    assert status == "done"
    assert job.status == "done"
    apply.assert_called_once()
    assert apply.call_args[0][2]["OK"] == 88


@patch("app.services.tahesab.call_method_direct")
def test_process_outbox_duplicate_factor_is_success(mock_direct):
    mock_direct.return_value = {"ERROR": "کد فاکتور ارسالی شما (Factor_Code) تکراری می باشد."}
    params = [1, 1002, -1, 1, 1405, 7, 14, 15.0, 750.0, 0, "", 1, 1.0, 0, 1, 1.0, "sharh", "GAFACTOR15"]
    db = MagicMock()
    job = SimpleNamespace(
        id="j1",
        method="DoNewSanadBuySaleGOLD",
        params_json=__import__("json").dumps(params),
        ref_type="order",
        ref_id="o1",
        attempts=0,
        status="pending",
        last_error=None,
        result_json=None,
    )
    with patch("app.services.tahesab.apply_bridge_result") as apply:
        status = tahesab.process_outbox_job(db, job)
    assert status == "done"
    apply.assert_called_once()
    assert apply.call_args[0][2]["OK"] == "GAFACTOR15"


@patch("app.services.tahesab.call_method_direct", return_value=None)
def test_process_outbox_keeps_pending_when_offline(_mock):
    db = MagicMock()
    job = SimpleNamespace(
        id="j1",
        method="DoNewMoshtari",
        params_json="[]",
        ref_type="user",
        ref_id="u1",
        attempts=0,
        status="pending",
        last_error=None,
        result_json=None,
    )
    status = tahesab.process_outbox_job(db, job)
    assert status == "pending"
    assert job.status == "pending"
    assert "unreachable" in (job.last_error or "")


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
@patch("app.services.tahesab.sync_user_to_tahesab")
def test_sync_accepted_order_gold(mock_sync_user, mock_sanad):
    mock_sync_user.return_value = 1043
    mock_sanad.return_value = "GAOKFACTORCODE00000001"

    user = SimpleNamespace(
        id="u1",
        user_code="1043",
        tahesab_moshtari_id=1043,
        full_name="رضا",
        phone_number="0912",
        national_id="1",
        referrer=None,
    )
    order = SimpleNamespace(
        id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        user_id="u1",
        side=SimpleNamespace(value="buy"),
        amount_type=SimpleNamespace(value="weight"),
        goldbridge_item_id=1,
        value=2.0,
        description="",
        updated_at=datetime(2025, 10, 5, 12, 0, 0),
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        mesghal17_price_at_submit=30_000_000,
        price_at_submit=6_800_000,
        tahesab_factor_code=None,
    )

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user

    code = tahesab.sync_accepted_order_to_tahesab(db, order)

    assert code == "GAOKFACTORCODE00000001"
    # Factor is persisted only after outbox ack — not optimistically.
    assert order.tahesab_factor_code is None
    kwargs = mock_sanad.call_args.kwargs
    assert kwargs["buy_or_sale"] == 1
    assert kwargs["vazn"] == 2.0
    assert kwargs["ayar"] == 750
    assert kwargs["is_abshode"] == 1
    assert kwargs["mazaneh_is_gram"] == 0
    assert kwargs["moshtari_code"] == 1043
    assert kwargs["mablagh_kol"] == 2.0 * 6_800_000 * 10  # toman * scale
    assert kwargs["sharh"] == "اپ خرید طلا کد مشتری 1043 سفارش aaaaaaaa"


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
@patch("app.services.tahesab.sync_user_to_tahesab")
def test_sync_accepted_order_defers_until_moshtari(mock_sync_user, mock_sanad):
    mock_sync_user.return_value = None
    user = SimpleNamespace(
        id="u1",
        user_code="1024",
        tahesab_moshtari_id=None,
        full_name="ساسان",
        phone_number="09120419503",
        national_id="1",
        referrer=None,
    )
    order = SimpleNamespace(
        id="bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee",
        user_id="u1",
        side=SimpleNamespace(value="buy"),
        amount_type=SimpleNamespace(value="weight"),
        value=1.0,
        description="",
        updated_at=datetime(2025, 10, 5, 12, 0, 0),
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        mesghal17_price_at_submit=30_000_000,
        price_at_submit=6_800_000,
        tahesab_factor_code=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user

    assert tahesab.sync_accepted_order_to_tahesab(db, order) is None
    mock_sync_user.assert_called_once()
    mock_sanad.assert_not_called()


@patch("app.services.tahesab.sync_accepted_order_to_tahesab")
def test_apply_bridge_result_queues_pending_sanads(mock_sync_order):
    tahesab.settings.TAHESAB_MODE = "bridge"
    user = SimpleNamespace(id="u1", tahesab_moshtari_id=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user

    # After OK, apply sets moshtari then flushes pending orders.
    with patch("app.services.tahesab._queue_pending_order_sanads") as flush:
        job = SimpleNamespace(ref_type="user", ref_id="u1")
        tahesab.apply_bridge_result(db, job, {"OK": 1024})
    assert user.tahesab_moshtari_id == 1024
    flush.assert_called_once()


def test_apply_bridge_result_clears_order_sync_flag():
    order = SimpleNamespace(id="o1", tahesab_factor_code=None, tahesab_sync_needed=True)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = order
    job = SimpleNamespace(ref_type="order", ref_id="o1")
    tahesab.apply_bridge_result(db, job, {"OK": "GAFACTOR"})
    assert order.tahesab_factor_code == "GAFACTOR"
    assert order.tahesab_sync_needed is False


def test_disabled_skips_network():
    tahesab.settings.TAHESAB_ENABLED = False
    with patch("app.services.tahesab.httpx.Client") as mock_client_cls:
        assert tahesab.create_moshtari(name="a", tel="1", code_meli="2", db=MagicMock()) is None
        mock_client_cls.assert_not_called()


@patch("app.services.tahesab.sync_accepted_order_to_tahesab")
def test_catchup_syncs_unsynced_accepted(mock_sync):
    tahesab.settings.TAHESAB_ENABLED = True
    tahesab.settings.TAHESAB_TOKEN = "x"
    order = SimpleNamespace(id="o1")
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [order]
    n = tahesab.sync_unsynced_accepted_orders(db)
    assert n == 1
    mock_sync.assert_called_once()
    db.commit.assert_called_once()


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
@patch("app.services.tahesab.sync_user_to_tahesab")
def test_sync_motaferaghe_sell_is_shop_buy_ayar_740(mock_sync_user, mock_sanad):
    from app.services.price_cards import SPECIAL_CARD_MOTAFEREGHE_ID

    mock_sync_user.return_value = 1043
    mock_sanad.return_value = "GAMOTAFERAGHEFACTOR0001"

    user = SimpleNamespace(
        id="u1",
        user_code="1043",
        tahesab_moshtari_id=1043,
        full_name="رضا",
        phone_number="0912",
        national_id="1",
        referrer=None,
    )
    order = SimpleNamespace(
        id="cccccccc-bbbb-cccc-dddd-eeeeeeeeeeee",
        user_id="u1",
        side=SimpleNamespace(value="sell"),
        amount_type=SimpleNamespace(value="weight"),
        value=2.0,
        description="",
        updated_at=datetime(2025, 10, 5, 12, 0, 0),
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        mesghal17_price_at_submit=43_900_000,
        price_at_submit=10_000_000,  # already مثقال / 4.39
        goldbridge_item_id=SPECIAL_CARD_MOTAFEREGHE_ID,
        tahesab_factor_code=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user

    code = tahesab.sync_accepted_order_to_tahesab(db, order)
    assert code == "GAMOTAFERAGHEFACTOR0001"
    kwargs = mock_sanad.call_args.kwargs
    assert kwargs["buy_or_sale"] == 0  # shop buys scrap from the customer
    assert kwargs["ayar"] == 745  # desk عیار; Tahesab converts this to 750
    assert kwargs["is_abshode"] == 0  # خرید متفرقه
    assert kwargs["zaman_tasvie"] == ""  # بدون تسویه
    assert kwargs["mazaneh_is_gram"] == 0  # مظنه مثقال۱۷, not گرم
    assert kwargs["vazn"] == 2.0  # physical grams unchanged
    assert kwargs["mablagh_kol"] == 2.0 * 10_000_000 * 10  # وزن × قیمت گرم × scale
    assert kwargs["mazaneh"] == 43_900_000 * 10  # مثقال۱۷ = گرم × 4.39
    assert "متفرقه" in kwargs["sharh"]
    assert "745" in kwargs["sharh"]
    assert "1043" in kwargs["sharh"]
    assert "cccccccc" in kwargs["sharh"]


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
@patch("app.services.tahesab.sync_user_to_tahesab")
def test_sync_naghd_kartkhan_sharh_and_final_mazaneh(mock_sync_user, mock_sanad):
    """نقد کارتخوان has no Tahesab doc type — شرح + final مظنه."""
    from app.services.price_cards import (
        NAGHD_KARTKHAN_MARKUP_TOMAN,
        SPECIAL_CARD_NAGHD_KARTKHAN_ID,
    )

    mock_sync_user.return_value = 1043
    mock_sanad.return_value = "GAKARTKHANFACTOR0000001"
    final_mesghal = 30_000_000 + 50_000 + NAGHD_KARTKHAN_MARKUP_TOMAN  # raw+comm+100k

    user = SimpleNamespace(
        id="u1",
        user_code="1043",
        tahesab_moshtari_id=1043,
        full_name="ساسی",
        phone_number="0912",
        national_id="1",
        referrer=None,
    )
    order = SimpleNamespace(
        id="eeeeeeee-bbbb-cccc-dddd-eeeeeeeeeeee",
        user_id="u1",
        side=SimpleNamespace(value="buy"),
        amount_type=SimpleNamespace(value="weight"),
        value=1.5,
        description="",
        updated_at=datetime(2025, 10, 5, 12, 0, 0),
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        mesghal17_price_at_submit=final_mesghal,
        price_at_submit=final_mesghal / 4.3318,  # gram18 approx
        goldbridge_item_id=SPECIAL_CARD_NAGHD_KARTKHAN_ID,
        tahesab_factor_code=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user

    code = tahesab.sync_accepted_order_to_tahesab(db, order)
    assert code == "GAKARTKHANFACTOR0000001"
    kwargs = mock_sanad.call_args.kwargs
    assert "نقد کارتخوان" in kwargs["sharh"]
    assert "1043" in kwargs["sharh"]
    assert "eeeeeeee" in kwargs["sharh"]
    assert kwargs["buy_or_sale"] == 1  # shop sells to customer
    assert kwargs["mazaneh"] == final_mesghal * 10
    assert kwargs["mazaneh_is_gram"] == 0
    assert kwargs["is_abshode"] == 1


def test_parse_asnad_rows_keeps_full_app_sharh():
    payload = {
        "41": {
            "ID": 41,
            "Factor_Code": "GAKART001",
            "NO": "فروش طلا",
            "ZamanSabt": "1405/07/14 20:00:00",
            "Vazn": 1.5,
            "Mazaneh": 3015000000,  # final مثقال × scale 10
            "Mali": -104000000,
            "TahesabVazni": 1.5,
            "TahesabMali": -104000000,
            "Sharh1": "اپ نقد کارتخوان خرید طلا کد مشتری 1043 سفارش eeeeeeee",
            "User": "API",
            "IsAbshode": True,
            "Ayar": 750,
        },
    }
    rows = tahesab.parse_asnad_rows(payload)
    assert len(rows) == 1
    assert rows[0]["explanation"] == "اپ نقد کارتخوان خرید طلا کد مشتری 1043 سفارش eeeeeeee"
    assert rows[0]["mazaneh"] == 301_500_000.0
    assert rows[0]["doc_type"] == "فروش طلا"


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
@patch("app.services.tahesab.sync_user_to_tahesab")
def test_sync_motaferaghe_mazaneh_from_gram_when_mesghal_missing(mock_sync_user, mock_sanad):
    from app.services.price_cards import SPECIAL_CARD_MOTAFEREGHE_ID

    mock_sync_user.return_value = 1043
    mock_sanad.return_value = "GAMOTAFERAGHEFACTOR0002"
    user = SimpleNamespace(
        id="u1",
        user_code="1043",
        tahesab_moshtari_id=1043,
        full_name="رضا",
        phone_number="0912",
        national_id="1",
        referrer=None,
    )
    order = SimpleNamespace(
        id="dddddddd-bbbb-cccc-dddd-eeeeeeeeeeee",
        user_id="u1",
        side=SimpleNamespace(value="sell"),
        amount_type=SimpleNamespace(value="weight"),
        value=24.33,
        description="",
        updated_at=datetime(2025, 10, 5, 12, 0, 0),
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        mesghal17_price_at_submit=None,
        price_at_submit=263_644_647,  # گرم; مظنه should be ×4.39
        goldbridge_item_id=SPECIAL_CARD_MOTAFEREGHE_ID,
        tahesab_factor_code=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user
    tahesab.sync_accepted_order_to_tahesab(db, order)
    kwargs = mock_sanad.call_args.kwargs
    assert kwargs["vazn"] == 24.33
    assert kwargs["mazaneh_is_gram"] == 0
    assert kwargs["mazaneh"] == 263_644_647 * 4.39 * 10
    assert kwargs["mablagh_kol"] == 24.33 * 263_644_647 * 10


def test_motaferaghe_commission_is_added_on_top_of_the_main_customer_buy():
    from app.gold_conversion import motaferaghe_customer_gram

    # Main raw 110,750,000. همکار ویترین دار buy fee 20,000 makes خرید مشتری
    # 110,770,000. متفرقه adds its own 20,000, then ÷ 4.39.
    customer_gram, final = motaferaghe_customer_gram(
        110_750_000, "fixed", 20_000, "fixed", 20_000
    )
    assert abs(customer_gram - 110_770_000 / 4.39) < 1e-4
    assert abs(final - (110_770_000 + 20_000) / 4.39) < 1e-4
    assert round(final) == 25_236_902


def test_motaferaghe_weight_converts_740_to_750_then_mesghal17():
    from app.gold_conversion import (
        MOTAFEREGHE_TO_GRAM18,
        gram18_to_motaferaghe_mesghal17,
        motaferaghe_to_gram18,
        motaferaghe_vazn_mesghal17,
        motaferaghe_weight_to_ayar750,
    )

    assert abs(motaferaghe_to_gram18(4.39) - 1.0) < 1e-9
    assert abs(gram18_to_motaferaghe_mesghal17(4.39) - 1.0) < 1e-9
    assert abs(motaferaghe_weight_to_ayar750(750.0) - 740.0) < 1e-9
    expected = (10.0 * 740.0 / 750.0) / MOTAFEREGHE_TO_GRAM18
    assert abs(motaferaghe_vazn_mesghal17(10.0) - expected) < 1e-9


def test_mesghal17_weight_to_gram18():
    from app.gold_conversion import MESGHAL17_TO_GRAM18, mesghal17_weight_to_gram18

    assert abs(mesghal17_weight_to_gram18(1.0) - MESGHAL17_TO_GRAM18) < 1e-9
    assert abs(mesghal17_weight_to_gram18(2.0) - 2.0 * MESGHAL17_TO_GRAM18) < 1e-9


def test_parse_mande_rows_from_docs_shape():
    rows = tahesab.parse_mande_rows(
        {
            "MandeHesab": [
                {"Code": "1043", "MandeyeVazni": 2.5, "MandeyeMali": 1_500_000},
                {"Code": 88, "MandeyeVazni": "-1.0", "MandeyeMali": "-20000"},
            ]
        }
    )
    assert rows == [
        {"code": 1043, "vazni": 2.5, "mali": 1_500_000.0},
        {"code": 88, "vazni": -1.0, "mali": -20_000.0},
    ]


def test_parse_mande_prefers_details_mande_tala():
    rows = tahesab.parse_mande_rows(
        {
            "MandeHesab": [
                {
                    "Code": "1002",
                    "MandeyeMali": "4194765513",
                    "MandeyeVazni": "-1.444",
                    "details": [
                        {"Name": "مانده مالی", "Value": "4194765513"},
                        {"Name": "مانده طلا", "Value": "-1.444", "Value1": "-1.444"},
                    ],
                }
            ]
        }
    )
    assert rows[0]["code"] == 1002
    assert rows[0]["vazni"] == -1.444
    assert rows[0]["mali"] == 4194765513.0


def test_apply_mande_rows_keeps_tahesab_grams_and_unscales_cash():
    user = SimpleNamespace(
        id="u1",
        user_code="1043",
        tahesab_moshtari_id=1043,
        tahesab_gold_balance=None,
        tahesab_cash_balance=None,
        tahesab_balance_at=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user
    n = tahesab.apply_mande_rows(
        db, [{"code": 1043, "vazni": -1.444, "mali": 4_194_765_513}]
    )
    assert n == 1
    assert user.tahesab_gold_balance == -1.444
    assert user.tahesab_gold_balance != -1.444 * 4.3318
    assert user.tahesab_cash_balance == 419_476_551.3
    assert user.tahesab_balance_at is not None


def test_parse_mande_rows_persian_digits():
    rows = tahesab.parse_mande_rows(
        {"mandehesab": [{"Code": "۱۰۴۳", "MandeyeVazni": "1.5", "MandeyeMali": "0"}]}
    )
    # Arabic decimal ٫ may not parse; at least Code maps.
    assert rows[0]["code"] == 1043


@patch("app.services.tahesab.enqueue_mande_for_user")
@patch("app.services.tahesab.request_asnad_refresh", return_value=True)
def test_apply_bridge_result_order_queues_mande(mock_asnad, mock_mande):
    user = SimpleNamespace(id="u1", tahesab_moshtari_id=1043)
    order = SimpleNamespace(
        id="o1",
        user_id="u1",
        tahesab_factor_code=None,
        tahesab_sync_needed=True,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = [order, user]
    job = SimpleNamespace(method="DoNewSanadBuySaleGOLD", ref_type="order", ref_id="o1")
    tahesab.apply_bridge_result(db, job, {"OK": "GAFACTOR"})
    assert order.tahesab_factor_code == "GAFACTOR"
    mock_mande.assert_called_once()
    assert mock_mande.call_args.kwargs["ref_suffix"] == "o1"
    mock_asnad.assert_called_once()


def test_apply_bridge_result_mande_updates_user():
    user = SimpleNamespace(
        id="u1",
        user_code="1043",
        tahesab_moshtari_id=1043,
        tahesab_gold_balance=None,
        tahesab_cash_balance=None,
        tahesab_balance_at=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user
    job = SimpleNamespace(method="getmandehesabbycode", ref_type="mande-day", ref_id="2026-10-06:0")
    tahesab.apply_bridge_result(
        db,
        job,
        {"MandeHesab": [{"Code": 1043, "MandeyeVazni": 1, "MandeyeMali": 10000}]},
    )
    assert user.tahesab_gold_balance == 1.0
    assert user.tahesab_cash_balance == 1000.0


@patch("app.services.tahesab.call_method_direct")
def test_process_outbox_mande_without_ok_is_success(mock_direct):
    mock_direct.return_value = {
        "MandeHesab": [{"Code": 1, "MandeyeVazni": 0, "MandeyeMali": 0}]
    }
    db = MagicMock()
    job = SimpleNamespace(
        id="j1",
        method="getmandehesabbycode",
        params_json='["1"]',
        ref_type="mande",
        ref_id="u1",
        attempts=0,
        status="pending",
        last_error=None,
        result_json=None,
    )
    with patch("app.services.tahesab.apply_bridge_result") as apply:
        status = tahesab.process_outbox_job(db, job)
    assert status == "done"
    apply.assert_called_once()


@patch("app.services.tahesab.enqueue_mande_for_all_users", return_value=3)
def test_maybe_enqueue_on_first_online(mock_enq):
    db = MagicMock()
    with patch("app.services.tahesab._get_app_setting", return_value=None), patch(
        "app.services.tahesab._set_app_setting"
    ) as set_s:
        n = tahesab.maybe_enqueue_online_mande_refresh(db)
    assert n == 3
    mock_enq.assert_called_once()
    keys = [c.args[1] for c in set_s.call_args_list]
    assert tahesab.SETTING_MANDE_REFRESH_DAY in keys
    assert tahesab.SETTING_AGENT_LAST_SEEN in keys


@patch("app.services.tahesab.enqueue_mande_for_all_users", return_value=1)
def test_maybe_enqueue_after_agent_gap(mock_enq):
    now = datetime.utcnow()
    last = (now - timedelta(minutes=31)).isoformat()
    today = tahesab._tehran_today_iso()

    def get_s(_db, key):
        if key == tahesab.SETTING_AGENT_LAST_SEEN:
            return last
        if key == tahesab.SETTING_MANDE_HOLD_DAY:
            return None
        return today

    db = MagicMock()
    with patch("app.services.tahesab._get_app_setting", side_effect=get_s), patch(
        "app.services.tahesab._set_app_setting"
    ):
        n = tahesab.maybe_enqueue_online_mande_refresh(db)
    assert n == 1
    mock_enq.assert_called_once()


@patch("app.services.tahesab.enqueue_mande_for_all_users", return_value=1)
def test_maybe_enqueue_skips_same_day_recent_poll(mock_enq):
    now = datetime.utcnow()
    last = (now - timedelta(seconds=10)).isoformat()
    today = tahesab._tehran_today_iso()

    def get_s(_db, key):
        if key == tahesab.SETTING_AGENT_LAST_SEEN:
            return last
        if key == tahesab.SETTING_MANDE_HOLD_DAY:
            return None
        return today

    db = MagicMock()
    with patch("app.services.tahesab._get_app_setting", side_effect=get_s), patch(
        "app.services.tahesab._set_app_setting"
    ):
        n = tahesab.maybe_enqueue_online_mande_refresh(db)
    assert n == 0
    mock_enq.assert_not_called()


@patch("app.services.tahesab.enqueue_mande_for_all_users", return_value=2)
def test_maybe_enqueue_on_new_tehran_day(mock_enq):
    now = datetime.utcnow()
    last = (now - timedelta(seconds=5)).isoformat()

    def get_s(_db, key):
        if key == tahesab.SETTING_AGENT_LAST_SEEN:
            return last
        return "2020-01-01"

    db = MagicMock()
    with patch("app.services.tahesab._get_app_setting", side_effect=get_s), patch(
        "app.services.tahesab._set_app_setting"
    ):
        n = tahesab.maybe_enqueue_online_mande_refresh(db)
    assert n == 2
    mock_enq.assert_called_once()


@patch("app.services.tahesab.enqueue_method", return_value="job-mande")
def test_enqueue_mande_for_user_uses_code(mock_enqueue):
    db = MagicMock()
    user = SimpleNamespace(id="u1", tahesab_moshtari_id=1043)
    oid = tahesab.enqueue_mande_for_user(db, user, ref_suffix="order-1")
    assert oid == "job-mande"
    mock_enqueue.assert_called_once()
    args, kwargs = mock_enqueue.call_args
    assert args[1] == "getmandehesabbycode"
    assert args[2] == ["1043"]
    assert kwargs["ref_type"] == "mande"
    assert kwargs["ref_id"] == "u1:order-1"


@patch("app.services.tahesab.enqueue_mande_for_user", return_value="job-mande")
def test_request_mande_skips_when_fresh(mock_enq):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1043,
        tahesab_balance_at=datetime.utcnow(),
    )
    assert tahesab.request_mande_refresh(MagicMock(), user, force=False) is None
    mock_enq.assert_not_called()


@patch("app.services.tahesab.enqueue_mande_for_user", return_value="job-mande")
def test_request_mande_force_enqueues_even_if_fresh(mock_enq):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1043,
        tahesab_balance_at=datetime.utcnow(),
    )
    assert tahesab.request_mande_refresh(MagicMock(), user, force=True) == "job-mande"
    mock_enq.assert_called_once()


@patch("app.services.tahesab.enqueue_mande_for_user", return_value="job-mande")
def test_request_mande_enqueues_when_stale(mock_enq):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1043,
        tahesab_balance_at=datetime.utcnow() - timedelta(minutes=6),
    )
    assert tahesab.request_mande_refresh(MagicMock(), user, force=False) == "job-mande"
    mock_enq.assert_called_once()


@patch("app.services.tahesab.create_moshtari")
@patch("app.services.tahesab._queue_pending_order_sanads")
@patch("app.services.tahesab.enqueue_mande_for_user")
@patch("app.services.tahesab.lookup_existing_moshtari", return_value=55)
def test_sync_user_links_existing_without_create(
    mock_lookup, mock_mande, mock_sanads, mock_create
):
    user = SimpleNamespace(
        id="u1",
        user_code="1001",
        tahesab_moshtari_id=None,
        full_name="علی",
        phone_number="09120001122",
        national_id="1",
        referrer=None,
    )
    code = tahesab.sync_user_to_tahesab(MagicMock(), user)
    assert code == 55
    assert user.tahesab_moshtari_id == 55
    mock_create.assert_not_called()
    mock_lookup.assert_called_once()
    mock_sanads.assert_called_once()


@patch("app.services.tahesab.create_moshtari", return_value=None)
@patch("app.services.tahesab.lookup_existing_moshtari")
def test_sync_user_bridge_queues_without_direct_lookup(mock_lookup, mock_create):
    tahesab.settings.TAHESAB_MODE = "bridge"
    user = SimpleNamespace(
        id="u1",
        user_code="1001",
        tahesab_moshtari_id=None,
        full_name="علی",
        phone_number="09120001122",
        national_id="1",
        referrer=None,
    )
    code = tahesab.sync_user_to_tahesab(MagicMock(), user)
    assert code is None
    mock_lookup.assert_not_called()
    mock_create.assert_called_once()


@patch("app.services.tahesab.lookup_existing_moshtari", return_value=None)
@patch("app.services.tahesab.call_method_direct")
def test_process_outbox_refuses_duplicate_customer_code(mock_direct, mock_lookup):
    mock_direct.return_value = {"ERROR": "کد مشتری تکراری می باشد."}
    db = MagicMock()
    job = SimpleNamespace(
        id="j1",
        method="DoNewMoshtari",
        params_json='["پوشش از تهران","g","09120001122","","1","","",-1,1032,0]',
        ref_type="user",
        ref_id="u1",
        attempts=0,
        status="pending",
        last_error=None,
        result_json=None,
    )
    with patch("app.services.tahesab.apply_bridge_result") as apply:
        status = tahesab.process_outbox_job(db, job)
    assert status == "error"
    apply.assert_not_called()
    mock_lookup.assert_not_called()
    assert job.status == "error"


@patch("app.services.tahesab.lookup_existing_moshtari", return_value=88)
@patch("app.services.tahesab.call_method_direct")
def test_process_outbox_links_duplicate_phone(mock_direct, mock_lookup):
    mock_direct.return_value = {"ERROR": "تلفن تکراری است"}
    db = MagicMock()
    job = SimpleNamespace(
        id="j1",
        method="DoNewMoshtari",
        params_json='["n","g","09120001122","","1","","",-1,1025,0]',
        ref_type="user",
        ref_id="u1",
        attempts=0,
        status="pending",
        last_error=None,
        result_json=None,
    )
    with patch("app.services.tahesab.apply_bridge_result") as apply:
        status = tahesab.process_outbox_job(db, job)
    assert status == "done"
    apply.assert_called_once()
    assert apply.call_args[0][2]["OK"] == 88
    assert apply.call_args[0][2]["linked"] is True


def test_resolve_duplicate_uses_phone_not_taken_code():
    with patch("app.services.tahesab.lookup_existing_moshtari", return_value=88) as lookup:
        code = tahesab.resolve_duplicate_moshtari(
            ["n", "g", "0912", "", "1", "", "", -1, 1025, 0]
        )
    assert code == 88
    assert lookup.call_args.kwargs["tel"] == "0912"
    assert "preferred_code" not in lookup.call_args.kwargs


def test_same_code_rejects_a_different_person():
    identity = tahesab.moshtari_identity(
        {"DoListMoshtari": [{"Code": 1032, "Name": "احمد رضایی", "GoroupName": "آبشده فروشان"}]},
        1032,
    )
    assert identity["name"] == "احمد رضایی"
    assert identity["group_name"] == "آبشده فروشان"
    assert tahesab.names_are_same_customer("احمد  رضایی", "احمد رضایی")
    conflict = tahesab.other_person_on_code("پوشش از تهران", identity)
    assert conflict and "1032" in conflict and "احمد رضایی" in conflict
    assert tahesab.other_person_on_code("احمد رضایی", identity) is None
    assert "کد دیگری" in tahesab.code_taken_message(identity)


def _apply_one_group(code: int, group: str, old_role: str, existing_names: list[str]):
    user = SimpleNamespace(tahesab_moshtari_id=code, user_code=str(code), role_id=old_role)
    roles = [SimpleNamespace(id=f"role-{name}", name=name) for name in existing_names]
    created = []

    class FakeQuery:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *_args, **_kwargs):
            return self

        def all(self):
            return list(self.rows)

    class FakeDB:
        def query(self, model):
            if getattr(model, "__name__", "") == "User":
                return FakeQuery([user])
            return FakeQuery(roles)

        def add(self, obj):
            if obj.__class__.__name__ == "Role":
                created.append(obj)

        def flush(self):
            return None

        def commit(self):
            return None

    updated = tahesab.apply_customer_groups(
        FakeDB(),
        {"DoListMoshtari": [{"Code": code, "Name": "x", "GoroupName": group}]},
    )
    return updated, user.role_id, created


def test_gorooh_rows_keep_every_group():
    rows = tahesab.parse_gorooh_rows(
        {
            "rows": [
                {"GID": 0, "Name": "اپليكيشن"},
                {"GID": 2, "Name": "همکار ويترين دار"},
                {"GID": 4, "Name": "آبشده فروش"},
            ]
        }
    )
    assert [row["name"] for row in rows] == ["اپليكيشن", "همکار ويترين دار", "آبشده فروش"]


def test_ack_keeps_a_group_array():
    from app.routers.tahesab_bridge import _normalize_ack_result

    out = _normalize_ack_result(
        [
            {"GID": 1, "Name": "صندوق"},
            {"GID": 4, "Name": "آبشده فروش"},
        ]
    )
    assert [row["Name"] for row in out["rows"]] == ["صندوق", "آبشده فروش"]
    assert _normalize_ack_result([{"OK": "12"}]) == {"OK": "12"}


def test_tahesab_groups_create_missing_roles_and_keep_fees():
    existing = SimpleNamespace(
        name="همکار ویترین دار",
        commission_value=10000,
        price_label_mode="mesghal_and_gram18",
    )
    created = []

    class FakeQuery:
        def all(self):
            return [existing]

    class FakeDB:
        def query(self, _model):
            return FakeQuery()

        def add(self, obj):
            created.append(obj)

        def commit(self):
            return None

    stats = tahesab.ensure_roles_from_group_names(
        FakeDB(),
        ["همکار ويترين دار", "آبشده فروش", "  "],
    )
    assert stats["created"] == ["آبشده فروش"]
    assert stats["existing"] == ["همکار ویترین دار"]
    assert existing.commission_value == 10000
    assert existing.price_label_mode == "mesghal_and_gram18"
    assert created[0].name == "آبشده فروش"
    assert created[0].commission_value == 0
    assert created[0].price_label_mode == "mesghal_and_gram18"
    assert stats["removed"] == []


def test_refresh_keeps_categories_already_on_customers():
    kept = SimpleNamespace(
        id="keep",
        name="همکار ویترین دار",
        commission_value=10000,
        price_label_mode="gram18_only",
    )
    stale = SimpleNamespace(id="stale", name="خانگی ویژه", commission_value=130000)
    member = SimpleNamespace(role_id="stale")
    deleted_roles = []
    deleted_fees = []

    class FakeQuery:
        def __init__(self, model):
            self.model = getattr(model, "__name__", "")

        def filter(self, *_args, **_kwargs):
            return self

        def all(self):
            if self.model == "Role":
                return [kept, stale]
            if self.model == "User":
                return [member]
            return []

        def delete(self, **_kwargs):
            if self.model == "PriceCardCommission":
                deleted_fees.append(self.model)
            return 1

    class FakeDB:
        def query(self, model):
            return FakeQuery(model)

        def add(self, _obj):
            return None

        def delete(self, obj):
            deleted_roles.append(obj.name)

        def commit(self):
            return None

    stats = tahesab.ensure_roles_from_group_names(FakeDB(), ["همکار ويترين دار"])
    assert stats["existing"] == ["همکار ویترین دار"]
    assert stats["removed"] == []
    assert stats["created"] == []
    assert kept.commission_value == 10000
    assert kept.price_label_mode == "gram18_only"
    assert member.role_id == "stale"
    assert deleted_roles == []
    assert deleted_fees == []


def test_customer_list_follows_the_tahesab_group():
    seller_n, seller_role, seller_created = _apply_one_group(
        1032, "آبشده فروشان", "old-seller", ["آبشده فروشان", "همکار ویترین دار", "کاربر خانگی"]
    )
    home_n, home_role, home_created = _apply_one_group(
        2001, "کاربر خانگی", "old-home", ["آبشده فروشان", "همکار ویترین دار", "کاربر خانگی"]
    )
    moved_n, moved_role, moved_created = _apply_one_group(
        1029, "همکار ويترين دار", "role-اپليكيشن", ["اپليكيشن", "همکار ویترین دار"]
    )
    same_n, same_role, same_created = _apply_one_group(
        1010, "همکار ویترین دار", "role-همکار ویترین دار", ["همکار ویترین دار"]
    )
    default_n, default_role, default_created = _apply_one_group(
        3001, "اپلیکیشن", "kept-home", ["همکار ویترین دار", "کاربر خانگی"]
    )
    unknown_n, unknown_role, unknown_created = _apply_one_group(
        4001, "صندوق", "kept-vitrin", ["همکار ویترین دار", "کاربر خانگی"]
    )
    assert seller_n == 1 and seller_role == "role-آبشده فروشان" and seller_created == []
    assert home_n == 1 and home_role == "role-کاربر خانگی" and home_created == []
    assert moved_n == 1 and moved_role == "role-همکار ویترین دار" and moved_created == []
    assert same_n == 0 and same_role == "role-همکار ویترین دار" and same_created == []
    assert default_n == 0 and default_role == "kept-home" and default_created == []
    assert unknown_n == 0 and unknown_role == "kept-vitrin" and unknown_created == []


def test_empty_category_is_filled_from_the_tahesab_group():
    updated, role_id, created = _apply_one_group(
        1032, "آبشده فروشان", None, ["آبشده فروشان", "همکار ویترین دار"]
    )
    assert updated == 1
    assert role_id == "role-آبشده فروشان"
    assert created == []


@patch("app.services.tahesab.sync_unsynced_users_to_tahesab", return_value=2)
def test_replay_book_clears_old_ids_and_flags_posted_orders(mock_sync):
    user = SimpleNamespace(tahesab_moshtari_id=1001)
    order = SimpleNamespace(tahesab_factor_code="GAold", tahesab_sync_needed=False)
    db = MagicMock()

    def query_side(model):
        name = getattr(model, "__name__", "")
        q = MagicMock()
        if name == "User":
            q.order_by.return_value.all.return_value = [user]
        else:
            q.filter.return_value.all.return_value = [order]
        return q

    db.query.side_effect = query_side
    stats = tahesab.replay_synced_book_to_bridge(db)
    assert user.tahesab_moshtari_id is None
    assert order.tahesab_factor_code is None
    assert order.tahesab_sync_needed is True
    assert stats == {"users_queued": 2, "orders_flagged": 1}
    mock_sync.assert_called_once()


@patch("app.services.tahesab.sync_user_to_tahesab")
def test_catchup_syncs_unsynced_users(mock_sync):
    user = SimpleNamespace(id="u1", user_code="1001")
    db = MagicMock()
    user_q = MagicMock()
    user_q.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
        user
    ]
    outbox_q = MagicMock()
    outbox_q.filter.return_value.first.return_value = None

    def query_side(model):
        name = getattr(model, "__name__", "")
        if name == "TahesabOutbox":
            return outbox_q
        return user_q

    db.query.side_effect = query_side
    n = tahesab.sync_unsynced_users_to_tahesab(db)
    assert n == 1
    mock_sync.assert_called_once()
    db.commit.assert_called_once()


@patch("app.services.tahesab.sync_user_to_tahesab")
def test_catchup_skips_users_with_pending_moshtari_job(mock_sync):
    user = SimpleNamespace(id="u1", user_code="1001")
    db = MagicMock()
    user_q = MagicMock()
    user_q.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
        user
    ]
    outbox_q = MagicMock()
    outbox_q.filter.return_value.first.return_value = SimpleNamespace(id="job1")

    def query_side(model):
        name = getattr(model, "__name__", "")
        if name == "TahesabOutbox":
            return outbox_q
        return user_q

    db.query.side_effect = query_side
    n = tahesab.sync_unsynced_users_to_tahesab(db)
    assert n == 0
    mock_sync.assert_not_called()
    db.commit.assert_not_called()


@patch("app.services.tahesab.clear_mande_hold")
@patch("app.services.tahesab.cancel_pending_mande_jobs", return_value=2)
def test_reset_all_app_remainings_zeros_cache_and_ledger(mock_cancel, mock_hold):
    user = SimpleNamespace(
        id="u1",
        user_code="1001",
        tahesab_gold_balance=-1.444,
        tahesab_cash_balance=419_476_551.3,
        tahesab_balance_at=None,
    )
    db = MagicMock()
    calls = {"n": 0}

    def query_side(*_args, **_kwargs):
        calls["n"] += 1
        q = MagicMock()
        if calls["n"] == 1:
            q.all.return_value = [user]
        elif calls["n"] == 2:
            q.filter.return_value.group_by.return_value.all.return_value = [
                ("u1", -1.444, 419_476_551.3)
            ]
        else:
            q.filter.return_value.first.return_value = None
        return q

    db.query.side_effect = query_side
    stats = tahesab.reset_all_app_remainings(db)
    assert stats["users"] == 1
    assert stats["ledger_offsets"] == 1
    assert stats["mande_cancelled"] == 2
    assert user.tahesab_gold_balance == 0.0
    assert user.tahesab_cash_balance == 0.0
    assert user.tahesab_balance_at is not None
    mock_cancel.assert_called_once()
    mock_hold.assert_called_once()
    offset = [
        call[0][0]
        for call in db.add.call_args_list
        if getattr(call[0][0], "gold_change", None) is not None
    ][-1]
    assert offset.gold_change == 1.444
    assert offset.cash_change == -419_476_551.3


def test_parse_asnad_rows_running_balance_and_full_app_sharh():
    payload = {
        "17": {
            "ID": 17,
            "Factor_Code": "ga1",
            "NO": "فروش طلا",
            "ZamanSabt": "1405/07/14 17:26:32",
            "Tarikh": "1405/07/14",
            "Sh_Factor": 16190,
            "No_Kar": None,
            "Fi": "null",
            "Vazn": 2,
            "Mazaneh": 1156800000,
            "Mali": -534096680,
            "TabdilVazn": 2,
            "TahesabVazni": 2,
            "TahesabMali": -534096680,
            "Sharh1": "اپ خرید طلا کد مشتری 1002 سفارش a183e7af",
            "User": "APi",
        },
        "23": {
            "ID": 23,
            "Factor_Code": "x23",
            "NO": "ورود متفرقه",
            "ZamanSabt": "1405/07/14 17:46:45",
            "Vazn": 24.33,
            "Mazaneh": "null",
            "Mali": "null",
            "TabdilVazn": 24.006,
            "TahesabVazni": 2,
            "TahesabMali": 6380377580,
            "Sharh1": None,
            "User": "مدير",
        },
    }
    rows = tahesab.parse_asnad_rows(payload)
    assert len(rows) == 2
    assert rows[0]["doc_type"] == "فروش طلا"
    assert rows[0]["is_shop_entry"] is False
    assert rows[0]["explanation"] == "اپ خرید طلا کد مشتری 1002 سفارش a183e7af"
    assert rows[0]["money"] == -53409668.0  # unscaled /10
    assert rows[0]["mazaneh"] == 115680000.0  # unscaled /10
    assert rows[0]["tarikh"] == "1405/07/14"
    assert rows[0]["sh_factor"] == "16190"
    assert rows[0]["no_kar"] == ""
    assert rows[0]["fi"] is None
    assert rows[1]["doc_type"] == "ورود متفرقه"
    assert rows[1]["is_shop_entry"] is True
    assert rows[1]["weight"] == 24.33
    assert rows[1]["cash_balance"] == 638037758.0
    assert rows[1]["mazaneh"] is None
    assert rows[1]["explanation"] == ""
    # 17:26:32 and 17:46:45 are Tehran. Stored UTC is 3:30 earlier.
    assert rows[0]["created_at"] == "2026-10-06T13:56:32Z"
    assert rows[1]["created_at"] == "2026-10-06T14:16:45Z"


def test_parse_asnad_rows_abshode_lab_and_ang():
    payload = {
        "33": {
            "ID": 33,
            "NO": "خروج آبشده",
            "ZamanSabt": "1405/07/14 19:32:44",
            "Vazn": 22.3,
            "TabdilVazn": -22.241,
            "Ayar": 748,
            "Name_az": "رزابهر",
            "Sh_Sharti": "07530",
            "IsAbshode": True,
            "TahesabVazni": -21.652,
            "TahesabMali": 0,
        },
        "34": {
            "ID": 34,
            "NO": "ورود آبشده",
            "ZamanSabt": "1405/07/14 19:33:03",
            "Vazn": 9,
            "TabdilVazn": 9,
            "Ayar": 750,
            "Name_az": "رزابهر",
            "Sh_Sharti": "3424",
            "IsAbshode": True,
            "TahesabVazni": -12.652,
            "TahesabMali": 0,
        },
    }
    rows = tahesab.parse_asnad_rows(payload)
    assert len(rows) == 2
    out = rows[0]
    assert out["doc_type"] == "خروج آبشده"
    assert out["is_shop_entry"] is True
    assert out["weight"] == 22.3
    assert out["tabdil_vazn"] == -22.241
    assert out["ayar"] == 748.0
    assert out["lab_name"] == "رزابهر"
    assert out["ang"] == "07530"
    assert out["is_abshode"] is True
    assert rows[1]["ang"] == "3424"


def test_shop_entry_follows_the_tahesab_user_not_the_sharh():
    payload = {
        "1": {
            "ID": 1,
            "NO": "پولی کردن",
            "User": "مدير",
            "Sharh1": "اپ پرداخت کد مشتری 1002 سفارش aaaa",
            "Mali": 1000,
        },
        "2": {
            "ID": 2,
            "NO": "خرید آبشده",
            "User": "API",
            "Sharh1": "اپ فروش طلا کد مشتری 1002 سفارش bbbb",
            "Vazn": 1,
        },
    }
    rows = tahesab.parse_asnad_rows(payload)
    assert rows[0]["doc_type"] == "پولی کردن"
    assert rows[0]["is_shop_entry"] is True
    assert rows[1]["doc_type"] == "خرید آبشده"
    assert rows[1]["is_shop_entry"] is False


def test_apply_asnad_payload_drops_a_sanad_removed_in_tahesab():
    user = SimpleNamespace(
        user_code="1002",
        tahesab_asnad_json='[{"id":"99","doc_type":"خرید طلا"}]',
        tahesab_asnad_at=None,
        tahesab_gold_balance=None,
        tahesab_cash_balance=None,
        tahesab_balance_at=None,
        tahesab_moshtari_id=1002,
    )
    db = MagicMock()
    payload = {
        "17": {
            "ID": 17,
            "Factor_Code": "ga1",
            "NO": "فروش طلا",
            "Vazn": 2,
            "TahesabVazni": 2,
            "TahesabMali": 0,
        }
    }
    assert tahesab.apply_asnad_payload(db, user, payload) == 1
    rows = json.loads(user.tahesab_asnad_json)
    assert [row["id"] for row in rows] == ["17"]

    kept = user.tahesab_asnad_json
    assert tahesab.apply_asnad_payload(db, user, {"ERROR": "bridge down"}) == 0
    assert user.tahesab_asnad_json == kept

    assert tahesab.apply_asnad_payload(db, user, {}) == 0
    assert json.loads(user.tahesab_asnad_json) == []


def test_mark_orders_missing_from_asnad_drops_a_deleted_app_order():
    from app.models_db import OrderStatusEnum

    class _Query:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return list(self.rows)

    class _DB:
        def __init__(self, orders, txns):
            self.orders = orders
            self.txns = txns
            self.added = []

        def query(self, model):
            name = getattr(model, "__name__", "")
            if name == "Order":
                return _Query(self.orders)
            return _Query(self.txns)

        def add(self, obj):
            self.added.append(obj)

    order = SimpleNamespace(
        id="abcd1234-0000-0000-0000-000000000001",
        user_id="u1",
        status=OrderStatusEnum.accepted,
        tahesab_factor_code="GAKEEP",
        tahesab_sync_needed=False,
        tahesab_removed_at=None,
        updated_at=datetime.utcnow() - timedelta(minutes=5),
    )
    original = SimpleNamespace(
        reason="order_accepted",
        gold_change=2.0,
        cash_change=-1000.0,
        note="accept",
        goldbridge_item_id=None,
        related_order_id=order.id,
    )
    user = SimpleNamespace(id="u1", user_code="1002")
    db = _DB([order], [original])
    rows = [{"id": "9", "factor_code": "OTHER"}]
    n = tahesab.mark_orders_missing_from_asnad(
        db, user, rows, asnad_at=datetime.utcnow()
    )
    assert n == 1
    assert order.tahesab_removed_at is not None
    reversal = next(obj for obj in db.added if getattr(obj, "note", "").startswith("حذف سند"))
    assert reversal.gold_change == -2.0
    assert reversal.cash_change == 1000.0

    fresh = SimpleNamespace(
        id="abcd1234-0000-0000-0000-000000000002",
        user_id="u1",
        status=OrderStatusEnum.accepted,
        tahesab_factor_code="GANEW",
        tahesab_sync_needed=False,
        tahesab_removed_at=None,
        updated_at=datetime.utcnow(),
    )
    db2 = _DB([fresh], [])
    assert (
        tahesab.mark_orders_missing_from_asnad(
            db2, user, [], asnad_at=datetime.utcnow()
        )
        == 0
    )
    assert fresh.tahesab_removed_at is None

    # A pull started after the سند was saved drops it without the 90s wait.
    quick = SimpleNamespace(
        id="abcd1234-0000-0000-0000-000000000003",
        user_id="u1",
        status=OrderStatusEnum.accepted,
        tahesab_factor_code="GAQUICK",
        tahesab_sync_needed=False,
        tahesab_removed_at=None,
        updated_at=datetime(2026, 12, 12, 12, 0, 0),
    )
    db3 = _DB([quick], [original])
    assert (
        tahesab.mark_orders_missing_from_asnad(
            db3,
            user,
            [{"id": "1", "factor_code": "OTHER"}],
            asnad_at=datetime(2026, 12, 12, 12, 0, 3),
            requested_at=datetime(2026, 12, 12, 12, 0, 2),
        )
        == 1
    )
    assert quick.tahesab_removed_at is not None

    assert tahesab.order_present_in_asnad(order, [{"id": "1", "factor_code": "GAKEEP"}])


def test_parse_asnad_rows_unwraps_list_envelope():
    payload = [
        {
            "23": {
                "ID": 23,
                "Factor_Code": "x23",
                "NO": "ورود متفرقه",
                "ZamanSabt": "1405/07/14 17:46:45",
                "Vazn": 24.33,
                "TahesabVazni": 2,
                "TahesabMali": 0,
                "User": "مدير",
            }
        }
    ]
    rows = tahesab.parse_asnad_rows(payload)
    assert len(rows) == 1
    assert rows[0]["doc_type"] == "ورود متفرقه"


@patch("app.services.tahesab.is_configured", return_value=True)
@patch("app.services.tahesab.enqueue_method", return_value="job-asnad")
@patch("app.services.tahesab.asnad_job_pending", return_value=False)
@patch("app.services.tahesab.release_stale_asnad_jobs", return_value=0)
def test_request_asnad_soft_skips_fresh_cache(mock_release, mock_pending, mock_enq, mock_cfg):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1002,
        tahesab_asnad_at=datetime.utcnow(),
        tahesab_asnad_json='[{"id":"1","doc_type":"ورود متفرقه"}]',
    )
    assert tahesab.request_asnad_refresh(MagicMock(), user, force=False) is False
    mock_enq.assert_not_called()


@patch("app.services.tahesab.is_configured", return_value=True)
@patch("app.services.tahesab.enqueue_method", return_value="job-asnad")
@patch("app.services.tahesab.asnad_job_pending", return_value=False)
@patch("app.services.tahesab.release_stale_asnad_jobs", return_value=0)
def test_request_asnad_soft_queues_when_empty(mock_release, mock_pending, mock_enq, mock_cfg):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1002,
        tahesab_asnad_at=datetime.utcnow(),
        tahesab_asnad_json="[]",
    )
    assert tahesab.request_asnad_refresh(MagicMock(), user, force=False) is True
    mock_enq.assert_called_once()
    args = mock_enq.call_args
    params = args[0][2]
    assert params[0] == -1
    assert params[1] == 1002
    assert params[2] == "1400-01-01"
    assert params[4] == ""
    assert params[5] == 0


@patch("app.services.tahesab.is_configured", return_value=True)
@patch("app.services.tahesab.enqueue_method", return_value="job-asnad")
@patch("app.services.tahesab.asnad_job_pending", return_value=True)
@patch("app.services.tahesab.release_stale_asnad_jobs", return_value=0)
def test_request_asnad_dedupes_inflight(mock_release, mock_pending, mock_enq, mock_cfg):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1002,
        tahesab_asnad_at=None,
        tahesab_asnad_json=None,
    )
    assert tahesab.request_asnad_refresh(MagicMock(), user, force=True) is True
    mock_enq.assert_not_called()


@patch("app.services.tahesab.is_configured", return_value=True)
@patch("app.services.tahesab.enqueue_method", return_value="job-asnad")
@patch("app.services.tahesab.asnad_job_pending", return_value=False)
@patch("app.services.tahesab.release_stale_asnad_jobs", return_value=0)
def test_request_asnad_force_queues_even_if_fresh(mock_release, mock_pending, mock_enq, mock_cfg):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1002,
        tahesab_asnad_at=datetime.utcnow(),
        tahesab_asnad_json='[{"id":"1","doc_type":"ورود متفرقه"}]',
    )
    assert tahesab.request_asnad_refresh(MagicMock(), user, force=True) is True
    mock_enq.assert_called_once()


@patch("app.services.tahesab.is_configured", return_value=True)
@patch("app.services.tahesab.enqueue_method", return_value="job-asnad")
@patch("app.services.tahesab.asnad_job_pending", return_value=False)
@patch("app.services.tahesab.release_stale_asnad_jobs", return_value=0)
def test_request_asnad_view_stale_shorter_max_age(mock_release, mock_pending, mock_enq, mock_cfg):
    user = SimpleNamespace(
        id="u1",
        tahesab_moshtari_id=1002,
        tahesab_asnad_at=datetime.utcnow() - timedelta(minutes=3),
        tahesab_asnad_json='[{"id":"1","doc_type":"طلب"}]',
    )
    # Default 15m stale → skip
    assert tahesab.request_asnad_refresh(MagicMock(), user, force=False) is False
    # View stale 2m → queue so latest جزئیات اسناد appear
    assert (
        tahesab.request_asnad_refresh(
            MagicMock(), user, force=False, max_age=tahesab.ASNAD_VIEW_STALE_SECONDS
        )
        is True
    )
    mock_enq.assert_called_once()


def test_books_reset_at_parses_iso():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        value="2026-10-06T13:43:43.478599"
    )
    assert tahesab.books_reset_at(db) == datetime(2026, 10, 6, 13, 43, 43, 478599)


def test_filter_since_books_reset_hides_older_rows():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        value="2026-10-06T13:43:43"
    )
    query = MagicMock()
    filtered = MagicMock()
    query.filter.return_value = filtered

    class _Col:
        def __gt__(self, other):
            self.other = other
            return True

    column = _Col()
    assert tahesab.filter_since_books_reset(db, query, column) is filtered
    query.filter.assert_called_once()
    assert column.other == datetime(2026, 10, 6, 13, 43, 43)


def test_filter_since_books_reset_noop_without_cutoff():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    query = MagicMock()
    assert tahesab.filter_since_books_reset(db, query, object()) is query
    query.filter.assert_not_called()


def test_apply_mande_does_not_create_app_users():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    n = tahesab.apply_mande_rows(db, [{"code": 9999, "vazni": 3.0, "mali": 1000}])
    assert n == 0
    db.add.assert_not_called()


def test_moshtari_codes_from_numbered_payload():
    codes = tahesab._moshtari_codes_from_payload(
        {"1": {"Code": 88, "Name": "x", "Tel": "0912"}}
    )
    assert codes == [88]



def test_parse_gorooh_and_moshtari_detail_rows():
    groups = tahesab.parse_gorooh_rows(
        [{"Name": "آبشده فروشان", "GID": 21}, {"Name": "اپلیکیشن", "GID": 14}]
    )
    assert groups[0]["gid"] == 21
    assert groups[0]["name"] == "آبشده فروشان"

    rows = tahesab.parse_moshtari_detail_rows(
        {
            "1": {
                "Code": 55,
                "Name": "فرشاد گلد",
                "GID": "21",
                "GoroupName": "آبشده فروشان",
                "Tel": "09120000000",
            },
            "2": {
                "Code": 56,
                "Name": "منیری",
                "GID": "21",
                "GoroupName": "آبشده فروشان",
                "Tel": "",
            },
        }
    )
    assert len(rows) == 2
    assert rows[0]["name"] == "فرشاد گلد"
    assert rows[0]["gid"] == 21


@patch("app.services.tahesab.call_method_direct")
def test_list_moshtari_in_group_filters_abshode_sellers(mock_direct):
    tahesab.settings.TAHESAB_ABSHODE_SELLERS_GROUP = "آبشده فروشان"

    def _side_effect(method, params):
        if method == "DoListGorooh":
            return [{"Name": "آبشده فروشان", "GID": 21}]
        if method == "GetMandeHesabByGID":
            return {"MandeHesab": [{"Code": "55"}, {"Code": "56"}]}
        if method == "DoListMoshtari":
            if params == [1, 50000]:
                return {
                    "1": {
                        "Code": 55,
                        "Name": "فرشاد گلد",
                        "GID": 21,
                        "GoroupName": "آبشده فروشان",
                        "Tel": "0912",
                    },
                    "2": {
                        "Code": 56,
                        "Name": "منیری",
                        "GID": 21,
                        "GoroupName": "آبشده فروشان",
                    },
                    "3": {
                        "Code": 1002,
                        "Name": "ساسی",
                        "GID": 14,
                        "GoroupName": "اپلیکیشن",
                    },
                }
            return {}
        return {}

    mock_direct.side_effect = _side_effect
    sellers = tahesab.list_moshtari_in_group()
    codes = {s["code"] for s in sellers}
    assert codes == {55, 56}
    names = {s["name"] for s in sellers}
    assert "فرشاد گلد" in names
    assert "منیری" in names


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
def test_sync_hedge_to_tahesab_buy_from_dealer(mock_sanad):
    from app.gold_conversion import mesghal17_to_gram18
    from app.models_db import ExpertHedgeSideEnum

    mock_sanad.return_value = "GHFACTOR00000000001"
    dealer = SimpleNamespace(id="d1", name="فرشاد گلد", tahesab_moshtari_id=55)
    hedge = SimpleNamespace(
        id="ffffffff-bbbb-cccc-dddd-eeeeeeeeeeee",
        dealer=dealer,
        dealer_id="d1",
        side=ExpertHedgeSideEnum.buy_from_dealer,
        weight_gram18=5.0,
        price_mesghal17=30_150_000,
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        tahesab_factor_code=None,
        tahesab_sync_needed=False,
    )
    db = MagicMock()
    code = tahesab.sync_hedge_to_tahesab(db, hedge)
    assert code == "GHFACTOR00000000001"
    kwargs = mock_sanad.call_args.kwargs
    assert kwargs["moshtari_code"] == 55
    assert kwargs["buy_or_sale"] == 0  # shop buys FROM فرشاد
    assert kwargs["vazn"] == 5.0
    assert kwargs["ayar"] == 750.0
    assert "پوشش تهران" in kwargs["sharh"]
    assert "فرشاد گلد" in kwargs["sharh"]
    assert "5" in kwargs["sharh"]
    assert kwargs["ref_type"] == "hedge"
    assert kwargs["mazaneh"] == 30_150_000 * 10
    expected_mablagh = 5.0 * mesghal17_to_gram18(30_150_000) * 10
    assert kwargs["mablagh_kol"] == expected_mablagh
    assert hedge.tahesab_sync_needed is True


@patch("app.services.tahesab.create_sanad_buy_sale_gold")
def test_sync_hedge_to_tahesab_sell_to_dealer(mock_sanad):
    from app.models_db import ExpertHedgeSideEnum

    mock_sanad.return_value = "GHFACTOR00000000002"
    dealer = SimpleNamespace(id="d2", name="منیری", tahesab_moshtari_id=56)
    hedge = SimpleNamespace(
        id="aaaaaaaa-bbbb-cccc-dddd-ffffffffffff",
        dealer=dealer,
        dealer_id="d2",
        side=ExpertHedgeSideEnum.sell_to_dealer,
        weight_gram18=2.0,
        price_mesghal17=29_000_000,
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        tahesab_factor_code=None,
        tahesab_sync_needed=False,
    )
    db = MagicMock()
    tahesab.sync_hedge_to_tahesab(db, hedge)
    kwargs = mock_sanad.call_args.kwargs
    assert kwargs["buy_or_sale"] == 1
    assert kwargs["moshtari_code"] == 56


def test_apply_bridge_result_sets_hedge_factor():
    hedge = SimpleNamespace(id="h1", tahesab_factor_code=None, tahesab_sync_needed=True)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = hedge
    job = SimpleNamespace(ref_type="hedge", ref_id="h1", method="DoNewSanadBuySaleGOLD")
    tahesab.apply_bridge_result(db, job, {"OK": "GHOK1"})
    assert hedge.tahesab_factor_code == "GHOK1"
    assert hedge.tahesab_sync_needed is False


@patch("app.services.tahesab.create_sanad_buy_sale_gold", return_value="GHFACTOR00000000009")
def test_sync_hedge_stores_factor_code_early(mock_sanad):
    from app.models_db import ExpertHedgeSideEnum

    dealer = SimpleNamespace(id="d1", name="فرشاد", tahesab_moshtari_id=55)
    hedge = SimpleNamespace(
        id="h-early",
        dealer=dealer,
        dealer_id="d1",
        side=ExpertHedgeSideEnum.buy_from_dealer,
        weight_gram18=1.0,
        price_mesghal17=30_000_000,
        created_at=datetime(2025, 10, 5, 12, 0, 0),
        tahesab_factor_code=None,
        tahesab_sync_needed=False,
    )
    db = MagicMock()
    code = tahesab.sync_hedge_to_tahesab(db, hedge)
    assert code == "GHFACTOR00000000009"
    assert hedge.tahesab_factor_code == "GHFACTOR00000000009"


@patch("app.services.tahesab.delete_sanad", return_value="GHOK1")
def test_void_hedge_cancels_pending_and_deletes(mock_delete):
    pending = SimpleNamespace(
        ref_type="hedge",
        ref_id="h-void",
        method="DoNewSanadBuySaleGOLD",
        status="pending",
        last_error=None,
        updated_at=None,
        result_json=None,
        params_json="[]",
        created_at=datetime(2025, 10, 5, 12, 0, 0),
    )

    class _Q:
        def filter(self, *a, **k):
            return self

        def order_by(self, *a, **k):
            return self

        def all(self):
            return [pending]

    db = MagicMock()
    db.query.return_value = _Q()
    hedge = SimpleNamespace(id="h-void", tahesab_factor_code="GHOK1")
    out = tahesab.void_hedge_in_tahesab(db, hedge)
    assert out["cancelled_jobs"] == 1
    assert pending.status == "cancelled"
    assert out["delete_queued"] is True
    assert mock_delete.call_args_list[0].args[:2] == (db, "GHOK1")
    assert mock_delete.call_args_list[0].kwargs.get("ref_id") == "h-void"


@patch("app.services.tahesab.delete_sanad", return_value="ghfromack")
def test_void_hedge_resolves_factor_from_outbox_when_row_blank(mock_delete):
    done = SimpleNamespace(
        ref_type="hedge",
        ref_id="h-blank",
        method="DoNewSanadBuySaleGOLD",
        status="done",
        last_error=None,
        updated_at=None,
        result_json='{"OK":"ghfromack","Factor_Code":"ghfromack"}',
        params_json='[1,55,"GHPLACEHOLDER00000001"]',
        created_at=datetime(2025, 10, 5, 12, 0, 0),
    )

    calls = {"n": 0}

    class _Q2:
        def filter(self, *a, **k):
            return self

        def order_by(self, *a, **k):
            return self

        def all(self):
            calls["n"] += 1
            # 1st = cancel pending (empty), later = resolve factor (done job)
            return [] if calls["n"] == 1 else [done]

    db = MagicMock()
    db.query.return_value = _Q2()
    hedge = SimpleNamespace(id="h-blank", tahesab_factor_code=None)
    out = tahesab.void_hedge_in_tahesab(db, hedge)
    assert out["factor_code"] == "ghfromack"
    assert out["delete_queued"] is True
    assert mock_delete.call_args_list[0].args[:2] == (db, "ghfromack")


@patch("app.services.tahesab.delete_sanad", return_value="GHfallback")
def test_void_hedge_falls_back_to_deterministic_factor(mock_delete):
    class _Q:
        def filter(self, *a, **k):
            return self

        def order_by(self, *a, **k):
            return self

        def all(self):
            return []

    db = MagicMock()
    db.query.return_value = _Q()
    hid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    hedge = SimpleNamespace(id=hid, tahesab_factor_code=None)
    out = tahesab.void_hedge_in_tahesab(db, hedge)
    expected = tahesab._factor_code_for_hedge(hid)
    assert out["factor_code"] == expected
    assert mock_delete.call_args_list[0].args[:2] == (db, expected)


def test_factor_code_variants_include_gh_and_lower():
    variants = tahesab._factor_code_variants("ghabc000000000000001")
    assert "ghabc000000000000001" in variants
    assert "GHABC000000000000001".replace("ABC", "abc") in variants
    assert "GHabc000000000000001" in variants


@patch("app.services.tahesab.call_method")
def test_delete_sanad_queues_dodeletesanad(mock_call):
    mock_call.return_value = {"queued": True, "id": "ob1"}
    db = MagicMock()
    code = tahesab.delete_sanad(db, "GHFACTORX", ref_id="h1")
    assert code == "GHFACTORX"
    mock_call.assert_called_once_with(
        "DoDeleteSanad",
        ["GHFACTORX"],
        db=db,
        ref_type="hedge-delete",
        ref_id="h1",
    )


@patch("app.services.tahesab.delete_sanad")
def test_apply_bridge_result_voids_orphan_hedge_create(mock_delete):
    """If hedge row was deleted before create ack, queue DoDeleteSanad."""
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    job = SimpleNamespace(ref_type="hedge", ref_id="gone-h", method="DoNewSanadBuySaleGOLD")
    tahesab.apply_bridge_result(db, job, {"OK": "GHORPHAN1"})
    mock_delete.assert_called_once_with(db, "GHORPHAN1", ref_id="gone-h")


@patch("app.services.tahesab.call_method_direct")
def test_process_outbox_missing_delete_is_success(mock_direct):
    mock_direct.return_value = {"ERROR": "سند پیدا نشد"}
    job = SimpleNamespace(
        id="j-del",
        method="DoDeleteSanad",
        params_json='["GHMISSING"]',
        status="pending",
        attempts=0,
        last_error=None,
        result_json=None,
        ref_type="hedge-delete",
        ref_id="h1",
    )
    db = MagicMock()
    with patch("app.services.tahesab.apply_bridge_result") as apply:
        status = tahesab.process_outbox_job(db, job)
    assert status == "done"
    apply.assert_called_once()
    assert job.status == "done"


def test_sellers_from_moshtari_payload_filters_group():
    payload = {
        "1": {
            "Code": 55,
            "Name": "فرشاد گلد",
            "GID": 21,
            "GoroupName": "آبشده فروشان",
            "Tel": "0912",
        },
        "2": {
            "Code": 1002,
            "Name": "ساسی",
            "GID": 14,
            "GoroupName": "اپلیکیشن",
        },
    }
    sellers = tahesab.sellers_from_moshtari_payload(payload)
    assert len(sellers) == 1
    assert sellers[0]["code"] == 55
    assert sellers[0]["name"] == "فرشاد گلد"


def test_seller_list_is_every_member_of_abshode_forosh():
    tahesab.settings.TAHESAB_ABSHODE_SELLERS_GROUP = "آبشده فروش"
    payload = {
        "1": {"Code": 15, "Name": "فرشاد", "GID": 8, "GoroupName": "آبشده فروش"},
        "2": {"Code": 16, "Name": "منیری", "GID": 8, "GoroupName": "آبشده فروشان"},
        "3": {"Code": 17, "Name": "دیگر", "GID": 1, "GoroupName": "صندوق"},
        "4": {"Code": 18, "Name": "همکار", "GID": 8, "GoroupName": "آبشده\u200cفروش"},
    }
    sellers = tahesab.sellers_from_moshtari_payload(payload)
    assert {row["code"] for row in sellers} == {15, 18}
    assert all(row["group_name"] for row in sellers)


@patch("app.services.tahesab.enqueue_method", return_value="outbox-groups")
def test_customer_group_refresh_queues_the_full_list(mock_enqueue):
    tahesab.settings.TAHESAB_MODE = "bridge"
    tahesab.settings.TAHESAB_ENABLED = True
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []
    db.query.return_value.filter.return_value.first.return_value = None
    tahesab.refresh_customer_groups(db)
    mock_enqueue.assert_called_once()
    assert mock_enqueue.call_args[0][1] == "DoListMoshtari"
    assert mock_enqueue.call_args[0][2] == [1, 50000]
    assert mock_enqueue.call_args.kwargs["ref_type"] == "customer-groups"
    db.commit.assert_called()


@patch("app.services.tahesab.apply_customer_groups", return_value=2)
def test_customer_groups_ack_applies_and_drops_older_lists(mock_apply):
    job = SimpleNamespace(method="DoListMoshtari", ref_type="customer-groups", ref_id="groups", id="new")
    older = SimpleNamespace(id="old")
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [older]
    tahesab.apply_bridge_result(db, job, {"DoListMoshtari": [{"Code": 1, "GoroupName": "همکار"}]})
    mock_apply.assert_called_once()
    db.delete.assert_called_once_with(older)
    db.commit.assert_called()


@patch("app.services.tahesab.enqueue_method", return_value="outbox-1")
def test_sync_abshode_sellers_bridge_queues(mock_enqueue):
    tahesab.settings.TAHESAB_MODE = "bridge"
    db = MagicMock()
    # No pending job
    db.query.return_value.filter.return_value.first.return_value = None
    out = tahesab.sync_abshode_sellers_from_tahesab(db, force=True)
    assert out["ok"] is True
    assert out["pending_refresh"] is True
    assert out["reason"] == "queued"
    mock_enqueue.assert_called_once()
    assert mock_enqueue.call_args[0][1] == "DoListMoshtari"
    assert mock_enqueue.call_args.kwargs["ref_type"] == "abshode-sellers"


def test_upsert_abshode_sellers_deactivates_manual_dealers():
    """App-only dealers (no tahesab code) are turned off when Tahesab list syncs."""
    from app.models_db import TehranDealer

    manual = SimpleNamespace(
        name="دستی قدیمی",
        tahesab_moshtari_id=None,
        is_active=True,
        phone=None,
        notes=None,
        tahesab_synced_at=None,
    )
    linked = SimpleNamespace(
        name="فرشاد گلد",
        tahesab_moshtari_id=55,
        is_active=True,
        phone="0912",
        notes=None,
        tahesab_synced_at=None,
    )
    stale_linked = SimpleNamespace(
        name="قدیمی ته‌حساب",
        tahesab_moshtari_id=99,
        is_active=True,
        phone=None,
        notes=None,
        tahesab_synced_at=None,
    )

    added = []

    class _Q:
        def __init__(self, rows):
            self._rows = rows

        def filter(self, *args, **kwargs):
            return self

        def first(self):
            return self._rows[0] if self._rows else None

        def all(self):
            return list(self._rows)

    def query(model):
        assert model is TehranDealer
        # Sequence of queries inside upsert + deactivate_manual:
        # 1) by tahesab_moshtari_id == 55 → linked
        # 2) linked dealers with code
        # 3) manuals with null code
        # We use a call counter.
        n = query.calls
        query.calls += 1
        if n == 0:
            return _Q([linked])  # match by code
        if n == 1:
            return _Q([linked, stale_linked])  # all linked
        if n == 2:
            return _Q([manual])  # manuals active
        return _Q([])

    query.calls = 0
    db = MagicMock()
    db.query.side_effect = query
    db.add.side_effect = lambda r: added.append(r)

    out = tahesab.upsert_abshode_sellers(
        db,
        [{"code": 55, "name": "فرشاد گلد", "tel": "0912", "gid": 21}],
    )
    assert out["ok"] is True
    assert linked.is_active is True
    assert linked.tahesab_moshtari_id == 55
    assert stale_linked.is_active is False
    assert manual.is_active is False
    assert out["deactivated"] >= 2
    db.commit.assert_called()


def test_deactivate_manual_abshode_sellers_alone():
    from app.models_db import TehranDealer

    manual = SimpleNamespace(tahesab_moshtari_id=None, is_active=True)
    db = MagicMock()

    class _Q:
        def filter(self, *a, **k):
            return self

        def all(self):
            return [manual]

    db.query.return_value = _Q()
    n = tahesab.deactivate_manual_abshode_sellers(db)
    assert n == 1
    assert manual.is_active is False
    db.commit.assert_called_once()
