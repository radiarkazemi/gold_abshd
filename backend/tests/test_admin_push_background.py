"""Order submit must not wait on FCM/web-push."""
from datetime import datetime, timedelta
from types import SimpleNamespace, ModuleType
import inspect
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import admin_push
from app.routers import orders as orders_router
from app.routers import kyc as kyc_router


def test_submit_order_schedules_background_push():
    params = inspect.signature(orders_router.submit_order).parameters
    assert "background_tasks" in params


def test_kyc_submit_schedules_background_push():
    params = list(inspect.signature(kyc_router.submit_my_kyc).parameters)
    assert params[0] == "background_tasks"


def test_retry_routes_schedule_background_push():
    assert "background_tasks" in inspect.signature(orders_router.retry_my_order).parameters
    assert "background_tasks" in inspect.signature(orders_router.retry_my_order_at_new_price).parameters


def test_send_one_is_immediate_high_urgency(monkeypatch):
    seen = {}

    fake = ModuleType("pywebpush")

    def webpush(**kwargs):
        seen.update(kwargs)
        return True

    class WebPushException(Exception):
        pass

    fake.webpush = webpush
    fake.WebPushException = WebPushException
    monkeypatch.setitem(sys.modules, "pywebpush", fake)

    row = SimpleNamespace(
        endpoint="https://fcm.googleapis.com/test",
        p256dh="p",
        auth="a",
        admin_username="admin",
    )
    ok, gone = admin_push._send_one(row, {"tag": "order-1"}, "priv")
    assert ok is True
    assert gone is False
    assert seen["timeout"] == admin_push.WEBPUSH_TIMEOUT_SECONDS
    assert seen["headers"]["Urgency"] == "high"
    assert "Topic" not in seen["headers"]


def test_broadcast_does_not_wait_for_each_device(monkeypatch):
    import time

    def slow(row, payload, priv):
        time.sleep(0.25)
        return True, False

    monkeypatch.setattr(admin_push, "_send_one", slow)
    monkeypatch.setattr(admin_push, "get_vapid_keys", lambda db: ("priv", "pub"))

    class FakeQuery:
        def all(self):
            now = datetime.utcnow()
            return [
                SimpleNamespace(
                    endpoint=f"https://push.example/{i}",
                    p256dh="p",
                    auth="a",
                    admin_username="a",
                    last_seen_at=now,
                )
                for i in range(4)
            ]

        def filter(self, *args, **kwargs):
            return self

        def delete(self, *args, **kwargs):
            return 0

    class FakeSession:
        def query(self, *args, **kwargs):
            return FakeQuery()

        def commit(self):
            pass

        def rollback(self):
            pass

    started = time.perf_counter()
    sent = admin_push.broadcast_admin_push(FakeSession(), {"tag": "order-1"})
    elapsed = time.perf_counter() - started
    assert sent == 4
    assert elapsed < 0.7


def test_broadcast_reaches_the_current_phone_and_drops_old_ones(monkeypatch):
    sent = []

    def send(row, payload, priv):
        sent.append(row.endpoint)
        return True, False

    monkeypatch.setattr(admin_push, "_send_one", send)
    monkeypatch.setattr(admin_push, "get_vapid_keys", lambda db: ("priv", "pub"))
    now = datetime.utcnow()
    rows = [
        SimpleNamespace(
            endpoint="old-phone",
            p256dh="p",
            auth="a",
            admin_username="sasan",
            last_seen_at=now - timedelta(days=30),
        ),
        SimpleNamespace(
            endpoint="earlier-today",
            p256dh="p",
            auth="a",
            admin_username="sasan",
            last_seen_at=now - timedelta(hours=2),
        ),
        SimpleNamespace(
            endpoint="just-opened",
            p256dh="p",
            auth="a",
            admin_username="sasan",
            last_seen_at=now,
        ),
    ]

    class FakeQuery:
        def all(self):
            return rows

        def filter(self, *args, **kwargs):
            return self

        def delete(self, *args, **kwargs):
            return 1

    class FakeSession:
        def query(self, *args, **kwargs):
            return FakeQuery()

        def commit(self):
            pass

        def rollback(self):
            pass

    sent_n = admin_push.broadcast_admin_push(FakeSession(), {"tag": "order-1"})
    assert sent[0] == "just-opened"
    assert sent == ["just-opened", "earlier-today"]
    assert sent_n == 2
    assert "old-phone" not in sent


def test_notify_new_order_isolated_closes_session(monkeypatch):
    closed = {"n": 0}

    class FakeSession:
        def query(self, *args, **kwargs):
            q = MagicMock()
            q.all.return_value = []
            return q

        def close(self):
            closed["n"] += 1

    monkeypatch.setattr("app.db.SessionLocal", lambda: FakeSession())
    assert admin_push.notify_new_order_isolated({"id": "1", "side": "buy"}) == 0
    assert closed["n"] == 1


def test_notify_new_order_isolated_survives_errors(monkeypatch):
    class BoomSession:
        def query(self, *args, **kwargs):
            raise RuntimeError("db down")

        def close(self):
            pass

    monkeypatch.setattr("app.db.SessionLocal", lambda: BoomSession())
    assert admin_push.notify_new_order_isolated({"id": "1"}) == 0
