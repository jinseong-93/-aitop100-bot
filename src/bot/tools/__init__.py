"""도구 레지스트리: 이름·설명·JSON 스키마·async 핸들러.

도구 실행 예외는 밖으로 던지지 않고 에러 메시지로 LLM에 돌려준다 (is_error=True).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

log = logging.getLogger("bot.tools")

RESULT_MAX_CHARS = 8000

Handler = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Handler
    timeout_sec: float = 20.0

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class ToolRun:
    name: str
    input: dict[str, Any]
    ok: bool
    elapsed_ms: int
    content: str           # LLM에 돌려준 문자열 (잘렸을 수 있음)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"도구 이름 중복: {tool.name}")
        self._tools[tool.name] = tool
        return tool

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[dict[str, Any]]:
        """등록 순서 고정 → 프롬프트 캐시 프리픽스가 매 요청 같다."""
        return [t.spec() for t in self._tools.values()]

    async def execute(self, name: str, tool_input: dict[str, Any]) -> ToolRun:
        started = time.monotonic()
        tool = self._tools.get(name)
        if tool is None:
            return ToolRun(name, tool_input, False, 0, f"Error: 알 수 없는 도구 '{name}'")
        try:
            result = await asyncio.wait_for(tool.handler(tool_input or {}), tool.timeout_sec)
            content, ok = _to_text(result), True
        except asyncio.TimeoutError:
            content, ok = f"Error: 도구 '{name}' 시간 초과 ({tool.timeout_sec:.0f}초)", False
        except ToolError as e:
            content, ok = f"Error: {e}", False
        except Exception as e:
            log.exception("도구 실행 예외 %s", name)
            content, ok = f"Error: 도구 실행 중 오류 ({type(e).__name__})", False
        elapsed = int((time.monotonic() - started) * 1000)
        log.info("tool %s ok=%s %dms", name, ok, elapsed)
        return ToolRun(name, tool_input, ok, elapsed, content)


class ToolError(Exception):
    """도구가 LLM에게 그대로 보여 줄 오류 (입력 누락 등)."""


def _to_text(result: Any) -> str:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > RESULT_MAX_CHARS:
        text = text[:RESULT_MAX_CHARS] + f"\n...(결과가 길어 {RESULT_MAX_CHARS}자에서 잘림. 조건을 좁혀 다시 조회하세요)"
    return text
