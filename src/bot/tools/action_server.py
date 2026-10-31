"""운영진 액션 서버 클라이언트 + 도구.

도구는 OpenAPI 명세(prompts/action_api.json, 원본 docs/액션API/actions.json)에서 시작 시 자동 생성한다.
  - operationId "API-NN" → 도구 이름 "api_NN". 그 밖의 operation(데이터 초기화 등)은 도구로 만들지 않는다.
  - path·query·body 파라미터를 입력 스키마 하나로 합치고, 호출할 때 다시 나눠 보낸다.
  - GET이 아니면 mutating=True (접수 API. 정책 검사 없이 그대로 기록되므로 호출 전 정책·사용자 확인 필요).
  - TC ID 헤더(X-Aitop100-Test-Case-Id)는 LLM 입력이 아니라 대화에서 뽑은 값을 붙인다 (current_test_case).
  - 액션 서버 호출 테스트는 수동·소량으로만 (자동화 대량 요청은 부정행위).
ENDPOINTS에 손으로 선언한 엔드포인트도 함께 등록된다 (명세에 없는 것이 필요할 때만).
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from . import Tool, ToolError, ToolRegistry

log = logging.getLogger("bot.action_server")

TC_HEADER = "X-Aitop100-Test-Case-Id"
TC_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")  # 명세의 헤더 schema.pattern
RETRY_AFTER_MAX_SEC = 5   # 429 Retry-After가 이 이하면 기다렸다 1회 재시도

# 지금 처리 중인 대화의 TC ID. agent가 턴마다 설정한다 (asyncio task별로 분리됨).
current_test_case: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_test_case", default=None)


@dataclass(frozen=True)
class Endpoint:
    name: str                       # 도구 이름 (영문 snake_case)
    description: str                # LLM이 언제 쓰는지 알 수 있게 구체적으로
    method: str                     # GET / POST / PUT / PATCH / DELETE
    path: str                       # "/inventory" 또는 "/orders/{order_id}"
    input_schema: dict[str, Any]
    mutating: bool = False
    # 명세에서 생성한 경우 입력을 어디로 보낼지. None이면 GET은 쿼리, 그 외는 본문 (손으로 선언한 경우)
    query_params: tuple[str, ...] | None = None
    body_params: tuple[str, ...] | None = None
    send_tc_header: bool = False


# ── 손으로 추가할 엔드포인트 (명세에 없는 것만) ─────────────────────────
ENDPOINTS: list[Endpoint] = []
# ──────────────────────────────────────────────────────────────────


# ── OpenAPI 명세 → Endpoint ─────────────────────────────────────────
def _resolve(spec: dict, schema: dict | None) -> dict:
    if schema and "$ref" in schema:
        ref = schema["$ref"].removeprefix("#/").split("/")
        node: Any = spec
        for part in ref:
            node = node[part]
        return node
    return schema or {}


def _field_summary(spec: dict, schema: dict) -> str:
    """응답 스키마 → 'order_no, status(PAID|CANCELED), items[sku, qty]' 같은 한 줄 요약."""
    schema = _resolve(spec, schema)
    if schema.get("type") == "array":
        schema = _resolve(spec, schema.get("items"))
    parts = []
    for name, prop in (schema.get("properties") or {}).items():
        prop = _resolve(spec, prop)
        if prop.get("enum"):
            parts.append(f"{name}({'|'.join(map(str, prop['enum']))})")
        elif prop.get("type") == "array" and _resolve(spec, prop.get("items")).get("properties"):
            inner = ", ".join(_resolve(spec, prop["items"])["properties"])
            parts.append(f"{name}[{inner}]")
        else:
            parts.append(name)
    return ", ".join(parts)


def _clean_schema(spec: dict, schema: dict) -> dict:
    """LLM 도구 스키마용: $ref 풀고 type·enum·description·items만 남긴다."""
    schema = _resolve(spec, schema)
    out: dict[str, Any] = {}
    t = schema.get("type")
    if isinstance(t, list):  # ["string", "null"] → "string"
        t = next((x for x in t if x != "null"), "string")
    out["type"] = t or "string"
    for k in ("enum", "description", "format"):
        if k in schema:
            out[k] = schema[k]
    if out["type"] == "array":
        out["items"] = _clean_schema(spec, schema.get("items") or {"type": "string"})
    return out


def load_openapi(path: Path) -> tuple[str, list[Endpoint]]:
    """(서버 URL, 엔드포인트 목록). 이름·파라미터 충돌은 시작 시 바로 실패시킨다."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    server = ((spec.get("servers") or [{}])[0]).get("url", "")
    endpoints: list[Endpoint] = []
    for raw_path, ops in spec.get("paths", {}).items():
        base_path = raw_path.split("?", 1)[0]  # 이 명세는 "/api/products?item=" 처럼 쿼리를 키에 넣는다
        for method, op in ops.items():
            if method == "parameters":
                continue
            op_id = str(op.get("operationId") or "")
            m = re.fullmatch(r"API-(\d+)", op_id)
            if not m:
                log.info("도구로 만들지 않음: %s %s (%s)", method.upper(), raw_path, op_id)
                continue
            props: dict[str, Any] = {}
            required: list[str] = []
            query, body = [], []
            send_tc = False
            for p in op.get("parameters", []):
                p = _resolve(spec, p)
                if p.get("in") == "header":
                    if p.get("name") == TC_HEADER:
                        send_tc = True
                    continue
                name = p["name"]
                if name in props:
                    raise ValueError(f"{op_id}: 파라미터 이름 중복 {name}")
                sch = _clean_schema(spec, p.get("schema") or {})
                if p.get("description"):
                    sch["description"] = p["description"]
                props[name] = sch
                if p.get("required"):
                    required.append(name)
                if p.get("in") == "query":
                    query.append(name)
            rb = ((op.get("requestBody") or {}).get("content") or {}).get("application/json")
            if rb:
                bs = _resolve(spec, rb.get("schema"))
                for name, prop in (bs.get("properties") or {}).items():
                    if name in props:
                        raise ValueError(f"{op_id}: path/query와 body 파라미터 이름 중복 {name}")
                    props[name] = _clean_schema(spec, prop)
                    body.append(name)
                required += [r for r in bs.get("required", []) if r not in required]

            ok = (op.get("responses") or {}).get("200") or {}
            ok_schema = (((ok.get("content") or {}).get("application/json")) or {}).get("schema")
            desc = f"[{op_id}] {op.get('summary', '')} — {method.upper()} {base_path}"
            if op.get("description"):
                desc += f". {op['description']}"
            if ok.get("description"):
                desc += f" 응답: {ok['description']}"
            if ok_schema:
                desc += f" 응답 필드: {_field_summary(spec, ok_schema)}"

            endpoints.append(Endpoint(
                name=f"api_{int(m.group(1)):02d}",
                description=desc,
                method=method.upper(),
                path=base_path,
                input_schema={"type": "object", "properties": props, "required": required,
                              "additionalProperties": False},
                mutating=method.upper() != "GET",
                query_params=tuple(query),
                body_params=tuple(body),
                send_tc_header=send_tc,
            ))
    names = [e.name for e in endpoints]
    if len(names) != len(set(names)):
        raise ValueError(f"도구 이름 중복: {names}")
    return server, endpoints


