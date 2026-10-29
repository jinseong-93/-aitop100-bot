"""DISPATCH 처리 (CLAUDE.md 6장).

on_dispatch는 게이트웨이 수신 루프에서 동기로 호출되므로 절대 블로킹하지 않고 task만 띄운다.

MESSAGE_CREATE
  d.id 중복 제거 → task 분리 → [데드라인 안에서] 사용자별 Lock → 전역 Semaphore
  → guard.check_input → agent.run → guard.check_output → SkillResponse
  → 콜백 1회. 데드라인 초과·예외면 기본 안내로 콜백 (토큰이 아직 안 쓰였을 때만)
ENTRANCE / CHAT_JOIN (callbackToken 있으면) → 인사말 + 퀵리플라이
LEAVE / AD_REWARD / 기타 → 로그만
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import OrderedDict
from typing import Any

from . import kakao
from .agent import Agent, AgentReply
from .eventlog import EventLog
from .guard import Guard, injection_note
from .kakao import CallbackResult, KakaoClient
from .menu import Menu
from .ratelimit import DAILY, RateLimiter

log = logging.getLogger("bot.handler")

DEDUP_SIZE = 1000
TEXT_LOG_MAX = 2000  # events.jsonl에 남길 입력·출력 최대 길이


class _OneShotReply:
    """콜백 토큰은 이벤트당 1회 (-881). 두 번째 send는 막고 로그만 남긴다."""

    def __init__(self, client: KakaoClient, token: str, msg_id: str) -> None:
        self._client = client
        self._token = token
        self._msg_id = msg_id
        self.used = False

    async def send(self, response: dict) -> CallbackResult | None:
        if self.used:
            log.error("콜백 토큰 재사용 시도 차단 id=%s", self._msg_id)
            return None
        self.used = True
        return await self._client.callback(self._token, response)


class Handler:
    def __init__(
        self,
        client: KakaoClient,
        agent: Agent,
        menu: Menu,
        events: EventLog,
        *,
        guard: Guard | None = None,
        max_concurrency: int = 8,
        deadline_sec: float = 240.0,
        limiter: RateLimiter | None = None,
    ) -> None:
        self._kakao = client
        self._agent = agent
        self._menu = menu
        self._events = events
        self._guard = guard or Guard()
        self._sem = asyncio.Semaphore(max_concurrency)
        self._deadline_sec = deadline_sec
        self._limiter = limiter or RateLimiter(0, 0, 0)  # 기본은 제한 없음

        self._seen: OrderedDict[str, None] = OrderedDict()
        self._user_locks: dict[str, list] = {}  # user -> [Lock, 사용 중인 task 수]
        self._tasks: set[asyncio.Task] = set()  # GC로 task가 사라지지 않게 참조 보관

    # ── 수신 루프에서 호출 (동기, 블로킹 금지) ─────────────────────────
    def on_dispatch(self, payload: dict[str, Any]) -> None:
        t = payload.get("t")
        d = payload.get("d") or {}
        token = d.get("callbackToken")

        if t == "MESSAGE_CREATE":
            msg_id = str(d.get("id"))  # 64비트 정수 → 문자열로 다룬다
            if not token:
                self._events.write("skip", reason="no_callback_token", event=t, id=msg_id)
                return
            if self._is_duplicate(msg_id):
                log.info("중복 메시지 무시 id=%s", msg_id)
                self._events.write("skip", reason="duplicate", event=t, id=msg_id)
                return
            user = d.get("botUserKey") or d.get("botGroupKey") or "unknown"
            limited = self._limiter.check(user)
            if limited:
                self._spawn(self._reply_limited(d, msg_id, user, limited))
                return
            received = asyncio.get_running_loop().time()
            self._spawn(self._process_message(d, msg_id, received))
        elif t in ("ENTRANCE", "CHAT_JOIN"):
            user = ((d.get("user") or d.get("inviter") or {}).get("botUserKey"))
            self._events.write("event", event=t, user=user, group=d.get("botGroupKey"),
                               has_token=bool(token))
            if token:
                self._spawn(self._greet(t, d, user))
        else:
            self._events.write("event", event=t, group=d.get("botGroupKey"))
            log.info("event %s — 로그만", t)

    # ── 메시지 처리 ───────────────────────────────────────────────
    async def _process_message(self, d: dict[str, Any], msg_id: str, received: float) -> None:
        loop = asyncio.get_running_loop()
        user = d.get("botUserKey") or d.get("botGroupKey") or "unknown"
        text = (d.get("content") or "").strip()
        reply = _OneShotReply(self._kakao, d["callbackToken"], msg_id)

        self._events.write("message_in", id=msg_id, user=user, group=d.get("botGroupKey"),
                           channel=d.get("isChannelChatroom"), text=text[:TEXT_LOG_MAX],
                           length=len(text))
        log.info("MESSAGE_CREATE id=%s user=%s len=%d", msg_id, user, len(text))

        status, meta, error = "ok", {}, None
        response: dict
        try:
            async with asyncio.timeout_at(received + self._deadline_sec):
                async with self._user_lock(user):
                    async with self._sem:
                        response, meta, status = await self._respond(user, text)
        except TimeoutError:
            status = "timeout"
            log.warning("데드라인 %.0f초 초과 id=%s", self._deadline_sec, msg_id)
            response = kakao.text_response(self._menu.fallback_timeout, self._menu.quick_replies)
        except asyncio.CancelledError:
            self._events.write("message_out", id=msg_id, user=user, status="cancelled",
                               latency_ms=int((loop.time() - received) * 1000))
            raise
        except Exception as e:
            status, error = "error", f"{type(e).__name__}: {e}"
            log.exception("메시지 처리 예외 id=%s", msg_id)
            response = kakao.text_response(self._menu.fallback_error, self._menu.quick_replies)

        result = await reply.send(response)  # 데드라인 밖: 콜백 자체는 취소되지 않게
        self._events.write(
            "message_out", id=msg_id, user=user, status=status, error=error,
            latency_ms=int((loop.time() - received) * 1000),
            response=_response_text(response)[:TEXT_LOG_MAX], meta=meta,
            quick_replies=[q.get("label") for q in response.get("template", {}).get("quickReplies", [])],
            callback=result.as_log() if result else None,
        )

    async def _respond(self, user: str, text: str) -> tuple[dict, dict, str]:
        """(SkillResponse, meta, status)"""
        if self._menu.is_menu_request(text):  # "메뉴"·"도움말" 등 → LLM 없이 메뉴 카드 (빠르고 비용 0)
            return kakao.skill_response([self._menu.menu_card()], self._menu.quick_replies), {"menu": True}, "menu"

        checked = self._guard.check_input(text)
        if checked.flags:
            log.info("입력 가드 플래그 %s", checked.flags)
        if checked.blocked:
            return (kakao.text_response(self._menu.blocked, self._menu.quick_replies),
                    {"input_flags": checked.flags}, "blocked")

        reply: AgentReply = await self._agent.run(user, checked.text, note=injection_note(checked.flags))
        meta = dict(reply.meta)
        if checked.flags:
            meta["input_flags"] = checked.flags

        qrs = self._menu.quick_replies if reply.quick_replies is None else reply.quick_replies
        if reply.outputs:
            return kakao.skill_response(reply.outputs, qrs), meta, "ok"

        out_text, out_flags = self._guard.check_output(reply.text)
        status = "ok"
        if out_flags:
            meta["output_flags"] = out_flags
            status = "output_blocked"
        response = kakao.text_response(out_text, qrs)
        # 첫 대화: 답변 아래에 메뉴 카드 (말풍선 3개 한도 안에서만)
        outputs = response["template"]["outputs"]
        if meta.get("first_turn") and self._menu.menu_on_first_turn and self._menu.has_menu_card                 and len(outputs) < kakao.MAX_OUTPUTS:
            outputs.append(self._menu.menu_card())
            meta["menu_card"] = True
        return response, meta, status

    async def _reply_limited(self, d: dict[str, Any], msg_id: str, user: str, scope: str) -> None:
        """속도 제한: LLM을 부르지 않고 안내만 (비용 0)."""
        first_daily = scope == DAILY and not self._limiter.daily_tripped
        if first_daily:
            self._limiter.daily_tripped = True
            log.warning("하루 전체 상한 %d건 도달 — 이후 메시지는 안내 문구로만 응답", self._limiter.daily_max)
            self._events.write("limit", scope="daily", count=self._limiter.daily_count)  # 워치독이 알림
        text = self._menu.daily_limited if scope == DAILY else self._menu.rate_limited
        reply = _OneShotReply(self._kakao, d["callbackToken"], msg_id)
        try:
            result = await reply.send(kakao.text_response(text))
        except Exception:
            log.exception("제한 안내 전송 실패 id=%s", msg_id)
            result = None
        self._events.write("message_out", id=msg_id, user=user, status=f"rate_limited_{scope}",
                           latency_ms=0, callback=result.as_log() if result else None)

    # ── 인사 ──────────────────────────────────────────────────────
    async def _greet(self, event: str, d: dict[str, Any], user: str | None) -> None:
        reply = _OneShotReply(self._kakao, d["callbackToken"], event)
        try:
            result = await reply.send(kakao.text_response(self._menu.greeting, self._menu.quick_replies))
            self._events.write("greet", event=event, user=user,
                               callback=result.as_log() if result else None)
        except Exception:
            log.exception("인사말 전송 실패 (%s)", event)

    # ── 도우미 ────────────────────────────────────────────────────
    def _is_duplicate(self, msg_id: str) -> bool:
        if msg_id in self._seen:
            return True
        self._seen[msg_id] = None
        if len(self._seen) > DEDUP_SIZE:
            self._seen.popitem(last=False)
        return False

    @contextlib.asynccontextmanager
    async def _user_lock(self, user: str):
        """같은 사용자의 메시지는 도착 순서대로 처리. 아무도 안 쓰는 Lock은 지운다."""
        entry = self._user_locks.setdefault(user, [asyncio.Lock(), 0])
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if entry[1] == 0:
                self._user_locks.pop(user, None)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("처리 task 예외", exc_info=task.exception())

    @property
    def in_flight(self) -> int:
        return len(self._tasks)

    async def aclose(self, grace_sec: float = 10.0) -> None:
        """종료 시 진행 중인 답장을 잠깐 기다렸다가 취소."""
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=grace_sec)
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


def _response_text(response: dict) -> str:
    """로그용: SkillResponse에서 사람이 읽을 텍스트만 뽑는다."""
    parts = []
    for out in response.get("template", {}).get("outputs", []):
        if "simpleText" in out:
            parts.append(out["simpleText"].get("text", ""))
        else:
            kind, body = next(iter(out.items()))
            title = body.get("title") or (body.get("header") or {}).get("title") or ""
            parts.append(f"[{kind}] {title}")
    return "\n---\n".join(parts)
