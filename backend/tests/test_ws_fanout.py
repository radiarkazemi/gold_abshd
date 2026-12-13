"""A quiet socket must not hold the price broadcast, or the order POST behind it."""
import asyncio
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ws_manager import ConnectionManager


class _Socket:
    def __init__(self, delay: float):
        self.delay = delay
        self.sent = []

    async def send_text(self, payload: str):
        await asyncio.sleep(self.delay)
        self.sent.append(payload)


def test_broadcast_drops_a_slow_socket_without_waiting_on_it():
    manager = ConnectionManager()
    fast = _Socket(0)
    slow = _Socket(5)
    manager.price_connections = [slow, fast]

    async def run():
        with patch("app.ws_manager.SEND_TIMEOUT_SECONDS", 0.05):
            await manager.broadcast_site_event({"type": "notice"})

    loop = asyncio.new_event_loop()
    try:
        t0 = loop.time()
        loop.run_until_complete(run())
        elapsed = loop.time() - t0
    finally:
        loop.close()

    assert fast.sent == ['{"type": "notice"}']
    assert slow.sent == []
    assert slow not in manager.price_connections
    assert fast in manager.price_connections
    assert elapsed < 0.5
