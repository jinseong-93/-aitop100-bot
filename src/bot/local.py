"""카카오 없이 실제 처리 파이프라인(Handler: 가드→에이전트→가드→SkillResponse)을 돌리는 러너.

local_chat.py·replay_tests.py가 쓴다. 게이트웨이에 접속하지 않으므로 서버가 떠 있어도 4004 위험이 없다.
"""
from __future__ import annotations

import asyncio
import itertools
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .app import AgentBundle, build_agent
from .config import Config
from .eventlog import EventLog
from .handler import Handler
from .kakao import CallbackResult
from .memory import Memory
from .menu import Menu


class _CaptureClient:
    def __init__(self) -> None:
        self.waiters: dict[str, asyncio.Future] = {}

    async def callback(self, token: str, response: dict) -> CallbackResult:
        fut = self.waiters.get(token)
        if fut and not fut.done():
            fut.set_result(response)
        return CallbackResult(ok=True, status=200, total=len(response["template"]["outputs"]),
                              sent=len(response["template"]["outputs"]))


class _CaptureEvents(EventLog):
    def __init__(self, path: Path | None) -> None:
        super().__init__(path)
        self.out: dict[str, dict[str, Any]] = {}

    def write(self, type_: str, **fields: Any) -> None:
        super().write(type_, **fields)
        if type_ == "message_out":
            self.out[str(fields.get("id"))] = fields


@dataclass
class LocalResult:
    response: dict[str, Any]
    status: str
    latency_ms: int
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def bubbles(self) -> list[str]:
        out = []
        for o in self.response["template"]["outputs"]:
            if "simpleText" in o:
                out.append(o["simpleText"]["text"])
            else:
                kind, body = next(iter(o.items()))
                out.append(f"[{kind}] {body.get('title') or (body.get('header') or {}).get('title', '')}")
        return out

    @property
    def text(self) -> str:
        return "\n".join(self.bubbles)

    @property
    def quick_replies(self) -> list[str]:
        return [q["label"] for q in self.response["template"].get("quickReplies", [])]

    @property
    def tools(self) -> list[str]:
        return [t["name"] for t in self.meta.get("tools", [])]


class LocalRunner:
    def __init__(self, cfg: Config, menu: Menu, *, memory: Memory, events_path: Path | None) -> None:
        self.bundle: AgentBundle = build_agent(cfg, menu, memory=memory)
        self._client = _CaptureClient()
        self._events = _CaptureEvents(events_path)
        self.handler = Handler(self._client, self.bundle.agent, menu, self._events, guard=self.bundle.guard,
                               max_concurrency=cfg.max_concurrency, deadline_sec=cfg.response_deadline_sec)
        self._ids = itertools.count(int(time.time() * 1000))

    async def ask(self, user: str, text: str) -> LocalResult:
        n = next(self._ids)
        msg_id, token = str(n), f"local-{n}"
        fut = asyncio.get_running_loop().create_future()
        self._client.waiters[token] = fut
        started = time.monotonic()
        self.handler.on_dispatch({"op": 0, "s": 0, "t": "MESSAGE_CREATE", "d": {
            "id": n, "content": text, "botUserKey": user, "botGroupKey": f"local-{user}",
            "isChannelChatroom": True, "callbackToken": token,
        }})
        response = await fut
        while msg_id not in self._events.out:  # message_out은 콜백 직후 기록된다
            await asyncio.sleep(0.01)
        out = self._events.out.pop(msg_id)
        self._client.waiters.pop(token, None)
        return LocalResult(response, out.get("status", "?"), int((time.monotonic() - started) * 1000),
                           out.get("meta") or {})

    async def aclose(self) -> None:
        await self.handler.aclose()
        await self.bundle.aclose()
        self._events.close()
