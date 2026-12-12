"""Registration credit is a day count from today in Tehran."""
from datetime import date, datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.registration import credit_days_left, expiry_end_of_tehran_day


def test_365_credit_round_trips_to_365_days():
    from datetime import timedelta
    today = date(2026, 12, 12)
    expires = expiry_end_of_tehran_day(today + timedelta(days=365))
    assert credit_days_left(expires, today) == 365


def test_past_expiry_is_zero_credit():
    expires = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert credit_days_left(expires, date(2026, 12, 12)) == 0