# ── HTTP 클라이언트 ─────────────────────────────────────────────────
_EMPTY_BODY_HINT = {
    400: "요청 형식 오류 (본문 없는 400: 파라미터·필드·타입·허용값을 명세와 대조할 것)",
    404: "대상 없음 (본문 없는 404: 해당 항목이 없거나 경로가 틀림)",
}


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
                      json: dict | None = None, headers: dict | None = None) -> dict[str, Any]:
        """{"status": int, "data": ...}. 재시도: GET의 연결 실패·5xx 1회, 짧은 429는 모든 메서드 1회
        (접수 API는 같은 대상 재접수 시 같은 접수번호를 돌려준다고 명세에 있음)."""
        method = method.upper()
        attempts = 2
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                resp = await self._http.request(method, path, params=params, json=json, headers=headers)
                elapsed = int((time.monotonic() - started) * 1000)
                log.info("action %s %s → %d (%dms)", method, path, resp.status_code, elapsed)
                if attempt < attempts:
                    if resp.status_code >= 500 and method == "GET":
                        await asyncio.sleep(self._retry_delay)
                        continue
                    if resp.status_code == 429:
                        wait = _retry_after(resp)
                        if wait is not None and wait <= RETRY_AFTER_MAX_SEC:
                            await asyncio.sleep(wait)
                            continue
                if not resp.content:
                    data: Any = _EMPTY_BODY_HINT.get(resp.status_code, "")
                else:
                    try:
                        data = resp.json()
                    except ValueError:
                        data = resp.text[:2000]
                return {"status": resp.status_code, "data": data}
            except httpx.TransportError as e:
                last_exc = e
                log.warning("action %s %s 실패 (%s) attempt=%d", method, path, type(e).__name__, attempt)
                if attempt < attempts and method == "GET":
                    await asyncio.sleep(self._retry_delay)
                    continue
                break
        raise ToolError(f"액션 서버에 연결하지 못했습니다 ({type(last_exc).__name__})")

    async def aclose(self) -> None:
        await self._http.aclose()


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers.get("Retry-After", ""))
    except ValueError:
        return None


