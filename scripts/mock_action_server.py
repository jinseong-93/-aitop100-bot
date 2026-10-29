"""[리허설 전용] 운영진 액션 서버 명세 v0.9를 흉내 내는 가짜 서버 (표준 라이브러리만).

  python scripts/mock_action_server.py --port 8900 --token rehearsal-token
  → .env: ACTION_SERVER_BASE_URL=http://127.0.0.1:8900/api/v1
          ACTION_SERVER_API_KEY=rehearsal-token
          ACTION_SERVER_AUTH_HEADER=X-Team-Token
          ACTION_SERVER_AUTH_SCHEME=none

메모리에만 저장한다 (재시작하면 초기화). 대회 당일에는 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

KST = timezone(timedelta(hours=9))
PREFIX = "/api/v1"
BOX_KG = {"CABBAGE": 10.0}  # 명세상 배추만 공개. 나머지는 "품목 마스터 추후 제공"

INVENTORY = {
    "gyodong": [
        {"item": "CABBAGE", "name": "배추", "grade": "특", "quantity": 12.5, "unit": "kg", "storage": "field", "status": "confirmed"},
        {"item": "CABBAGE", "name": "배추", "grade": "상", "quantity": 340, "unit": "kg", "storage": "field", "status": "estimated"},
        {"item": "SWEET_POTATO", "name": "고구마", "grade": "특", "quantity": 210, "unit": "kg", "storage": "warehouse", "status": "confirmed"},
        {"item": "APPLE", "name": "사과(부사)", "grade": "특", "quantity": 8, "unit": "box", "storage": "cold", "status": "confirmed"},
        {"item": "APPLE", "name": "사과(부사)", "grade": "상", "quantity": 95, "unit": "kg", "storage": "cold", "status": "confirmed"},
    ],
    "gaet": [
        {"item": "CRAB", "name": "꽃게(활)", "grade": "A", "quantity": 120, "unit": "kg", "storage": "live", "status": "confirmed"},
        {"item": "CRAB", "name": "꽃게(활)", "grade": "B", "quantity": 45, "unit": "kg", "storage": "live", "status": "estimated"},
        {"item": "ABALONE", "name": "전복", "grade": "A", "quantity": 30, "unit": "kg", "storage": "live", "status": "confirmed"},
        {"item": "MIXED_FISH", "name": "잡어", "grade": "B", "quantity": 0, "unit": "kg", "storage": "chilled", "status": "estimated"},
    ],
}
ORDERS: dict[str, dict] = {}
SEQ = {"gyodong": itertools.count(31), "gaet": itertools.count(7)}
PREFIX_BY_COOP = {"gyodong": "GD", "gaet": "GA"}
TRANSITIONS = {"received": {"confirmed", "cancelled"}, "confirmed": {"shipped", "cancelled"},
               "shipped": set(), "cancelled": set()}
REASONS = {"out_of_stock", "weather_no_catch", "customer_request", "quality_issue", "other"}
CHANNELS = {"phone", "sms", "kakao", "band", "web"}
TOKEN = ""


def now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def available_kg(coop: str, item: str, grade: str | None) -> float | None:
    """kg로 환산 가능한 재고 합계. 환산 불가 단위가 섞이면 None."""
    total = 0.0
    for r in INVENTORY[coop]:
        if r["item"] != item or (grade and r["grade"] != grade):
            continue
        if r["unit"] == "kg":
            total += r["quantity"]
        elif r["unit"] == "box" and item in BOX_KG:
            total += r["quantity"] * BOX_KG[item]
        else:
            return None
    return total


class H(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _auth(self) -> bool:
        if TOKEN and self.headers.get("X-Team-Token") != TOKEN:
            self._send(401, {"error": "UNAUTHORIZED"})
            return False
        return True

    def _body(self) -> dict | None:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            self._send(400, {"error": "INVALID_JSON"})
            return None

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        if not self._auth():
            return
        u = urlparse(self.path)
        if u.path != f"{PREFIX}/inventory":
            return self._send(404, {"error": "NOT_FOUND"})
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        coop = q.get("coop")
        if coop not in INVENTORY:
            return self._send(400, {"error": "INVALID_COOP", "allowed": list(INVENTORY)})
        items = [r for r in INVENTORY[coop] if not q.get("item") or r["item"] == q["item"].upper()]
        self._send(200, {"coop": coop, "as_of": now(), "items": items})

    def do_POST(self):
        if not self._auth():
            return
        if urlparse(self.path).path != f"{PREFIX}/orders":
            return self._send(404, {"error": "NOT_FOUND"})
        b = self._body()
        if b is None:
            return
        coop = b.get("coop")
        cust = b.get("customer") or {}
        lines = b.get("lines") or []
        if coop not in INVENTORY:
            return self._send(400, {"error": "INVALID_COOP"})
        missing = [k for k in ("name", "phone", "address") if not cust.get(k)]
        if missing or not lines:
            return self._send(400, {"error": "MISSING_FIELD", "fields": missing or ["lines"]})
        if b.get("channel") not in CHANNELS:
            return self._send(400, {"error": "INVALID_CHANNEL", "allowed": sorted(CHANNELS)})
        for ln in lines:
            item = str(ln.get("item", "")).upper()
            unit, qty = ln.get("unit"), float(ln.get("quantity") or 0)
            if unit not in ("kg", "box") or qty <= 0:
                return self._send(400, {"error": "INVALID_LINE", "line": ln})
            if unit == "box" and item not in BOX_KG:
                return self._send(422, {"error": "UNKNOWN_BOX_SIZE", "item": item,
                                        "message": "품목 마스터 미제공 — box 환산 불가. kg으로 주문하세요."})
            req_kg = qty * BOX_KG[item] if unit == "box" else qty
            avail = available_kg(coop, item, ln.get("grade"))
            if avail is None or avail < req_kg:
                return self._send(409, {"error": "INSUFFICIENT_STOCK", "item": item,
                                        "requested_kg": req_kg, "available_kg": avail or 0.0})
        oid = f"{PREFIX_BY_COOP[coop]}-{datetime.now(KST):%Y%m%d}-{next(SEQ[coop]):04d}"
        order = {"order_id": oid, "status": "received", "reserved": True, "lines": lines,
                 "coop": coop, "created_at": now()}
        ORDERS[oid] = order
        self._send(201, {k: order[k] for k in ("order_id", "status", "reserved", "lines")})

    def do_PATCH(self):
        if not self._auth():
            return
        m = re.fullmatch(rf"{PREFIX}/orders/([\w-]+)", urlparse(self.path).path)
        if not m:
            return self._send(404, {"error": "NOT_FOUND"})
        order = ORDERS.get(m.group(1))
        if not order:
            return self._send(404, {"error": "ORDER_NOT_FOUND", "order_id": m.group(1)})
        b = self._body()
        if b is None:
            return
        new = b.get("status")
        if new not in TRANSITIONS.get(order["status"], set()):
            return self._send(409, {"error": "INVALID_TRANSITION", "from": order["status"], "to": new})
        if new == "cancelled" and b.get("reason") not in REASONS:
            return self._send(400, {"error": "REASON_REQUIRED", "allowed": sorted(REASONS)})
        order["status"] = new
        self._send(200, {"order_id": order["order_id"], "status": new, "notified_customer": False})

    def log_message(self, fmt, *args):
        print(f"[mock] {self.command} {self.path} → {args[1] if len(args) > 1 else ''}", flush=True)


def main() -> None:
    global TOKEN
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--token", default="rehearsal-token")
    a = ap.parse_args()
    TOKEN = a.token
    print(f"[mock] http://{a.host}:{a.port}{PREFIX}  token={'set' if TOKEN else 'none'}", flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


if __name__ == "__main__":
    main()
