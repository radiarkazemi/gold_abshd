"""اصلی روز stays on goldbridge 900000 unless today's exception picks another day card."""
from types import SimpleNamespace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import price_cards
from app.services.price_cards import DEFAULT_PRICE_SOURCE_ITEM_ID

MONDAY = 1009


def _source(**kwargs):
    defaults = dict(
        goldbridge_item_id=DEFAULT_PRICE_SOURCE_ITEM_ID,
        display_name="نقدی یکشنبه",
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


def _live(item_id, buy, sell, name):
    return {
        "goldbridge_item_id": item_id,
        "name": name,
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
    price_cards._main_card_choice = None
    price_cards._latest_items[DEFAULT_PRICE_SOURCE_ITEM_ID] = _live(
        DEFAULT_PRICE_SOURCE_ITEM_ID, 11_000_000, 10_900_000, "نقدی یکشنبه"
    )
    price_cards._latest_items[MONDAY] = _live(MONDAY, 20_000_000, 19_800_000, "نقدی دوشنبه")


def test_normal_day_keeps_the_source_main_card():
    out = price_cards.resolve_effective_item(
        _mota(), None, source_card=_source()
    )
    assert out["buy"] == 11_000_000
    assert out["mirrored_from"] == DEFAULT_PRICE_SOURCE_ITEM_ID
    assert price_cards.main_card_source_state()["active"] is False


def test_exception_makes_monday_the_main_source():
    price_cards._main_card_choice = {
        "enabled": True,
        "date": price_cards._tehran_today(),
        "item_id": MONDAY,
    }
    out = price_cards.resolve_effective_item(_mota(), None, source_card=_source())
    assert out["buy"] == 20_000_000
    assert out["sell"] == 20_000_000
    assert out["mirrored_from"] == MONDAY
    state = price_cards.main_card_source_state()
    assert state["active"] is True
    assert state["item_id"] == MONDAY


def test_yesterdays_choice_does_not_apply():
    price_cards._main_card_choice = {
        "enabled": True,
        "date": "2000-01-01",
        "item_id": MONDAY,
    }
    out = price_cards.resolve_effective_item(_mota(), None, source_card=_source())
    assert out["buy"] == 11_000_000
    assert price_cards.main_card_source_state()["active"] is False


def test_turned_off_choice_uses_the_source_card():
    price_cards._main_card_choice = {
        "enabled": False,
        "date": price_cards._tehran_today(),
        "item_id": MONDAY,
    }
    out = price_cards.resolve_effective_item(_mota(), None, source_card=_source())
    assert out["mirrored_from"] == DEFAULT_PRICE_SOURCE_ITEM_ID
    assert out["buy"] == 11_000_000
