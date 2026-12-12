"""Expert-desk bot: net buys against sells, hold a moved quote, never hedge Tehran."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import expert_bot


def _row(oid, side, weight, price_status="ok"):
    return {"id": oid, "side": side, "weight": weight, "price_status": price_status}


def test_example_nets_50g_buy_against_43g_of_sells():
    plan = expert_bot.plan_tick(
        [
            _row("b1", "buy", 50),
            _row("s1", "sell", 20),
            _row("s2", "sell", 15),
            _row("s3", "sell", 8),
        ]
    )
    assert plan["skipped_reason"] is None
    assert {r["id"] for r in plan["accept"]} == {"b1", "s1", "s2", "s3"}
    assert plan["held"] == []
    weight, direction = expert_bot.net_overlap(50, 43)
    assert direction == "buy_from_tehran"
    assert abs(weight - 7) < 1e-9
    text = expert_bot.build_message(
        accepted=plan["accept"],
        held=[],
        skipped_reason=None,
        overlap_weight=weight,
        overlap_direction=direction,
        matched=43,
    )
    assert "۵۰" in text
    assert "۴۳" in text
    assert "۷" in text
    assert "خرید از آبشده تهران" in text
    assert "دستی" in text


def test_price_change_is_left_for_a_person_and_drops_out_of_the_net():
    plan = expert_bot.plan_tick(
        [
            _row("b1", "buy", 50),
            _row("s1", "sell", 20),
            _row("s2", "sell", 15),
            _row("s3", "sell", 8, "changed"),
        ]
    )
    assert {r["id"] for r in plan["accept"]} == {"b1", "s1", "s2"}
    assert [r["id"] for r in plan["held"]] == ["s3"]
    weight, direction = expert_bot.net_overlap(50, 35)
    assert direction == "buy_from_tehran"
    assert abs(weight - 15) < 1e-9
    text = expert_bot.build_message(
        accepted=plan["accept"],
        held=plan["held"],
        skipped_reason=None,
        overlap_weight=weight,
        overlap_direction=direction,
        matched=35,
    )
    assert "کنار گذاشته" in text


def test_unknown_quote_is_held():
    plan = expert_bot.plan_tick(
        [
            _row("b1", "buy", 10),
            _row("s1", "sell", 10, "unknown"),
        ]
    )
    assert plan["accept"] == []
    assert plan["skipped_reason"] == "one_side"
    assert plan["held"][0]["id"] == "s1"


def test_one_side_does_not_accept():
    plan = expert_bot.plan_tick([_row("b1", "buy", 50), _row("b2", "buy", 12)])
    assert plan["accept"] == []
    assert plan["skipped_reason"] == "one_side"
    text = expert_bot.build_message(
        accepted=[],
        held=[],
        skipped_reason="one_side",
        overlap_weight=0,
        overlap_direction="balanced",
        matched=0,
    )
    assert "تایید نمی‌کند" in text


def test_customer_buy_is_taken_from_an_open_tehran_sale():
    plan = expert_bot.plan_tick(
        [_row("b1", "buy", 10)],
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert plan["from_tehran"] is True
    assert [r["id"] for r in plan["accept"]] == ["b1"]
    text = expert_bot.build_message(
        accepted=plan["accept"],
        held=[],
        skipped_reason=None,
        overlap_weight=5,
        overlap_direction="sell_to_tehran",
        matched=10,
        from_tehran=True,
    )
    assert "از مانده باز تهران کم شد" in text
    assert "فروش به آبشده تهران" in text


def test_buy_larger_than_the_tehran_sale_stays_pending():
    plan = expert_bot.plan_tick(
        [_row("b1", "buy", 20)],
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert plan["accept"] == []
    assert plan["skipped_reason"] == "larger_than_tehran"


def test_two_buys_fill_the_tehran_sale_until_it_is_used_up():
    plan = expert_bot.plan_tick(
        [_row("b1", "buy", 10), _row("b2", "buy", 8)],
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert [r["id"] for r in plan["accept"]] == ["b1"]


def test_customer_sell_is_taken_from_an_open_tehran_purchase():
    plan = expert_bot.plan_tick(
        [_row("s1", "sell", 10)],
        tehran_weight=15,
        tehran_direction="buy_from_tehran",
    )
    assert [r["id"] for r in plan["accept"]] == ["s1"]
    assert plan["from_tehran"] is True


def test_same_direction_order_does_not_increase_the_tehran_overlap():
    plan = expert_bot.plan_tick(
        [_row("s1", "sell", 10)],
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert plan["accept"] == []
    assert plan["skipped_reason"] == "one_side"


def test_moved_quote_is_not_taken_from_tehran():
    plan = expert_bot.plan_tick(
        [_row("b1", "buy", 10, "changed")],
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert plan["accept"] == []
    assert [r["id"] for r in plan["held"]] == ["b1"]


def test_sell_surplus_is_a_tehran_sale():
    weight, direction = expert_bot.net_overlap(10, 18)
    assert direction == "sell_to_tehran"
    assert abs(weight - 8) < 1e-9


def test_moved_live_quote_is_changed_status():
    order = SimpleNamespace(mesghal17_raw_price_at_submit=100_000_000)
    with patch.object(expert_bot, "_live_raw_price", return_value=100_000_500):
        status, live = expert_bot._price_status(None, order)
    assert status == "changed"
    assert live == 100_000_500


def test_bot_flag_does_not_keep_an_order_after_the_countdown():
    from datetime import datetime, timedelta
    from app.models_db import OrderStatusEnum
    from app.services.orders import is_active_pending

    order = SimpleNamespace(
        status=OrderStatusEnum.pending,
        bot_include=True,
        pending_deadline_at=datetime.utcnow() - timedelta(seconds=5),
    )
    assert is_active_pending(order) is False


def test_known_buy_and_sell_spread_is_the_same_quote():
    """طاها buys at 111,040,000 and ساسی sells at 110,870,000.

    The 170,000 between those customer prices is the commission on top of
    the raw buy and sell. Each side is still the locked quote, so both
    join the net. محمد buying at the same buy price joins too. The grams
    that do not cancel stay as پوشش تهران.
    """
    buy = SimpleNamespace(
        mesghal17_raw_price_at_submit=111_020_000,
        mesghal17_price_at_submit=111_040_000,
    )
    sell = SimpleNamespace(
        mesghal17_raw_price_at_submit=110_900_000,
        mesghal17_price_at_submit=110_870_000,
    )

    def live(_db, order):
        if order is buy:
            return 111_040_000
        return 110_870_000

    with patch.object(expert_bot, "_live_raw_price", side_effect=live):
        assert expert_bot._price_status(None, buy)[0] == "ok"
        assert expert_bot._price_status(None, sell)[0] == "ok"

    plan = expert_bot.plan_tick(
        [
            _row("taha", "buy", 26),
            _row("sasi", "sell", 10),
            _row("mohammad", "buy", 8),
        ]
    )
    assert {r["id"] for r in plan["accept"]} == {"taha", "sasi", "mohammad"}
    assert plan["held"] == []
    weight, direction = expert_bot.net_overlap(34, 10)
    assert direction == "buy_from_tehran"
    assert abs(weight - 24) < 1e-9
    text = expert_bot.build_message(
        accepted=plan["accept"],
        held=[],
        skipped_reason=None,
        overlap_weight=weight,
        overlap_direction=direction,
        matched=10,
    )
    assert "پوشش" in text or "همپوشانی" in text
    assert "دستی" in text


def test_quote_move_past_the_commission_stays_for_a_person():
    order = SimpleNamespace(
        mesghal17_raw_price_at_submit=111_020_000,
        mesghal17_price_at_submit=111_040_000,
        bot_include=True,
    )
    with patch.object(expert_bot, "_live_raw_price", return_value=111_200_000):
        status, live = expert_bot._price_status(None, order)
    assert status == "changed"
    assert live == 111_200_000


def test_same_live_quote_is_ok():
    order = SimpleNamespace(mesghal17_raw_price_at_submit=100_000_000.4)
    with patch.object(expert_bot, "_live_raw_price", return_value=100_000_000.2):
        status, _live = expert_bot._price_status(None, order)
    assert status == "ok"


def test_disabled_bot_does_not_decide():
    db = object()
    with (
        patch.object(expert_bot, "is_enabled", return_value=False),
        patch.object(expert_bot, "public_state", return_value={"enabled": False}) as state,
        patch.object(expert_bot, "decide_order") as decide,
    ):
        out = expert_bot.run_once(db)
    assert out == {"enabled": False}
    state.assert_called_once_with(db)
    decide.assert_not_called()
