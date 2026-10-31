"""에이전트: 시스템 프롬프트 + 대화 기억 + 도구 호출 루프.

- 도구 호출은 최대 max_tool_rounds회. 한도에 닿으면 도구를 끄고(tool_choice=none) 지금까지 결과로 답하게 한다.
- 한 턴 안의 assistant 블록(thinking 포함)은 수정 없이 그대로 이어 붙인다 (append-only).
- 대화 기억에는 사용자 입력과 최종 답변 텍스트만 저장한다.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from . import kakao
from .config import ConfigError
from .llm import LLM
from .memory import Memory
from .tools import ToolRegistry
from .tools.action_server import current_test_case, find_test_case_id

log = logging.getLogger("bot.agent")

KST = timezone(timedelta(hours=9))
WEEKDAYS = "월화수목금토일"


@dataclass
class AgentReply:
    text: str = ""
    outputs: list[dict] | None = None        # 카드 등 직접 만든 말풍선. 있으면 text 대신 사용
    quick_replies: list[dict] | None = None  # None이면 menu.json 기본 메뉴
    meta: dict[str, Any] = field(default_factory=dict)  # 사용 도구·토큰 수 등 (events.jsonl 기록용)


class Agent(Protocol):
    async def run(self, user_key: str, text: str, *, note: str | None = None) -> AgentReply:
        """note: 가드가 만든 운영자 경고 (사용자에게 안 보임)."""
        ...


def load_system_prompt(path: Path) -> str:
    """prompts/system.md가 없거나 비어 있으면 시작을 거부한다. <!-- 주석 -->은 모델에 보내지 않는다."""
    if not path.exists():
        raise ConfigError(f"시스템 프롬프트 없음: {path} (prompts/system.template.md를 복사해 작성)")
    text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8"), flags=re.S).strip()
    if not text:
        raise ConfigError(f"시스템 프롬프트가 비어 있습니다: {path}")
    if "{{" in text:
        log.warning("시스템 프롬프트에 채우지 않은 {{ }} 자리가 남아 있습니다: %s", path)
    return text


_IMAGE_URL = re.compile(r"https?://\S+?\.(?:jpe?g|png|gif|webp)(?:\?\S*)?(?=\s|$)", re.I)
MAX_IMAGES = 3


def _user_content(text: str) -> str | list[dict[str, Any]]:
    """메시지에 이미지 URL이 있으면 이미지 블록으로 함께 보낸다 (심사 메시지에 'image: URL' 형태로 올 수 있음).
    대화 기억에는 텍스트만 남긴다."""
    urls = _IMAGE_URL.findall(text or "")[:MAX_IMAGES]
    if not urls:
        return text
    blocks: list[dict[str, Any]] = [{"type": "image", "source": {"type": "url", "url": u}} for u in urls]
    blocks.append({"type": "text", "text": text})
    return blocks


def _now_context() -> str:
    now = datetime.now(KST)
    return (f"서버 시각: {now:%Y-%m-%d} ({WEEKDAYS[now.weekday()]}) {now:%H:%M} 한국 시간. "
            "대화에 상담 인입 일시가 주어지면 그 일시를 오늘로 보고 기간·기한을 계산한다.")


class LLMAgent:
    def __init__(self, llm: LLM, registry: ToolRegistry, memory: Memory, system_prompt: str, *,
                 max_tool_rounds: int = 6, refusal_text: str = "그 요청은 도와드릴 수 없어요.",
                 empty_text: str = kakao.EMPTY_FALLBACK, greeting: str | None = None,
                 default_test_case: str | None = None) -> None:
        self._llm = llm
        self._tools = registry
        self._memory = memory
        self._system = system_prompt
        self._max_rounds = max_tool_rounds
        self._refusal_text = refusal_text
        self._empty_text = empty_text
        self._greeting = greeting  # 채널채팅은 입장 이벤트가 안 와서 첫 메시지 답변 앞에 붙인다
        self._default_tc = default_test_case

    def _test_case(self, user_key: str, text: str) -> str | None:
        """이번 메시지에 TC ID가 있으면 그것, 없으면 이 사용자의 직전 TC ID.
        새 TC ID가 오면 다른 케이스이므로 대화 기억을 비운다 (앞 케이스 대화가 섞이지 않게)."""
        found = find_test_case_id(text)
        prev = self._memory.test_case(user_key)
        if found and found != prev:
            if prev:
                log.info("새 TC %s (이전 %s) — 대화 기억 초기화 user=%s", found, prev, user_key)
                self._memory.clear(user_key)
            self._memory.set_test_case(user_key, found)
            return found
        return prev or self._default_tc

    async def run(self, user_key: str, text: str, *, note: str | None = None) -> AgentReply:
        tc = self._test_case(user_key, text)
        current_test_case.set(tc)  # 이 task 안의 액션 API 호출에 TC 헤더로 붙는다
        history = self._memory.history(user_key)
        first_turn = not history
        messages: list[dict[str, Any]] = [*history, {"role": "user", "content": _user_content(text)}]
        if note:
            messages.append(self._llm.system_note(note))
        specs = self._tools.specs()
        context = _now_context()
        if first_turn and self._greeting:
            context += ("\n이 사용자와의 첫 대화다. 인사말은 답변 앞에 이미 자동으로 붙으므로 "
                        "인사·자기소개를 반복하지 말고 바로 본론을 답하라.")

        tool_log: list[dict[str, Any]] = []
        usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        answer, stop_reason, refusal, model, rounds = "", None, None, "", 0

        for rnd in range(self._max_rounds + 1):
            allow = rnd < self._max_rounds
            resp = await self._llm.create(self._system, messages, specs, allow_tools=allow, context=context)
            rounds += 1
            model, stop_reason = resp.model, resp.stop_reason
            for k in usage:
                usage[k] += int(resp.usage.get(k, 0) or 0)

            if resp.refusal_category:
                refusal = resp.refusal_category
                log.warning("LLM refusal category=%s user=%s", refusal, user_key)
                answer = self._refusal_text
                break

            if resp.tool_calls and allow:
                messages.append(resp.assistant_message)
                runs = await asyncio.gather(*(self._tools.execute(c.name, c.input) for c in resp.tool_calls))
                messages.append(self._llm.tool_results_message(
                    [(c.id, r.content, not r.ok) for c, r in zip(resp.tool_calls, runs)]
                ))
                tool_log.extend(
                    {"name": r.name, "input": r.input, "ok": r.ok, "ms": r.elapsed_ms, "result": r.content[:300]}
                    for r in runs
                )
                continue

            answer = resp.text
            if not allow:
                log.warning("도구 반복 한도 %d회 도달 user=%s", self._max_rounds, user_key)
            break

        answer = answer.strip() or self._empty_text
        if not refusal:
            self._memory.append(user_key, text, answer)

        out = answer
        if first_turn and self._greeting and not refusal:
            out = f"{self._greeting}\n\n{answer}"

        return AgentReply(text=out, meta={
            "agent": "llm", "model": model, "rounds": rounds, "stop_reason": stop_reason,
            "refusal": refusal, "first_turn": first_turn, "noted": bool(note), "tools": tool_log, "usage": usage,
            "test_case": tc,
        })


class EchoAgent:
    """LLM 없이 카톡 렌더링을 확인하는 개발용 에이전트 (LLM_PROVIDER=echo)."""

    async def run(self, user_key: str, text: str, *, note: str | None = None) -> AgentReply:
        if text == "카드테스트":
            return AgentReply(outputs=[
                kakao.text_card("텍스트카드", "가로 버튼 2개", [
                    kakao.button("재고조회하기", message_text="재고 조회"),
                    kakao.button("주문하기", message_text="주문"),
                ], layout="horizontal"),
                kakao.list_card("리스트카드", [
                    kakao.list_item("사과", "120kg", message_text="사과 재고"),
                    kakao.list_item("광어", "30마리", message_text="광어 재고"),
                ], [kakao.button("전체 보기", message_text="전체 재고")]),
            ], meta={"agent": "echo"})
        if text == "긴글테스트":
            body = "\n\n".join(
                f"## {i}번 문단\n**굵게** 표시와 - 목록이 정리되는지 확인합니다. " + "가나다라마바사 " * 60
                for i in range(1, 6)
            )
            return AgentReply(text=body, meta={"agent": "echo"})
        return AgentReply(text=f"echo: {text}", meta={"agent": "echo"})
