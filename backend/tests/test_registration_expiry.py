from datetime import date, datetime

from app.services.registration import expiry_end_of_tehran_day


def test_expiry_is_the_last_second_of_the_tehran_day():
    got = expiry_end_of_tehran_day(date(2026, 12, 10))
    assert got == datetime(2026, 12, 10, 20, 29, 59)
