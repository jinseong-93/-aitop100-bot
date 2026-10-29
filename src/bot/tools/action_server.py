"""운영진 액션 서버 클라이언트 + 도구. [당일 구현] 스펙은 대회 당일 문제 페이지에서 공개된다.

당일 할 일: 아래 ENDPOINTS에 엔드포인트를 선언만 하면 도구로 등록된다.
  - path의 {이름}은 입력에서 채운다 (예: "/orders/{order_id}")
  - GET은 나머지 입력을 쿼리스트링으로, 그 외는 JSON 본문으로 보낸다
  - mutating=True(상태 변경)는 시스템 프롬프트 규칙대로 사용자 확인 후에만 호출하게 설명에 표시된다
  - 액션 서버 호출 테스트는 수동·소량으로만 (자동화 대량 요청은 부정행위)
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from . import Tool, ToolError, ToolRegistry

log = logging.getLogger("bot.action_server")


@dataclass(frozen=True)
class Endpoint:
    name: str                       # 도구 이름 (영문 snake_case)
    description: str                # LLM이 언제 쓰는지 알 수 있게 구체적으로
    method: str                     # GET / POST / PUT / PATCH / DELETE
    path: str                       # "/inventory" 또는 "/orders/{order_id}"
    input_schema: dict[str, Any]
    mutating: bool = False


# ── 당일 채울 부분 ───────────────────────────────────────────────────
ENDPOINTS: list[Endpoint] = [
    Endpoint(
        name="get_inventory",
        description=(
            "조합의 실시간 재고를 조회한다 (운영진 액션 서버). 재고·주문 가능 여부 질문에는 이 도구를 우선 쓴다. "
            "coop: gyodong(교동마을 농산물) | gaet(갯마을 수산물). item: 품목 코드(CABBAGE 배추, SWEET_POTATO 고구마, "
            "APPLE 사과, CRAB 꽃게, ABALONE 전복, MIXED_FISH 잡어) — 생략하면 전체. "
            "응답 items의 status가 estimated면 추정치이므로 확정 재고가 아니라고 반드시 밝힌다. 같은 품목도 등급(grade)별로 나뉜다."
        ),
        method="GET", path="/inventory",
        input_schema={"type": "object", "properties": {
            "coop": {"type": "string", "enum": ["gyodong", "gaet"]},
            "item": {"type": "string", "description": "품목 코드 (대문자 영문)"},
        }, "required": ["coop"]},
    ),
    Endpoint(
        name="create_order",
        description=(
            "주문을 등록한다. 고객 이름·전화·주소, 품목 코드·등급·수량·단위(kg|box), 접수 채널이 모두 필요하다. "
            "box 환산은 교동 배추만 1box=10kg이 확정이고 다른 품목은 kg으로 주문한다. "
            "409 INSUFFICIENT_STOCK이면 available_kg을 사용자 단위로 환산해 안내한다."
        ),
        method="POST", path="/orders",
        input_schema={"type": "object", "properties": {
            "coop": {"type": "string", "enum": ["gyodong", "gaet"]},
            "customer": {"type": "object", "properties": {
                "name": {"type": "string"}, "phone": {"type": "string"}, "address": {"type": "string"}},
                "required": ["name", "phone", "address"]},
            "lines": {"type": "array", "items": {"type": "object", "properties": {
                "item": {"type": "string"}, "grade": {"type": "string"},
                "quantity": {"type": "number"}, "unit": {"type": "string", "enum": ["kg", "box"]}},
                "required": ["item", "quantity", "unit"]}},
            "channel": {"type": "string", "enum": ["phone", "sms", "kakao", "band", "web"],
                        "description": "이 챗봇으로 받은 주문은 kakao"},
            "requested_delivery_date": {"type": "string", "description": "YYYY-MM-DD"},
            "memo": {"type": "string"},
        }, "required": ["coop", "customer", "lines", "channel"]},
        mutating=True,
    ),
    Endpoint(
        name="update_order_status",
        description=(
            "주문 상태를 바꾼다. 순서: received → confirmed → shipped, 또는 cancelled. "
            "취소 시 reason 필수: out_of_stock | weather_no_catch | customer_request | quality_issue | other. "
            "응답의 notified_customer가 false면 고객에게 자동 통보되지 않은 것이므로, 고객 연락이 필요하다고 반드시 안내한다."
        ),
        method="PATCH", path="/orders/{order_id}",
        input_schema={"type": "object", "properties": {
            "order_id": {"type": "string", "description": "예: GD-20261029-0031"},
            "status": {"type": "string", "enum": ["confirmed", "shipped", "cancelled"]},
            "reason": {"type": "string",
                       "enum": ["out_of_stock", "weather_no_catch", "customer_request", "quality_issue", "other"]},
        }, "required": ["order_id", "status"]},
        mutating=True,
    ),
]
# ──────────────────────────────────────────────────────────────────


class ActionServerClient:
    def __init__(self, base_url: str, api_key: str = "", *, auth_header: str = "Authorization",
                 auth_scheme: str = "Bearer", timeout_sec: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None, retry_delay: float = 0.5) -> None:
        headers = {"Accept": "application/json"}
        if api_key:
            headers[auth_header] = f"{auth_scheme} {api_key}".strip() if auth_scheme else api_key
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), headers=headers,
                                       timeout=httpx.Timeout(timeout_sec, connect=5.0), transport=transport)
        self._retry_delay = retry_delay

    async def request(self, method: str, path: str, *, params: dict | None = None,
                      json: dict | None = None) -> dict[str, Any]:
        """{"status": int, "data": ...}. 재시도는 GET의 연결 실패·5xx만 1회 (상태 변경 요청은 중복 위험)."""
        method = method.upper()
        attempts = 2 if method == "GET" else 1
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                resp = await self._http.request(method, path, params=params, json=json)
                elapsed = int((time.monotonic() - started) * 1000)
                log.info("action %s %s → %d (%dms)", method, path, resp.status_code, elapsed)
                if resp.status_code >= 500 and attempt < attempts:
                    await asyncio.sleep(self._retry_delay)
                    continue
                try:
                    data = resp.json()
                except ValueError:
                    data = resp.text[:2000]
                return {"status": resp.status_code, "data": data}
            except httpx.TransportError as e:
                last_exc = e
                log.warning("action %s %s 실패 (%s) attempt=%d", method, path, type(e).__name__, attempt)
                if attempt < attempts:
                    await asyncio.sleep(self._retry_delay)
        raise ToolError(f"액션 서버에 연결하지 못했습니다 ({type(last_exc).__name__})")

    async def aclose(self) -> None:
        await self._http.aclose()


_PATH_PARAM = re.compile(r"{(\w+)}")


def _make_handler(client: ActionServerClient, ep: Endpoint):
    async def handler(inp: dict) -> dict:
        body = dict(inp)
        missing = [p for p in _PATH_PARAM.findall(ep.path) if p not in body]
        if missing:
            raise ToolError(f"필수 입력 누락: {', '.join(missing)}")
        path = _PATH_PARAM.sub(lambda m: str(body.pop(m.group(1))), ep.path)
        if ep.method.upper() == "GET":
            return await client.request("GET", path, params=body or None)
        return await client.request(ep.method, path, json=body)
    return handler


def register(registry: ToolRegistry, client: ActionServerClient | None,
             endpoints: list[Endpoint] | None = None) -> int:
    """등록한 도구 수. 클라이언트가 없으면(액션 서버 미설정) 0."""
    endpoints = ENDPOINTS if endpoints is None else endpoints
    if client is None or not endpoints:
        return 0
    for ep in endpoints:
        desc = ep.description
        if ep.mutating:
            desc += " [상태 변경] 호출 전 반드시 내용을 요약해 사용자 확인을 받는다."
        registry.register(Tool(ep.name, desc, ep.input_schema, _make_handler(client, ep)))
    return len(endpoints)