_PATH_PARAM = re.compile(r"{(\w+)}")


def _make_handler(client: ActionServerClient, ep: Endpoint):
    async def handler(inp: dict) -> dict:
        body = dict(inp)
        missing = [p for p in _PATH_PARAM.findall(ep.path) if p not in body]
        if missing:
            raise ToolError(f"필수 입력 누락: {', '.join(missing)}")
        path = _PATH_PARAM.sub(lambda m: str(body.pop(m.group(1))), ep.path)
        headers = None
        if ep.send_tc_header:
            tc = current_test_case.get()
            if not tc:
                raise ToolError("TC ID를 아직 받지 못해 액션 API를 호출할 수 없습니다. 대화에서 TC ID를 확인하세요.")
            headers = {TC_HEADER: tc}
        if ep.query_params is None:  # 손으로 선언한 엔드포인트
            if ep.method == "GET":
                return await client.request("GET", path, params=body or None, headers=headers)
            return await client.request(ep.method, path, json=body, headers=headers)
        params = {k: body[k] for k in ep.query_params if k in body} or None
        payload = {k: body[k] for k in (ep.body_params or ()) if k in body}
        if ep.method == "GET":
            return await client.request("GET", path, params=params, headers=headers)
        return await client.request(ep.method, path, params=params, json=payload, headers=headers)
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
            desc += (" [접수] 정책 검사 없이 그대로 기록된다. 정책상 맞는 요청인지 먼저 확인하고,"
                     " 대상·내용이 고객과 확인된 뒤에만 호출한다.")
        registry.register(Tool(ep.name, desc, ep.input_schema, _make_handler(client, ep)))
    return len(endpoints)


# ── 대화에서 TC ID 찾기 ─────────────────────────────────────────────
# [NOTE] 평가 때 TC ID가 대화에 어떤 형식으로 오는지는 명세에 없다 ("대화에서 전달받은 TC ID").
#   라벨이 붙은 형식을 먼저 찾고, 없으면 공개 TC ID 모양(L-03, R-05-a, Y-07-b)을 찾는다.
_TC_LABELED = re.compile(
    r"(?:X-Aitop100-Test-Case-Id|test[\s_-]*case[\s_-]*id|TC[\s_-]*ID|TC|테스트\s*케이스(?:\s*ID)?|케이스\s*ID)"
    r"\s*[:：=]?\s*[\"'`\[(]?([A-Za-z0-9][A-Za-z0-9._-]{0,99})",
    re.I,
)
_TC_BARE = re.compile(r"(?<![A-Za-z0-9-])([A-Z]{1,3}-\d{2,3}(?:-[a-z])?)(?![A-Za-z0-9-])")


def find_test_case_id(text: str) -> str | None:
    """텍스트에 TC ID가 있으면 마지막 것을 반환."""
    if not text:
        return None
    found = [m.group(1) for m in _TC_LABELED.finditer(text)]
    found = [f for f in found if TC_PATTERN.match(f) and re.search(r"\d", f)]
    if not found:
        found = _TC_BARE.findall(text)
    return found[-1] if found else None
