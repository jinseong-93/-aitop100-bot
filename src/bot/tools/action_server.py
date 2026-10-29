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
    # 예시 (당일 실제 스펙으로 교체):
    # Endpoint(
    #     name="get_inventory",
    #     description="품목별 현재 재고를 조회한다.",
    #     method="GET", path="/inventory",
    #     input_schema={"type": "object", "properties": {"item": {"type": "string"}}},
    # ),
    # Endpoint(
    #     name="create_order",
    #     description="주문을 등록한다.",
    #     method="POST", path="/orders",
    #     input_schema={"type": "object", "properties": {
    #         "item": {"type": "string"}, "quantity": {"type": "integer"}},
    #         "required": ["item", "quantity"]},
    #     mutating=True,
    # ),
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
