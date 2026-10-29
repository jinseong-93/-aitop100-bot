"""카카오톡 봇 게이트웨이(WebSocket) 클라이언트.

docs/kakaotalk-bot-gateway.md 기준. 공식 에코봇 예제와 다른 점:
- 재연결은 지수 백오프(1→2→4…최대 30초), 세션이 성립하면 1초로 초기화
- HEARTBEAT는 interval×0.9 주기. 직전 HEARTBEAT의 ACK가 안 왔으면 끊고 재연결(RESUME)
- Close code: 4001·4003·4004 → FatalClose(재시도 금지) / 4009 → 세션 초기화 후 IDENTIFY / 그 외 → RESUME
- RESUME 응답 프레임은 문서에 없으므로 RESUME 직후 프레임 몇 개를 원문 그대로 로그
- 수신 루프는 DISPATCH를 on_dispatch 콜백에 넘기기만 한다 (콜백은 블로킹 금지)
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Any, Callable

import websockets
from websockets.exceptions import ConnectionClosed, InvalidHandshake

log = logging.getLogger("bot.gateway")

GATEWAY_URL = "wss://bot-gateway.kakao.com/gateway"

OP_DISPATCH = 0
OP_HEARTBEAT = 1
OP_IDENTIFY = 2
OP_READY = 3
OP_RESUME = 6
OP_HELLO = 10
OP_HEARTBEAT_ACK = 11

CLOSE_SERVER_RESTART = 1001
CLOSE_AUTH_FAILED = 4001
CLOSE_INVALID_PAYLOAD = 4003
CLOSE_REPLACED = 4004
CLOSE_SESSION_TIMEOUT = 4009
FATAL_CLOSE_CODES = {CLOSE_AUTH_FAILED, CLOSE_INVALID_PAYLOAD, CLOSE_REPLACED}

# 클라이언트가 스스로 끊을 때 쓰는 코드. 1000(정상 종료)은 서버가 세션을 폐기할 수 있어 피한다.
CLOSE_CLIENT_RECONNECT = 4000

HEARTBEAT_RATIO = 0.9
HANDSHAKE_TIMEOUT_SEC = 15.0
BACKOFF_MIN_SEC = 1.0
BACKOFF_MAX_SEC = 30.0
RESUME_RAW_LOG_FRAMES = 3       # RESUME 직후 원문 로그로 남길 프레임 수
MAX_FAILED_RESUMES = 2          # 연속으로 RESUME이 성립하지 않으면 세션을 버리고 IDENTIFY

DispatchCallback = Callable[[dict[str, Any]], None]


class FatalClose(Exception):
    """재시도하면 안 되는 종료 (4001·4003·4004). 프로세스를 끝내고 사람이 확인해야 한다."""

    def __init__(self, code: int, reason: str = "") -> None:
        super().__init__(f"close {code} {reason}".strip())
        self.code = code
        self.reason = reason


class HeartbeatTimeout(Exception):
    pass


def _redact(payload: Any) -> Any:
    """로그용: callbackToken·token 값을 가린다."""
    if isinstance(payload, dict):
        return {
            k: ("****" if k in ("callbackToken", "token") else _redact(v))
            for k, v in payload.items()
        }
    if isinstance(payload, list):
        return [_redact(v) for v in payload]
    return payload


class Gateway:
    def __init__(self, token: str, on_dispatch: DispatchCallback, url: str = GATEWAY_URL) -> None:
        self._token = token
        self._on_dispatch = on_dispatch
        self._url = url

        self.session_id: str | None = None
        self.last_seq: int = 0
        self.bot_id: str | None = None

        # 워치독·헬스체크용 상태
        self.connected: bool = False
        self.last_frame_at: float = 0.0
        self.last_ack_at: float = 0.0
        self.last_dispatch_at: float = 0.0
        self.reconnect_count: int = 0

        self._ack_pending = False
        self._established = False
        self._failed_resumes = 0
        self._raw_log_left = 0

    # ── 외부 진입점 ────────────────────────────────────────────────
    async def run_forever(self) -> None:
        """끊기면 백오프 후 재연결을 무한 반복. FatalClose만 밖으로 던진다."""
        backoff = BACKOFF_MIN_SEC
        while True:
            self._established = False
            resuming = self.session_id is not None
            close_code: int | None = None
            try:
                close_code = await self._connect_once()
            except FatalClose:
                raise
            except ConnectionClosed as e:
                close_code = e.rcvd.code if e.rcvd else None
                reason = e.rcvd.reason if e.rcvd else ""
                log.warning("연결 종료 (예외) code=%s reason=%s", close_code, reason)
            except HeartbeatTimeout:
                log.warning("HEARTBEAT_ACK 미수신 — 재연결")
            except (OSError, InvalidHandshake, asyncio.TimeoutError) as e:
                log.warning("연결 실패 — %s: %s", type(e).__name__, e)
            except Exception:
                log.exception("게이트웨이 예상치 못한 오류 — 재연결")
            finally:
                self.connected = False

            self._apply_close_code(close_code)

            if resuming and not self._established:
                self._failed_resumes += 1
                if self._failed_resumes >= MAX_FAILED_RESUMES and self.session_id:
                    log.warning("RESUME %d회 연속 실패 — 세션 초기화 후 IDENTIFY", self._failed_resumes)
                    self._reset_session()

            if self._established:
                backoff = BACKOFF_MIN_SEC
            delay = backoff * random.uniform(0.8, 1.2)
            self.reconnect_count += 1
            log.info("%.1f초 후 재연결 (%s)", delay, "RESUME" if self.session_id else "IDENTIFY")
            await asyncio.sleep(delay)
            backoff = min(backoff * 2, BACKOFF_MAX_SEC)

    # ── 연결 1회 ──────────────────────────────────────────────────
    async def _connect_once(self) -> int | None:
        """연결 → 핸드셰이크 → heartbeat·수신 병행. 연결이 끝나면 close code를 돌려준다."""
        log.info("connecting %s", self._url)
        async with websockets.connect(
            self._url,
            open_timeout=HANDSHAKE_TIMEOUT_SEC,
            close_timeout=5,
            ping_interval=None,  # 프로토콜 레벨 ping 대신 게이트웨이 HEARTBEAT만 쓴다
            max_size=2**22,
        ) as ws:
            self.connected = True
            interval = await self._handshake(ws)

            hb = asyncio.create_task(self._heartbeat(ws, interval), name="gw-heartbeat")
            rx = asyncio.create_task(self._receive(ws), name="gw-receive")
            try:
                done, _ = await asyncio.wait({hb, rx}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in (hb, rx):
                    t.cancel()
                await asyncio.gather(hb, rx, return_exceptions=True)

            for t in done:
                exc = t.exception()
                if exc is not None:
                    raise exc

            code, reason = ws.close_code, ws.close_reason
            log.warning("연결 종료 code=%s reason=%s", code, reason)
            return code

    async def _handshake(self, ws) -> float:
        hello = json.loads(await asyncio.wait_for(ws.recv(), HANDSHAKE_TIMEOUT_SEC))
        if hello.get("op") != OP_HELLO:
            log.warning("HELLO 대신 다른 프레임 수신: %s", _redact(hello))
        interval_ms = (hello.get("d") or {}).get("heartbeat_interval") or 41250
        interval = interval_ms / 1000.0
        self._ack_pending = False
        self.last_frame_at = time.monotonic()

        if self.session_id:
            log.info("RESUME 전송 — session=%s seq=%d", self.session_id, self.last_seq)
            await ws.send(json.dumps({"op": OP_RESUME, "d": {
                "token": self._token,
                "session_id": self.session_id,
                "seq": self.last_seq,
            }}))
            self._raw_log_left = RESUME_RAW_LOG_FRAMES
            # RESUME 성공 응답이 문서에 없으므로 기다리지 않는다. 이후 정상 프레임이 오면 성립으로 본다.
        else:
            await ws.send(json.dumps({"op": OP_IDENTIFY, "d": {"token": self._token}}))
            while True:
                frame = json.loads(await asyncio.wait_for(ws.recv(), HANDSHAKE_TIMEOUT_SEC))
                if frame.get("op") == OP_READY:
                    break
                log.warning("READY 전 프레임 무시: %s", _redact(frame))
            d = frame.get("d") or {}
            self.session_id = d.get("session_id")
            self.bot_id = (d.get("bot") or {}).get("id")
            self.last_seq = 0
            self._mark_established()
            log.info("READY — bot id=%s session=%s heartbeat=%.2fs",
                     self.bot_id, self.session_id, interval)
        return interval

    async def _heartbeat(self, ws, interval: float) -> None:
        period = interval * HEARTBEAT_RATIO
        while True:
            await asyncio.sleep(period)
            if self._ack_pending:
                await ws.close(code=CLOSE_CLIENT_RECONNECT, reason="heartbeat ack timeout")
                raise HeartbeatTimeout()
            await ws.send(json.dumps({"op": OP_HEARTBEAT}))
            self._ack_pending = True

    async def _receive(self, ws) -> None:
        async for raw in ws:
            self.last_frame_at = time.monotonic()
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                log.warning("JSON 아닌 프레임: %r", raw[:200] if isinstance(raw, (str, bytes)) else raw)
                continue

            if self._raw_log_left > 0:
                self._raw_log_left -= 1
                log.info("RESUME 후 프레임(원문): %s", json.dumps(_redact(payload), ensure_ascii=False)[:500])

            op = payload.get("op")
            if op == OP_HEARTBEAT_ACK:
                self._ack_pending = False
                self.last_ack_at = self.last_frame_at
                self._mark_established()
            elif op == OP_DISPATCH:
                if isinstance(payload.get("s"), int):
                    self.last_seq = payload["s"]
                self.last_dispatch_at = self.last_frame_at
                self._mark_established()
                self._dispatch(payload)
            elif op == OP_READY:
                d = payload.get("d") or {}
                if d.get("session_id"):
                    self.session_id = d["session_id"]
                self._mark_established()
                log.info("READY 수신(연결 중) — session=%s", self.session_id)
            elif op == OP_HEARTBEAT:
                # 서버가 즉시 HEARTBEAT를 요구하는 경우 대비
                await ws.send(json.dumps({"op": OP_HEARTBEAT}))
            else:
                log.info("처리하지 않는 프레임 op=%s: %s", op, _redact(payload))

    # ── 내부 도우미 ───────────────────────────────────────────────
    def _dispatch(self, payload: dict[str, Any]) -> None:
        try:
            self._on_dispatch(payload)
        except Exception:
            log.exception("on_dispatch 예외 — 무시하고 수신 계속 (t=%s)", payload.get("t"))

    def _mark_established(self) -> None:
        if not self._established:
            self._established = True
            self._failed_resumes = 0

    def _reset_session(self) -> None:
        self.session_id = None
        self.last_seq = 0
        self._failed_resumes = 0

    def _apply_close_code(self, code: int | None) -> None:
        if code in FATAL_CLOSE_CODES:
            log.critical("close %s — 재시도 금지. 4001=토큰, 4003=페이로드, 4004=중복 연결 확인", code)
            raise FatalClose(code)
        if code == CLOSE_SESSION_TIMEOUT:
            log.warning("close 4009 — 세션 만료, 새 IDENTIFY")
            self._reset_session()
