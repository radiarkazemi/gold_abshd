"""
مدیریت اتصالات WebSocket - برای پخش زنده قیمت به همه کلاینت‌ها
و اطلاع‌رسانی به کلاینت مربوطه وقتی سفارشش accept/reject شد.
"""
import asyncio
import json
from typing import List

from fastapi import WebSocket

from app.obfuscation import encode_payload

# A quiet phone stops reading the socket. send_text then waits on the TCP
# window and, on this one worker, every new order waits with it.
SEND_TIMEOUT_SECONDS = 2.0


class ConnectionManager:
    def __init__(self):
        self.price_connections: List[WebSocket] = []
        self.admin_connections: List[WebSocket] = []

    # --- اتصال کلاینت‌های عادی (برای دریافت قیمت زنده) ---
    async def connect_price(self, ws: WebSocket):
        await ws.accept()
        self.price_connections.append(ws)

    def disconnect_price(self, ws: WebSocket):
        if ws in self.price_connections:
            self.price_connections.remove(ws)

    async def broadcast_price(self, price_data: dict):
        """
        price_data is obfuscated before it goes over the wire - see
        app/obfuscation.py for the scheme and what it does/doesn't
        protect against. Frontend decodes with the matching helper in
        src/utils/payloadCodec.js.
        """
        payload = json.dumps({"payload": encode_payload(price_data)})
        await _fanout(self.price_connections, payload, self.disconnect_price)

    # --- اتصال ادمین (برای دریافت سفارش‌های جدید به صورت زنده) ---
    async def connect_admin(self, ws: WebSocket):
        await ws.accept()
        self.admin_connections.append(ws)

    def disconnect_admin(self, ws: WebSocket):
        if ws in self.admin_connections:
            self.admin_connections.remove(ws)

    async def broadcast_to_admins(self, data: dict):
        await _fanout(
            self.admin_connections,
            json.dumps(data, default=str),
            self.disconnect_admin,
        )

    async def broadcast_site_event(self, data: dict):
        """
        Non-price events for customer clients on /ws/price (e.g. notice
        updates). Sent as clear JSON with a `type` field so the frontend
        can distinguish them from obfuscated price frames.
        """
        await _fanout(
            self.price_connections,
            json.dumps(data, default=str),
            self.disconnect_price,
        )


async def _send_text(conn: WebSocket, payload: str) -> bool:
    try:
        await asyncio.wait_for(conn.send_text(payload), timeout=SEND_TIMEOUT_SECONDS)
        return True
    except Exception:
        return False


async def _fanout(conns: list, payload: str, disconnect) -> None:
    targets = list(conns)
    if not targets:
        return
    results = await asyncio.gather(*(_send_text(conn, payload) for conn in targets))
    for conn, ok in zip(targets, results):
        if not ok:
            disconnect(conn)


manager = ConnectionManager()
