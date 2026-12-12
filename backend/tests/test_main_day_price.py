"""اصلی روز stays on the live source unless today's unofficial-holiday price is on."""
from types import SimpleNamespace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import price_cards
from app.services.price_cards import DEFAULT_PRICE_SOURCE_ITEM_ID


def _source(**kwargs):
    defaults = dict(
        goldbridge_item_id=DEFAULT_PRICE_SOURCE_ITEM_ID,
        display_name="اصلی روز",
        use_manual_price=False,
        manual_buy=None,
        manual_sell=None,
        price_source_item_id=None,
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _mota():
    return SimpleNamespace(
        goldbridge_item_id=price_cards.SPECIAL_CARD_MOTAFEREGHE_ID,
        display_name="متفرقه",
        use_manual_price=False,
        manual_buy=None,
        manual_sell=None,
        price_source_item_id=DEFAULT_PRICE_SOURCE_ITEM_ID,
    )


def _live(buy=12_000_000, sell=11_900_000):
    return {
        "goldbridge_item_id": DEFAULT_PRICE_SOURCE_ITEM_ID,
        "name": "اصلی روز",
        "type": 1,
        "buy": buy,
        "sell": sell,
        "allow_buy": True,
        "allow_sell": True,
        "active": True,
    }


def setup_function():
    price_cards._latest_items.clear()
    price_cards._manual_quotes.clear()
    price_cards._day_override = None
    price_cards._latest_items[DEFAULT_PRICE_SOURCE_ITEM_ID] = _live()


def test_normal_day_uses_the_live_source():
    out = price_cards.resolve_effective_item(_source(), _live())
    assert out["buy"] == 12_000_000
    assert out["sell"] == 11_900_000
    assert out["price_source"] == "live"


def test_today_override_replaces_the_main_card_and_motaferaghe():
    price_cards._day_override = {
        "enabled": True,
        "date": price_cards._tehran_today(),
        "buy": 20_000_000,
        "sell": 19_800_000,
    }
    main = price_cards.resolve_effective_item(_source(), _live())
    assert main["buy"] == 20_000_000
    assert main["sell"] == 19_800_000
    assert main["price_source"] == "day_override"
    mota = price_cards.resolve_effective_item(_mota(), None, source_card=_source())
    assert mota["buy"] == 20_000_000
    assert mota["sell"] == 20_000_000
    assert mota["mirrored_source_mode"] == "day_override"


def test_override_wins_over_a_saved_manual_price():
    price_cards._day_override = {
        "enabled": True,
        "date": price_cards._tehran_today(),
        "buy": 20_000_000,
        "sell": 19_800_000,
    }
    card = _source(use_manual_price=True, manual_buy=5_000_000, manual_sell=4_900_000)
    out = price_cards.resolve_effective_item(card, _live())
    assert out["buy"] == 20_000_000
    assert out["price_source"] == "day_override"


def test_yesterdays_override_does_not_apply():
    price_cards._day_override = {
        "enabled": True,
        "date": "2000-01-01",
        "buy": 1,
        "sell": 1,
    }
    out = price_cards.resolve_effective_item(_source(), _live())
    assert out["buy"] == 12_000_000
    assert out["price_source"] == "live"
    assert price_cards.main_day_price_state()["active"] is False


def test_turned_off_override_uses_the_live_source():
    price_cards._day_override = {
        "enabled": False,
        "date": price_cards._tehran_today(),
        "buy": 20_000_000,
        "sell": 19_800_000,
    }
    out = price_cards.resolve_effective_item(_source(), _live())
    assert out["price_source"] == "live"
    assert out["buy"] == 12_000_000
