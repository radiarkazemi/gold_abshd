"""Expert-desk bot: net buys against sells, hold a moved quote, never hedge Tehran."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import expert_bot


def _row(oid, side, weight, price_status="ok", quote=100_000_000, kind="abshode"):
    return {
        "id": oid,
        "side": side,
        "weight": weight,
        "price_status": price_status,
        "quote": quote,
        "kind": kind,
    }


def test_abshode_sell_fills_the_buyer_before_motaferaghe():
    """Same مظنه: آبشده covers the buyer. متفرقه waits when it is not needed."""
    plan = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 10, quote=110_750_000),
            _row("abshode", "sell", 10, quote=110_630_000),
            _row("scrap", "sell", 10, quote=110_750_000, kind="motaferaghe"),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"buyer", "abshode"}
    assert [r["id"] for r in plan["waiting"]] == ["scrap"]


def test_larger_buyer_takes_abshode_then_motaferaghe():
    plan = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 20, quote=110_750_000),
            _row("abshode", "sell", 10, quote=110_630_000),
            _row("scrap", "sell", 10, quote=110_750_000, kind="motaferaghe"),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"buyer", "abshode", "scrap"}
    text = expert_bot.build_message(
        accepted=plan["accept"],
        held=[],
        skipped_reason=None,
        overlap_weight=0,
        overlap_direction="balanced",
        matched=20,
    )
    assert "آبشده" in text
    assert "متفرقه" in text


def test_same_price_line_beats_a_different_price_remain():
    """A leftover آبشده buy at another مظنه does not jump the in-line order."""
    plan = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_630_000),
            _row("inline_buy", "buy", 10, quote=110_750_000),
        ],
        spread=120_000,
        remains=[
            {"side": "buy", "kind": "abshode", "weight": 18, "quote": 111_000_000},
        ],
    )
    assert {r["id"] for r in plan["accept"]} == {"seller", "inline_buy"}


def test_same_price_remain_is_used_before_the_line():
    plan = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_630_000),
            _row("inline_buy", "buy", 10, quote=110_750_000),
        ],
        spread=120_000,
        remains=[
            {"side": "buy", "kind": "abshode", "weight": 10, "quote": 110_750_000},
        ],
    )
    assert [r["id"] for r in plan["accept"]] == ["seller"]
    assert [r["id"] for r in plan["waiting"]] == ["inline_buy"]


def test_motaferaghe_remain_is_used_only_after_abshode():
    covered = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_630_000),
            _row("scrap_buy", "buy", 10, quote=110_750_000, kind="motaferaghe"),
        ],
        spread=120_000,
        remains=[
            {"side": "buy", "kind": "abshode", "weight": 10, "quote": 110_750_000},
        ],
    )
    assert [r["id"] for r in covered["accept"]] == ["seller"]
    assert [r["id"] for r in covered["waiting"]] == ["scrap_buy"]

    later = expert_bot.plan_tick(
        [_row("seller", "sell", 10, quote=110_630_000)],
        spread=120_000,
        remains=[
            {"side": "buy", "kind": "motaferaghe", "weight": 10, "quote": 110_750_000},
        ],
    )
    assert [r["id"] for r in later["accept"]] == ["seller"]


def test_abshode_buy_is_filled_before_a_kartkhan_buy():
    plan = expert_bot.plan_tick(
        [
            _row("card", "buy", 10, quote=110_750_000, kind="kartkhan"),
            _row("melt", "buy", 10, quote=110_750_000),
            _row("abshode", "sell", 10, quote=110_630_000),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"melt", "abshode"}
    assert [r["id"] for r in plan["waiting"]] == ["card"]


_GAPS = {
    "abshode_abshode": 120_000,
    "abshode_motaferaghe": 120_000,
    "abshode_kartkhan": 120_000,
}


def test_gap_limits_only_the_move_against_the_shop():
    """۱۰۰٬۰۰۰ stops a worse price. A better price has no ceiling. The number itself is out."""
    gaps = {**_GAPS, "abshode_abshode": 100_000}
    # Seller locked 111,170,000 while the buy side was 111,360,000.
    down = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=111_170_000),
            _row("buyer", "buy", 10, quote=111_270_000),
        ],
        spread=190_000,
        gaps=gaps,
    )
    assert {row["id"] for row in down["accept"]} == {"seller", "buyer"}

    on_the_number = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=111_170_000),
            _row("buyer", "buy", 10, quote=111_260_000),
        ],
        spread=190_000,
        gaps=gaps,
    )
    assert on_the_number["accept"] == []

    higher = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=111_170_000),
            _row("buyer", "buy", 10, quote=111_670_000),
        ],
        spread=190_000,
        gaps=gaps,
    )
    assert {row["id"] for row in higher["accept"]} == {"seller", "buyer"}

    # Buyer locked 111,380,000 while the sell side was 111,190,000.
    up = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 10, quote=111_380_000),
            _row("seller", "sell", 10, quote=111_280_000),
        ],
        spread=190_000,
        gaps=gaps,
    )
    assert {row["id"] for row in up["accept"]} == {"buyer", "seller"}

    seller_on_the_number = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 10, quote=111_380_000),
            _row("seller", "sell", 10, quote=111_290_000),
        ],
        spread=190_000,
        gaps=gaps,
    )
    assert seller_on_the_number["accept"] == []

    cheaper = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 10, quote=111_380_000),
            _row("seller", "sell", 10, quote=111_000_000),
        ],
        spread=190_000,
        gaps=gaps,
    )
    assert {row["id"] for row in cheaper["accept"]} == {"buyer", "seller"}


def test_lower_abshode_buy_within_the_gap_is_accepted():
    """Sell 110,500,000 lines up with buy 110,670,000. A buy under the اختلاف still pairs."""
    plan = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_500_000),
            _row("buyer", "buy", 10, quote=110_560_000),
        ],
        spread=170_000,
        gaps=_GAPS,
    )
    assert {r["id"] for r in plan["accept"]} == {"seller", "buyer"}

    too_low = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_500_000),
            _row("buyer", "buy", 10, quote=110_550_000),
        ],
        spread=170_000,
        gaps=_GAPS,
    )
    assert too_low["accept"] == []


def test_higher_abshode_sell_within_the_gap_is_accepted():
    plan = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 10, quote=110_670_000),
            _row("seller", "sell", 10, quote=110_610_000),
        ],
        spread=170_000,
        gaps=_GAPS,
    )
    assert {r["id"] for r in plan["accept"]} == {"buyer", "seller"}


def test_exact_price_still_beats_a_remain_inside_the_gap():
    plan = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_500_000),
            _row("inline_buy", "buy", 10, quote=110_670_000),
        ],
        spread=170_000,
        gaps=_GAPS,
        remains=[
            {"side": "buy", "kind": "abshode", "weight": 10, "quote": 110_550_000},
        ],
    )
    assert {r["id"] for r in plan["accept"]} == {"seller", "inline_buy"}


def test_gap_applies_to_a_remain_when_no_exact_price_exists():
    plan = expert_bot.plan_tick(
        [_row("seller", "sell", 10, quote=110_500_000)],
        spread=170_000,
        gaps=_GAPS,
        remains=[
            {"side": "buy", "kind": "abshode", "weight": 10, "quote": 110_560_000},
        ],
    )
    assert [r["id"] for r in plan["accept"]] == ["seller"]


def test_gap_band_keeps_abshode_ahead_of_a_closer_motaferaghe():
    plan = expert_bot.plan_tick(
        [
            _row("seller", "sell", 10, quote=110_500_000),
            _row("melt", "buy", 10, quote=110_560_000),
            _row("scrap", "buy", 10, quote=110_620_000, kind="motaferaghe"),
        ],
        spread=170_000,
        gaps=_GAPS,
    )
    assert {r["id"] for r in plan["accept"]} == {"seller", "melt"}
    assert [r["id"] for r in plan["waiting"]] == ["scrap"]


def test_kartkhan_uses_its_own_gap_not_the_abshode_gap():
    tight = {**_GAPS, "abshode_abshode": 0, "abshode_kartkhan": 100_000}
    plan = expert_bot.plan_tick(
        [
            _row("seller", "sell", 8, quote=110_500_000),
            _row("card", "buy", 8, quote=110_580_000, kind="kartkhan"),
        ],
        spread=170_000,
        gaps=tight,
    )
    assert {r["id"] for r in plan["accept"]} == {"seller", "card"}

    closed = {**tight, "abshode_kartkhan": 0}
    waiting = expert_bot.plan_tick(
        [
            _row("seller", "sell", 8, quote=110_500_000),
            _row("card", "buy", 8, quote=110_580_000, kind="kartkhan"),
        ],
        spread=170_000,
        gaps=closed,
    )
    assert waiting["accept"] == []


def test_kartkhan_buy_takes_motaferaghe_inside_its_gap_and_leaves_the_rest():
    """A card sale uses scrap within کارتخوان به متفرقه. The extra grams stay on متفرقه."""
    gaps = {**_GAPS, "motaferaghe_kartkhan": 120_000, "abshode_abshode": 0, "abshode_kartkhan": 0}
    plan = expert_bot.plan_tick(
        [
            _row("scrap", "sell", 20, quote=110_800_000, kind="motaferaghe"),
            _row("card", "buy", 8, quote=110_700_000, kind="kartkhan"),
        ],
        spread=0,
        gaps=gaps,
    )
    assert {row["id"] for row in plan["accept"]} == {"scrap", "card"}
    assert abs(plan["covers"][0]["weight"] - 8) < 1e-9

    outside = expert_bot.plan_tick(
        [
            _row("scrap", "sell", 20, quote=110_900_000, kind="motaferaghe"),
            _row("card", "buy", 8, quote=110_700_000, kind="kartkhan"),
        ],
        spread=0,
        gaps=gaps,
    )
    assert outside["accept"] == []

    abshode_first = expert_bot.plan_tick(
        [
            _row("scrap", "sell", 20, quote=110_750_000, kind="motaferaghe"),
            _row("melt", "sell", 8, quote=110_630_000),
            _row("card", "buy", 8, quote=110_750_000, kind="kartkhan"),
        ],
        spread=120_000,
        gaps={**gaps, "abshode_kartkhan": 120_000},
    )
    assert {row["id"] for row in abshode_first["accept"]} == {"melt", "card"}
    assert [row["id"] for row in abshode_first["waiting"]] == ["scrap"]


def test_motaferaghe_sell_uses_its_own_gap():
    plan = expert_bot.plan_tick(
        [
            _row("buyer", "buy", 6, quote=110_670_000),
            _row("scrap", "sell", 6, quote=110_780_000, kind="motaferaghe"),
        ],
        spread=170_000,
        gaps={**_GAPS, "abshode_abshode": 0},
    )
    assert {r["id"] for r in plan["accept"]} == {"buyer", "scrap"}


def test_abshode_inside_the_gap_is_used_before_exact_motaferaghe():
    """10g buy takes the 5g آبشده first, then 5g of the exact متفرقه."""
    gaps = {
        "abshode_abshode": 100_000,
        "abshode_motaferaghe": 500_000,
        "abshode_kartkhan": 20_000,
    }
    rows = [
        _row("scrap", "sell", 19.733, quote=110_720_000, kind="motaferaghe"),
        _row("melt", "sell", 5, quote=110_580_000),
        _row("buyer", "buy", 10, quote=110_720_000),
    ]
    for spread in (120_000, 160_000):
        plan = expert_bot.plan_tick(rows, spread=spread, gaps=gaps)
        assert {r["id"] for r in plan["accept"]} == {"buyer", "melt", "scrap"}
        taken = [c for c in plan["covers"] if c["sell_id"] == "scrap"]
        assert len(taken) == 1
        assert abs(taken[0]["weight"] - 5) < 1e-9

    outside = expert_bot.plan_tick(
        [
            _row("scrap", "sell", 19.733, quote=110_720_000, kind="motaferaghe"),
            _row("melt", "sell", 5, quote=110_700_000),
            _row("buyer", "buy", 10, quote=110_720_000),
        ],
        spread=120_000,
        gaps=gaps,
    )
    assert {r["id"] for r in outside["accept"]} == {"buyer", "scrap"}
    assert [r["id"] for r in outside["waiting"]] == ["melt"]
    assert abs(outside["covers"][0]["weight"] - 10) < 1e-9


def test_seven_gram_buy_takes_the_three_gram_abshode_surplus_first():
    """طاها's 7g uses the 3g left from محمد's 12g, then 4g of متفرقه.

    Older orders that already net are not a remain, even at another price.
    """
    remains = expert_bot.card_surplus(
        [
            {
                "id": "old_sell",
                "side": "sell",
                "kind": "abshode",
                "weight": 100,
                "quote": 110_000_000,
                "created_at": "2026-12-12T08:00:00",
            },
            {
                "id": "old_buy",
                "side": "buy",
                "kind": "abshode",
                "weight": 100,
                "quote": 110_900_000,
                "created_at": "2026-12-12T08:01:00",
            },
            {
                "id": "mohammad",
                "side": "sell",
                "kind": "abshode",
                "weight": 12,
                "quote": 110_620_000,
                "created_at": "2026-12-12T16:03:25",
            },
            {
                "id": "taha9",
                "side": "buy",
                "kind": "abshode",
                "weight": 9,
                "quote": 110_740_000,
                "created_at": "2026-12-12T16:03:42",
            },
            {
                "id": "scrap",
                "side": "sell",
                "kind": "motaferaghe",
                "weight": 19.733,
                "quote": 110_740_000,
                "created_at": "2026-12-12T16:03:30",
            },
        ]
    )
    abshode = [row for row in remains if row["kind"] == "abshode"]
    assert len(abshode) == 1
    assert abshode[0]["id"] == "mohammad"
    assert abs(abshode[0]["weight"] - 3) < 1e-9
    plan = expert_bot.plan_tick(
        [_row("taha7", "buy", 7, quote=110_760_000)],
        spread=120_000,
        gaps={
            "abshode_abshode": 100_000,
            "abshode_motaferaghe": 500_000,
            "abshode_kartkhan": 20_000,
        },
        remains=remains,
    )
    assert [row["id"] for row in plan["accept"]] == ["taha7"]
    taken = [cover for cover in plan["covers"] if cover["sell_id"] == "scrap"]
    assert len(taken) == 1
    assert abs(taken[0]["weight"] - 4) < 1e-9


def test_ayar_rounding_dust_is_not_a_remain():
    remains = expert_bot.card_surplus(
        [
            {
                "id": "sell",
                "side": "sell",
                "kind": "abshode",
                "weight": 12.000333,
                "quote": 110_620_000,
                "created_at": "2026-12-12T16:03:25",
            },
            {
                "id": "buy",
                "side": "buy",
                "kind": "abshode",
                "weight": 12,
                "quote": 110_740_000,
                "created_at": "2026-12-12T16:03:42",
            },
        ]
    )
    assert remains == []


def test_a_hedged_book_does_not_offer_its_old_orders():
    remains = expert_bot.card_surplus(
        [
            {
                "id": "old_sell",
                "side": "sell",
                "kind": "abshode",
                "weight": 100,
                "quote": 110_680_000,
                "created_at": "2026-12-12T08:00:00",
            },
            {
                "id": "old_buy",
                "side": "buy",
                "kind": "abshode",
                "weight": 50,
                "quote": 110_680_000,
                "created_at": "2026-12-12T08:01:00",
            },
        ],
        {("abshode", "sell"): 50},
    )
    assert remains == []


def test_leftover_after_abshode_surplus_comes_from_motaferaghe():
    """A 5g buy against 1g of free آبشده takes the other 4g from متفرقه."""
    plan = expert_bot.plan_tick(
        [_row("new_buy", "buy", 5, quote=110_670_000)],
        spread=0,
        gaps={
            "abshode_abshode": 100_000,
            "abshode_motaferaghe": 500_000,
            "abshode_kartkhan": 0,
        },
        remains=[
            {"id": "old_buy", "side": "buy", "kind": "abshode", "weight": 9, "quote": 110_670_000},
            {"id": "old_sell", "side": "sell", "kind": "abshode", "weight": 10, "quote": 110_670_000},
            {"id": "scrap", "side": "sell", "kind": "motaferaghe", "weight": 39, "quote": 110_670_000},
        ],
    )
    assert [r["id"] for r in plan["accept"]] == ["new_buy"]
    taken = [c for c in plan["covers"] if c["sell_id"] == "scrap"]
    assert len(taken) == 1
    assert abs(taken[0]["weight"] - 4) < 1e-9
    assert taken[0]["buy_id"] == "new_buy"


def test_balanced_abshode_does_not_accept_a_buy_on_its_own():
    """Sells already netted by buys are not a free remain."""
    plan = expert_bot.plan_tick(
        [_row("big", "buy", 19, quote=110_680_000)],
        spread=0,
        gaps={
            "abshode_abshode": 100_000,
            "abshode_motaferaghe": 500_000,
            "abshode_kartkhan": 0,
        },
        remains=[
            {"id": "buys", "side": "buy", "kind": "abshode", "weight": 10, "quote": 110_680_000},
            {"id": "sells", "side": "sell", "kind": "abshode", "weight": 10, "quote": 110_560_000},
            {"id": "scrap", "side": "sell", "kind": "motaferaghe", "weight": 39, "quote": 111_180_000},
        ],
    )
    assert plan["accept"] == []
    assert plan["covers"] == []


def test_buy_with_no_abshode_surplus_is_covered_by_motaferaghe():
    plan = expert_bot.plan_tick(
        [_row("big", "buy", 19, quote=110_680_000)],
        spread=0,
        gaps={
            "abshode_abshode": 100_000,
            "abshode_motaferaghe": 500_000,
            "abshode_kartkhan": 0,
        },
        remains=[
            {"id": "scrap", "side": "sell", "kind": "motaferaghe", "weight": 39, "quote": 110_790_000},
        ],
    )
    assert [r["id"] for r in plan["accept"]] == ["big"]
    assert abs(plan["covers"][0]["weight"] - 19) < 1e-9
    assert plan["covers"][0]["sell_id"] == "scrap"


def test_kartkhan_buy_uses_abshode_sell_before_motaferaghe():
    plan = expert_bot.plan_tick(
        [
            _row("card", "buy", 8, quote=110_750_000, kind="kartkhan"),
            _row("abshode", "sell", 8, quote=110_630_000),
            _row("scrap", "sell", 8, quote=110_750_000, kind="motaferaghe"),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"card", "abshode"}
    assert [r["id"] for r in plan["waiting"]] == ["scrap"]


def test_motaferaghe_weight_uses_the_desk_ayar():
    from app.gold_conversion import weight_at_ayar_to_750

    assert abs(weight_at_ayar_to_750(10, 745) - 10 * 745 / 750) < 1e-9
    assert abs(weight_at_ayar_to_750(10, 740) - 10 * 740 / 750) < 1e-9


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
            _row("b1", "buy", 50, quote=111_020_000),
            _row("s1", "sell", 20, quote=110_900_000),
            _row("s2", "sell", 15, quote=110_900_000),
            _row("s3", "sell", 8, quote=110_920_000),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"b1", "s1", "s2"}
    assert [r["id"] for r in plan["waiting"]] == ["s3"]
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
        waiting=plan["waiting"],
    )
    assert "قیمت دیگر" in text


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


def test_lone_order_is_not_submitted_against_open_tehran():
    plan = expert_bot.plan_tick(
        [_row("b1", "buy", 10, quote=111_020_000)],
        spread=120_000,
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert plan["accept"] == []
    assert plan["from_tehran"] is False
    assert plan["skipped_reason"] == "one_side"
    assert [r["id"] for r in plan["waiting"]] == ["b1"]


def test_different_price_waits_for_the_reverse_side():
    """A buy at another مظنه is not submitted with a sell from the earlier price."""
    plan = expert_bot.plan_tick(
        [
            _row("taha", "buy", 26, quote=111_020_000),
            _row("sasi", "sell", 10, quote=110_900_000),
            _row("mohammad_later", "buy", 8, quote=111_180_000),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"taha", "sasi"}
    assert [r["id"] for r in plan["waiting"]] == ["mohammad_later"]


def test_same_direction_order_does_not_increase_the_tehran_overlap():
    plan = expert_bot.plan_tick(
        [_row("s1", "sell", 10)],
        tehran_weight=15,
        tehran_direction="sell_to_tehran",
    )
    assert plan["accept"] == []
    assert plan["skipped_reason"] == "one_side"


def test_unknown_quote_is_not_submitted_against_tehran():
    plan = expert_bot.plan_tick(
        [_row("b1", "buy", 10, "unknown", quote=None)],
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
    join the net. محمد is the same price but nothing is left to place him
    with, so he stays in line.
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
            _row("taha", "buy", 26, quote=111_020_000),
            _row("sasi", "sell", 10, quote=110_900_000),
            _row("mohammad", "buy", 8, quote=111_020_000),
        ],
        spread=120_000,
    )
    assert {r["id"] for r in plan["accept"]} == {"taha", "sasi"}
    assert [r["id"] for r in plan["waiting"]] == ["mohammad"]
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


def test_tick_does_not_accept_after_the_countdown():
    from datetime import datetime, timedelta

    now = datetime.utcnow()
    expired = SimpleNamespace(
        id="old",
        user_id="old-user",
        status="pending",
        pending_deadline_at=now - timedelta(seconds=1),
        side="buy",
        goldbridge_item_id="g",
        user=SimpleNamespace(full_name="a", user_code="1"),
        mesghal17_raw_price_at_submit=1,
    )
    fresh = SimpleNamespace(
        id="fresh",
        user_id="fresh-user",
        status="pending",
        pending_deadline_at=now + timedelta(seconds=30),
        side="sell",
        goldbridge_item_id="g",
        user=SimpleNamespace(full_name="b", user_code="2"),
        mesghal17_raw_price_at_submit=1,
    )

    class Query:
        def options(self, *_args, **_kwargs):
            return self

        def filter(self, *_args, **_kwargs):
            return self

        def all(self):
            return [expired, fresh]

    class DB:
        def query(self, *_args, **_kwargs):
            return Query()

    plan = {
        "accept": [{"id": "old"}, {"id": "fresh"}],
        "held": [],
        "waiting": [],
        "covers": [],
        "skipped_reason": None,
        "from_tehran": False,
    }
    with (
        patch.object(expert_bot.expert_desk, "_pending_orders", return_value=[expired, fresh]),
        patch.object(expert_bot, "_is_gold", return_value=True),
        patch.object(expert_bot, "_live_raw_price", return_value=1),
        patch.object(expert_bot, "_order_kind", return_value="abshode"),
        patch.object(expert_bot, "_desk_weight", return_value=1.0),
        patch.object(expert_bot, "_desk_spread", return_value=0),
        patch.object(expert_bot, "_open_remains", return_value={}),
        patch("app.services.expert_price_gap.get_gaps", return_value={}),
        patch.object(expert_bot, "plan_tick", return_value=plan),
        patch.object(expert_bot, "_book_open", return_value=(0, 0, 0, 0)),
        patch.object(expert_bot, "_read_state", return_value={}),
        patch.object(expert_bot, "_write_state"),
        patch.object(expert_bot, "public_state", return_value={"enabled": True}),
        patch.object(expert_bot, "decide_order") as decide,
        patch.object(
            expert_bot,
            "get_user_balance",
            return_value={"gold_balance": 1.0, "cash_balance": 0.0},
        ),
    ):
        expert_bot.drain_bot_accepts()
        expert_bot._tick(DB())
    decide.assert_called_once()
    assert decide.call_args.args[1] == "fresh"
    assert expert_bot.drain_bot_accepts() == ["fresh"]


def test_bot_skips_an_order_with_no_positive_balance():
    from datetime import datetime, timedelta

    now = datetime.utcnow()

    def pending_order(oid, user_id):
        return SimpleNamespace(
            id=oid,
            user_id=user_id,
            status="pending",
            pending_deadline_at=now + timedelta(seconds=60),
            side="buy",
            goldbridge_item_id="g",
            user=SimpleNamespace(full_name="a", user_code="1"),
            mesghal17_raw_price_at_submit=100,
        )

    funded = pending_order("funded", "has-money")
    empty = pending_order("empty", "owes-both")

    class Query:
        def options(self, *_args, **_kwargs):
            return self

        def filter(self, *_args, **_kwargs):
            return self

        def all(self):
            return [funded, empty]

    class DB:
        def query(self, *_args, **_kwargs):
            return Query()

    seen = {}

    def plan(rows, **_kwargs):
        seen["ids"] = [row["id"] for row in rows]
        return {
            "accept": list(rows),
            "held": [],
            "waiting": [],
            "covers": [],
            "skipped_reason": None,
            "from_tehran": False,
        }

    def balance(_db, user_id):
        if user_id == "owes-both":
            return {"gold_balance": -2.0, "cash_balance": -5000.0}
        return {"gold_balance": 0.0, "cash_balance": 250000.0}

    with (
        patch.object(expert_bot.expert_desk, "_pending_orders", return_value=[funded, empty]),
        patch.object(expert_bot, "_is_gold", return_value=True),
        patch.object(expert_bot, "_live_raw_price", return_value=100),
        patch.object(expert_bot, "_order_kind", return_value="abshode"),
        patch.object(expert_bot, "_desk_weight", return_value=1.0),
        patch.object(expert_bot, "_desk_spread", return_value=0),
        patch.object(expert_bot, "_open_remains", return_value={}),
        patch("app.services.expert_price_gap.get_gaps", return_value={}),
        patch.object(expert_bot, "plan_tick", side_effect=plan),
        patch.object(expert_bot, "_book_open", return_value=(0, 0, 0, 0)),
        patch.object(expert_bot, "_read_state", return_value={}),
        patch.object(expert_bot, "_write_state"),
        patch.object(expert_bot, "public_state", return_value={"enabled": True}),
        patch.object(expert_bot, "get_user_balance", side_effect=balance),
        patch.object(expert_bot, "decide_order") as decide,
    ):
        expert_bot.drain_bot_accepts()
        expert_bot._tick(DB())
    assert seen["ids"] == ["funded"]
    decide.assert_called_once()
    assert decide.call_args.args[1] == "funded"
    assert expert_bot.drain_bot_accepts() == ["funded"]


def test_one_positive_side_is_enough_for_the_shop_balance():
    from app.services.orders import lacks_shop_balance

    assert lacks_shop_balance(0, 0)
    assert lacks_shop_balance(-1, -20)
    assert lacks_shop_balance(0, -5)
    assert lacks_shop_balance(-0.4, 0)
    assert lacks_shop_balance(None, None)
    assert not lacks_shop_balance(0.2, -1000)
    assert not lacks_shop_balance(-3, 10)


def test_shop_gold_on_a_book_fills_a_new_buy():
    """Walk-in gold added to a مانده is a sell the bot can sell in the app."""
    abshode = expert_bot.plan_tick(
        [_row("buyer", "buy", 8, quote=110_750_000)],
        spread=120_000,
        remains=[
            {
                "id": "shop-abshode",
                "side": "sell",
                "kind": "abshode",
                "weight": 10,
                "quote": 110_630_000,
            }
        ],
    )
    assert [row["id"] for row in abshode["accept"]] == ["buyer"]

    scrap = expert_bot.plan_tick(
        [_row("home", "buy", 4, quote=110_750_000, kind="motaferaghe")],
        spread=120_000,
        remains=[
            {
                "id": "shop-scrap",
                "side": "sell",
                "kind": "motaferaghe",
                "weight": 4,
                "quote": 110_750_000,
            }
        ],
    )
    assert [row["id"] for row in scrap["accept"]] == ["home"]


def test_shop_intake_sits_on_the_sell_side_until_a_cross_book_match():
    from fastapi import HTTPException
    from app.services import expert_desk

    buy, sell = expert_desk.apply_shop_intake(2, 1, 0, 0, 10)
    assert (buy, sell) == (2, 11)
    # A Tehran sale of 6g eats the shop gold before the order sells.
    _, covered = expert_desk.apply_shop_intake(0, 4, 0, 6, 10)
    assert covered == 8
    lots = [
        SimpleNamespace(book="abshode", weight_gram18=10, consumed_weight=3),
        SimpleNamespace(book="motaferaghe", weight_gram18=2, consumed_weight=2),
    ]
    assert expert_desk.shop_intake_open_weight(lots, "abshode") == 7
    assert expert_desk.shop_intake_open_weight(lots, "motaferaghe") == 0
    lot = SimpleNamespace(id="shop", consumed_weight=1)
    expert_desk.consume_shop_intakes([lot], {"shop": 4})
    assert lot.consumed_weight == 5
    shown = expert_desk.shop_intake_out(
        SimpleNamespace(
            id="shop-1",
            book="abshode",
            weight_gram18=10,
            consumed_weight=4,
            created_by="desk",
            created_at=None,
        )
    )
    assert shown["open_weight"] == 6
    assert shown["book"] == "abshode"


def test_shop_intake_edit_and_delete_today_row():
    from datetime import datetime
    from unittest.mock import MagicMock, patch
    from fastapi import HTTPException
    from app.services import expert_desk

    row = SimpleNamespace(
        id="shop-1",
        book="abshode",
        weight_gram18=10.0,
        consumed_weight=4.0,
        quote=1.0,
        created_by="desk",
        created_at=datetime.utcnow(),
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = row
    with patch.object(expert_desk, "live_intake_quote", return_value=110_000_000), patch.object(
        expert_desk, "_kick_bot_after_intake"
    ):
        expert_desk.update_shop_intake(db, "shop-1", "motaferaghe", 6)
        assert row.book == "motaferaghe"
        assert row.weight_gram18 == 6
        assert row.quote == 110_000_000
        try:
            expert_desk.update_shop_intake(db, "shop-1", "abshode", 3)
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError("weight below the grams already used")
        expert_desk.delete_shop_intake(db, "shop-1")
    db.delete.assert_called_once_with(row)
    for bad_book, bad_weight in (("kartkhan", 1), ("abshode", 0), ("abshode", -2), ("motaferaghe", "no")):
        try:
            expert_desk.add_shop_intake(None, bad_book, bad_weight)
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError((bad_book, bad_weight))


def test_bot_accept_notifies_the_admin_orders_page():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    expert_bot.drain_bot_accepts()
    expert_bot.note_bot_accept("order-9")
    order = SimpleNamespace(id="order-9")
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [order]
    manager = MagicMock()
    manager.broadcast_to_admins = AsyncMock()
    with (
        patch("app.db.SessionLocal", return_value=db),
        patch("app.services.orders.order_to_dict", return_value={"id": "order-9", "status": "accepted"}),
        patch("app.ws_manager.manager", manager),
    ):
        asyncio.run(expert_bot._broadcast_bot_accepts())
    manager.broadcast_to_admins.assert_awaited_once_with(
        {"type": "order_updated", "order": {"id": "order-9", "status": "accepted"}}
    )
    db.close.assert_called_once()
    assert expert_bot.drain_bot_accepts() == []
