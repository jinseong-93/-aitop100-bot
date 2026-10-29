"""LLM 제공자 추상화. agent.py는 이 인터페이스만 쓴다.

메시지 형식은 Anthropic Messages API 형식을 공용 형식으로 쓴다
  {"role": "user"|"assistant", "content": str | [블록...]}
다른 제공자를 붙일 때는 그 클래스 안에서 변환한다.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

log = logging.getLogger("bot.llm")


class LLMError(Exception):
    """LLM 호출 실패 (재시도까지 소진). category: rate_limit / timeout / connection / server / bad_request / auth."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(f"[{category}] {message}")
        self.category = category


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str | None
    assistant_message: dict[str, Any]          # 대화에 그대로 이어 붙일 assistant 메시지 (블록 원형 유지)
    usage: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    refusal_category: str | None = None


class LLM(Protocol):
    async def create(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        allow_tools: bool = True,
        context: str = "",
    ) -> LLMResponse:
        """system은 캐시되는 고정 프롬프트, context는 매 요청 바뀌는 짧은 정보(오늘 날짜 등)."""
        ...

    def tool_results_message(self, results: list[tuple[str, str, bool]]) -> dict[str, Any]:
        """[(tool_use_id, content, is_error)] → 다음 user 메시지."""
        ...

    def system_note(self, text: str) -> dict[str, Any]:
        """사용자 메시지 바로 뒤에 붙일 운영자 경고 메시지."""
        ...

    async def aclose(self) -> None: ...


# ── Anthropic ─────────────────────────────────────────────────────────
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# fallbacks="default"를 받는 모델 (Claude API 기준)
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-sonnet-5-5"}
# messages 안의 role="system"(대화 중 운영자 메시지)을 받는 모델. 그 외는 user 메시지로 대신 넣는다
SYSTEM_MESSAGE_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-fable-5",
                         "claude-fable-5-1", "claude-sonnet-5-5", "claude-haiku-5-5"}


class AnthropicLLM:
    def __init__(self, api_key: str, model: str, *, effort: str = "medium", max_tokens: int = 8000,
                 timeout_sec: float = 60.0, fallback: bool = True, max_retries: int = 2) -> None:
        import anthropic  # 선택 의존성처럼 다루기 위해 지연 import

        self._anthropic = anthropic
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout_sec, max_retries=max_retries)
        self.model = model
        self._effort = effort
        self._max_tokens = max_tokens
        self._fallback = fallback and model in FALLBACK_MODELS

    async def create(self, system, messages, tools, *, allow_tools=True, context=""):
        a = self._anthropic
        # 도구 목록 → system 순으로 캐시 프리픽스가 만들어진다. 고정 system 블록 끝에 breakpoint.
        system_blocks: list[dict[str, Any]] = [
            {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}},
        ]
        if context:
            system_blocks.append({"type": "text", "text": context})  # breakpoint 뒤라 캐시를 깨지 않음

        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=self._max_tokens,
            system=system_blocks,
            messages=messages,
            output_config={"effort": self._effort},
        )
        if tools:
            kwargs["tools"] = tools
            if not allow_tools:
                kwargs["tool_choice"] = {"type": "none"}  # 반복 한도 도달 → 지금까지 결과로 답하게
        if self._fallback:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        try:
            if self._fallback:
                resp = await self._client.beta.messages.create(**kwargs)
            else:
                resp = await self._client.messages.create(**kwargs)
        except a.RateLimitError as e:
            raise LLMError("rate_limit", str(e)) from e
        except a.APITimeoutError as e:
            raise LLMError("timeout", str(e)) from e
        except a.APIConnectionError as e:
            raise LLMError("connection", str(e)) from e
        except a.AuthenticationError as e:
            raise LLMError("auth", str(e)) from e
        except a.BadRequestError as e:
            raise LLMError("bad_request", str(e)) from e
        except a.APIStatusError as e:
            raise LLMError("server" if e.status_code >= 500 else f"http_{e.status_code}", str(e)) from e

        text_parts, calls = [], []
        for block in resp.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, input=dict(block.input or {})))

        refusal_category = None
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            refusal_category = getattr(details, "category", None) or "unknown"
            calls = []  # 거절된 응답의 도구 호출은 실행하지 않는다

        u = resp.usage
        usage = {
            "input": getattr(u, "input_tokens", 0),
            "output": getattr(u, "output_tokens", 0),
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
        }
        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=calls,
            stop_reason=resp.stop_reason,
            # 블록 원형(thinking 포함)을 그대로 이어 붙여야 한다 — 수정·삭제하면 안 됨
            assistant_message={"role": "assistant", "content": resp.content},
            usage=usage,
            model=getattr(resp, "model", self.model),
            refusal_category=refusal_category,
        )

    def tool_results_message(self, results):
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": content, **({"is_error": True} if err else {})}
            for tid, content, err in results
        ]}

    def system_note(self, text):
        if self.model in SYSTEM_MESSAGE_MODELS:
            return {"role": "system", "content": text}
        return {"role": "user", "content": f"[운영자 안내] {text}"}

    async def aclose(self) -> None:
        await self._client.close()
