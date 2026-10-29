---
title: 카카오톡 봇 게이트웨이 (WebSocket) 레퍼런스
source: https://developers.kakao.com/docs/ko/bot/gateway
retrieved: 2026-10-27
related: kakaotalk-bot-rest-api.md (콜백 답장), kakaotalk-bot-webhook.md (대안 수신 방식)
purpose: 게이트웨이 연결·인증·유지·재연결 구현과 DISPATCH 이벤트 페이로드 파싱에 참조
---

# 카카오톡 봇 게이트웨이 레퍼런스

> 원문의 필드 명세, 제약, 예제를 빠짐없이 옮겼습니다. 코드는 원문 그대로입니다. 원문에 없는 내용은 `[NOTE]`로 표시했습니다.

## 0. 핵심 값 요약

| 항목 | 값 |
|---|---|
| 연결 URL | `wss://bot-gateway.kakao.com/gateway` |
| 인증 | IDENTIFY의 `d.token`에 봇 인증 토큰 |
| HEARTBEAT 주기 | HELLO의 `d.heartbeat_interval` (ms, 기본 **41250**). 이보다 약간 짧게 전송 |
| 무응답 끊김 | 마지막 HEARTBEAT 후 **90초** 이상 없으면 서버가 `close(4009)` |
| 이벤트 버퍼 | 연결별 최근 **100개** 이벤트만 보관 |
| 재시도 간격 | 지수 백오프 1초 → 2초 → 4초 → … 최대 **30초** |
| 콜백 토큰 만료 | **5분** |
| 답장 방법 | 웹소켓이 아니라 **메시지 콜백 API** (`POST https://kapi.kakao.com/v1/bot/callback`) |

### 이벤트 페이로드에서 자주 쓰는 값 (빠른 참조)

| 필요한 값 | 위치 |
|---|---|
| 이벤트 종류 | `payload.t` |
| 시퀀스 번호 (RESUME용) | `payload.s` |
| 메시지 텍스트 | `payload.d.content` (MESSAGE_CREATE) |
| 발화자 키 | `payload.d.botUserKey` (MESSAGE_CREATE) |
| 채팅방 키 | `payload.d.botGroupKey` (모든 이벤트) |
| 채널채팅 여부 | `payload.d.isChannelChatroom` (MESSAGE_CREATE) |
| 콜백 토큰 | `payload.d.callbackToken` (MESSAGE_CREATE, ENTRANCE, CHAT_JOIN, AD_REWARD에만. 없을 수 있음) |
| 초대한 사용자 | `payload.d.inviter.botUserKey` (ENTRANCE) |
| 입장한 사용자 | `payload.d.user.botUserKey` (CHAT_JOIN) |
| 광고 시청자 | `payload.d.viewer.botUserKey` (AD_REWARD) |
| 세션 ID (RESUME용) | READY의 `d.session_id` |

## 1. 시작하기 전에

- 앱 관리 페이지에서 봇을 생성합니다.
- 웹소켓 연결을 유지할 수 있는 **상시 실행 환경**(워커, 데몬, 컨테이너 등)을 준비합니다.
- **웹훅 URL이 등록되어 있으면 게이트웨이를 쓸 수 없습니다.** 웹훅이 있으면 삭제합니다.

## 2. 웹소켓 프로토콜 흐름

```
봇 ──connect──▶ wss://bot-gateway.kakao.com/gateway
봇 ◀── HELLO (op=10, d.heartbeat_interval)
봇 ──▶ IDENTIFY (op=2, d.token)            ※ 재연결 시 RESUME (op=6) 가능
봇 ◀── READY (op=3, d.session_id, d.bot.id)
── 이후 병행 ──
봇 ──▶ HEARTBEAT (op=1)  (주기 반복)
봇 ◀── HEARTBEAT_ACK (op=11)
봇 ◀── DISPATCH (op=0, s, t, d)  (이벤트 발생 시마다)
```

### 2.1 연결 및 인증

1. `wss://bot-gateway.kakao.com/gateway`로 웹소켓을 연결합니다.
2. HELLO를 받으면 `d.heartbeat_interval`을 저장합니다.
3. IDENTIFY로 인증합니다. `d.token`에 봇 인증 토큰을 넣습니다. **READY를 받기 전에는 DISPATCH가 오지 않습니다.**
4. READY의 `d.session_id`를 저장합니다.
5. 이후 연결 유지와 이벤트 수신을 함께 진행합니다.

### 2.2 연결 유지

- `heartbeat_interval`(기본 41250ms)보다 약간 짧은 주기로 HEARTBEAT를 반복 전송합니다.
- 서버는 HEARTBEAT_ACK로 응답합니다. 따로 처리할 필요는 없습니다.
- 마지막 HEARTBEAT 후 90초 이상 아무것도 없으면 서버가 `close(4009)`로 연결을 끊습니다.
- 클라이언트도 HEARTBEAT_ACK가 오지 않는 것을 감지해 재연결하는 것을 권장합니다.

### 2.3 채팅방 이벤트 수신

1. `op`가 0인지 확인합니다.
2. `s`를 매번 저장합니다. (재연결 시 RESUME의 `d.seq`로 사용)
3. `t`로 분기해서 `d`를 처리합니다.
4. `callbackToken`이 있으면 메시지 응답으로 이어갑니다.

| 이벤트 (`t`) | 발생 시점 | callbackToken |
|---|---|:-:|
| `MESSAGE_CREATE` | 사용자가 봇에게 메시지를 보낼 때 | 있음 |
| `ENTRANCE` | 봇이 채팅방에 입장했을 때 | 있음 |
| `CHAT_JOIN` | 사용자가 채팅방에 입장했을 때 | 있음 |
| `LEAVE` | 봇이 채팅방에서 퇴장했을 때 | 없음 |
| `AD_REWARD` | 사용자가 광고를 시청해 리워드를 받았을 때 | 있음 |

### 2.4 메시지 응답

카카오톡 서버는 메시지를 전달만 합니다. 답장은 웹소켓이 아니라 **메시지 콜백 API**로 보냅니다.

1. DISPATCH에서 `d.callbackToken`을 꺼냅니다.
2. 응답 내용을 `SkillResponse` 형식으로 만듭니다.
3. 콜백 토큰을 `X-Bot-Callback-Token` 헤더에 넣어 메시지 콜백 API를 호출합니다.

**콜백 토큰**: 메시지 콜백 API 인증에 쓰는 **일회성** 토큰입니다. MESSAGE_CREATE, ENTRANCE, CHAT_JOIN, AD_REWARD의 `d`에 들어 있고, **없으면 답장할 수 없으므로 그 이벤트는 건너뜁니다.** 만료 시간은 **5분**이라 사용자 발화에 5분 안에 응답해야 합니다.

```python
callback_token = payload["d"].get("callbackToken")
if not callback_token:
    return  # 답장 불가 — 건너뜀
```

## 3. 재연결

게이트웨이 방식은 봇이 직접 연결을 복구해야 합니다. READY의 `session_id`와 DISPATCH의 `s`를 저장해 두었다가, 연결이 끊기면 아래 기준으로 RESUME과 새 IDENTIFY 중 하나를 고릅니다.

| Close code | 상황 | 봇이 할 일 |
|---|---|---|
| `1001` | 서버 재시작 | 즉시 RESUME. 실패하면 새 IDENTIFY |
| - | 네트워크만 끊김 | RESUME 먼저 시도, 실패하면 새 IDENTIFY |
| - | session_id와 마지막 s가 있고 세션이 유효 | RESUME |
| `4009` | 세션 만료 (또는 세션 없음) | session_id 초기화 후 새 IDENTIFY |
| `4001` | 인증 실패 | **종료.** 봇 인증 토큰 확인 |
| `4003` | 유효하지 않은 페이로드 | **종료.** 전송 데이터 점검 |
| `4004` | 다른 연결로 대체됨 | **종료.** 같은 봇이 중복 연결되었는지 확인 |

**주의 사항**

- **이벤트 버퍼**: 연결별로 최근 100개 이벤트만 보관합니다. 봇이 오래 멈췄다가 RESUME하면 그 사이 이벤트는 복구되지 않을 수 있습니다.
- **재시도 간격**: 연결이 반복해서 끊기면 지수 백오프(1초 → 2초 → 4초 → … 최대 30초)를 적용합니다.

> [NOTE] 아래 원문 예제 코드는 고정 3초(`RECONNECT_BACKOFF_SEC = 3.0`)로 재시도하므로, 문서가 권장하는 지수 백오프와 다릅니다. 운영 코드에서는 백오프를 따로 구현해야 합니다.

## 4. 에코봇 예제 (재연결 포함 전체 예제)

사용자 메시지를 받아 `echo:` 형태로 되돌려 보내는 예제입니다. 원문 소개에는 "재연결은 다루지 않는다"고 되어 있지만, 코드에는 RESUME과 Close code 처리가 들어 있습니다.

- 환경: Python 3.11 이상, uv, `httpx`, `websockets`

```bash
# 1. 환경 변수 설정 (토큰 위치: [제품 설정] > [카카오톡 봇] > [봇])
export BOT_TOKEN="${봇 인증 토큰}"

# 2. 파일 생성 → 아래 코드를 ~/bot-test/gateway_echo_bot.py로 저장
mkdir -p ~/bot-test

# 3. 실행
uv run ~/bot-test/gateway_echo_bot.py
```

`gateway_echo_bot.py`:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "httpx>=0.27",
#     "websockets>=15.0",
# ]
# ///
import asyncio
import json
import logging
import os
import sys
import httpx
import websockets
from websockets.exceptions import ConnectionClosed
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("echobot")
# ── Config ───────────────────────────────────────────────────────────
BOT_TOKEN = os.getenv("BOT_TOKEN")
KAKAO_GW_URL = "wss://bot-gateway.kakao.com/gateway"
KAKAO_API_URL = "https://kapi.kakao.com"
# ── Opcodes ──────────────────────────────────────────────────────────
OP_DISPATCH = 0
OP_HEARTBEAT = 1
OP_IDENTIFY = 2
OP_READY = 3
OP_RESUME = 6
OP_HELLO = 10
OP_HEARTBEAT_ACK = 11
# ── Close Code ───────────────────────────────────────────────────────
CLOSE_SERVER_RESTART = 1001   # Graceful shutdown → RESUME
CLOSE_AUTH_FAILED = 4001      # token 오류 → 중단
CLOSE_INVALID_PAYLOAD = 4003  # 프로토콜 버그 → 중단
CLOSE_REPLACED = 4004         # 중복 연결로 대체됨 → 중단
CLOSE_SESSION_TIMEOUT = 4009  # 세션 만료 → 새 IDENTIFY
RECONNECT_BACKOFF_SEC = 3.0
# ── 메시지 처리 ──────────────────────────────────────────────────────
async def on_message(d: dict) -> None:
    """MESSAGE_CREATE 이벤트를 받아 받은 내용을 그대로 callback으로 돌려준다."""
    content = d.get("content", "")
    callback_token = d.get("callbackToken", "")
    log.info("MESSAGE_CREATE — content=%s", content[:100])
    if not callback_token:
        log.error("callbackToken 누락 — skip")
        return
    await send_callback(callback_token, content)
# ── 봇 callback ──────────────────────────────────────────
async def send_callback(callback_token: str, text: str) -> None:
    """봇 callback 엔드포인트로 카카오 스킬 응답(simpleText)을 전송한다."""
    url = f"{KAKAO_API_URL}/v1/bot/callback"
    body = {
        "skillResponse": {
            "version": "2.0",
            "template": {"outputs": [
                    {"simpleText": {"text": f"echo: {text}"}},
                ]
            },
        },
    }
    headers = {
        "X-Bot-Callback-Token": callback_token,
        "Authorization": f"KakaoAK {BOT_TOKEN}"
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=body, headers=headers)
    if resp.status_code != 200:
        log.error("callback failed — %d %s", resp.status_code, resp.text)
# ── 세션 상태 ────────────────────────────────────────────────────────
class Session:
    """RESUME에 필요한 session_id와 마지막으로 받은 시퀀스(seq)를 보관한다."""
    def __init__(self) -> None:
        self.session_id: str | None = None
        self.last_seq: int = 0
    def can_resume(self) -> bool:
        return self.session_id is not None
    def reset(self) -> None:
        self.session_id = None
        self.last_seq = 0
# ── WebSocket 게이트웨이 ─────────────────────────────────────────────
async def gateway_loop(session: Session) -> None:
    """게이트웨이에 한 번 연결해 핸드셰이크 후 heartbeat·수신 루프를 동시에 돈다."""
    log.info("connecting to %s", KAKAO_GW_URL)
    async with websockets.connect(KAKAO_GW_URL) as ws:
        # 1. HELLO 수신 — heartbeat_interval 확인
        hello = json.loads(await ws.recv())
        heartbeat_interval = hello["d"]["heartbeat_interval"] / 1000.0
        if session.can_resume():
            # 재연결: RESUME으로 세션 복구
            log.info("RESUME — session=%s, seq=%d", session.session_id, session.last_seq)
            await ws.send(json.dumps({"op": OP_RESUME, "d": {
                "token": BOT_TOKEN,
                "session_id": session.session_id,
                "seq": session.last_seq,
            }}))
        else:
            # 최초 연결: IDENTIFY → READY
            await ws.send(json.dumps({"op": OP_IDENTIFY, "d": {
                "token": BOT_TOKEN,
            }}))
            ready = json.loads(await ws.recv())
            session.session_id = ready["d"]["session_id"]
            session.last_seq = 0
            log.info("READY — bot id=%s, session=%s",
                     ready["d"]["bot"]["id"], session.session_id)
        # 2. heartbeat + 이벤트 수신을 동시에 실행
        await asyncio.gather(
            _heartbeat(ws, heartbeat_interval),
            _receive(ws, session),
        )
async def _heartbeat(ws, interval: float) -> None:
    while True:
        await asyncio.sleep(interval)
        await ws.send(json.dumps({"op": OP_HEARTBEAT}))
async def _receive(ws, session: Session) -> None:
    async for raw in ws:
        payload = json.loads(raw)
        if payload.get("s") is not None:
            session.last_seq = payload["s"]
        if payload.get("op") == OP_DISPATCH and payload.get("t") == "MESSAGE_CREATE":
            await on_message(payload["d"])
def _should_resume(code: int | None) -> bool:
    if code in (CLOSE_AUTH_FAILED, CLOSE_INVALID_PAYLOAD, CLOSE_REPLACED):
        log.error("close %s — 재연결 중단 (프로토콜/인증 오류)", code)
        raise SystemExit(1)
    if code == CLOSE_SESSION_TIMEOUT:
        return False
    return True
async def run(session: Session) -> None:
    while True:
        try:
            await gateway_loop(session)
        except ConnectionClosed as e:
            code = e.rcvd.code if e.rcvd else None
            reason = e.rcvd.reason if e.rcvd else ""
            log.warning("connection closed — code=%s reason=%s", code, reason)
            if not _should_resume(code):
                session.reset()
        except OSError as e:
            log.warning("connect failed — %s", e)
        log.info("reconnecting in %.1fs …", RECONNECT_BACKOFF_SEC)
        await asyncio.sleep(RECONNECT_BACKOFF_SEC)
async def main():
    if not BOT_TOKEN:
        log.error("BOT_TOKEN 환경변수를 설정하세요")
        sys.exit(1)
    log.info("echo bot starting — gateway=%s", KAKAO_GW_URL)
    await run(Session())
if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[echobot] stopped")
```

실행에 성공하면 READY 로그가 나옵니다. 이 상태에서 카카오톡 봇 채널로 메시지를 보내면 `echo: {원문}`으로 답장이 옵니다.

```
2026-07-08 10:25:14,749 INFO READY — bot id=6a3e0dde54aeda47652b79c6, session=sess_ec0ad2ce
```

연결에 실패하면 웹훅 URL이 등록되어 있는지 확인합니다.

## 5. 프로토콜 레퍼런스

### 5.1 프레임 공통 구조

모든 프레임은 JSON입니다. 받은 뒤 `op` 값으로 분기합니다. `null` 필드는 직렬화할 때 빠집니다.

| 필드 | 타입 | 포함 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | 프레임 종류 (Opcode) |
| `s` | Integer | X | 시퀀스 번호. **DISPATCH에만** 포함. 연결마다 1부터 증가하고, 새 IDENTIFY 연결이면 1부터 다시 시작 |
| `t` | String | X | 이벤트 타입. **DISPATCH에만** 포함 |
| `d` | JSON | X | Opcode별 데이터 |

```json
{ "op": 0, "s": 1, "t": "MESSAGE_CREATE", "d": { ... } }
```

### 5.2 Opcode

| op | 이름 | 방향 | 설명 |
|---|---|---|---|
| 0 | `DISPATCH` | 서버 → 봇 | 이벤트 전달 (s, t, d 포함) |
| 1 | `HEARTBEAT` | 봇 → 서버 | 연결 유지 ping |
| 2 | `IDENTIFY` | 봇 → 서버 | 최초 인증 |
| 3 | `READY` | 서버 → 봇 | IDENTIFY 성공 응답 |
| 6 | `RESUME` | 봇 → 서버 | 세션 재개 |
| 10 | `HELLO` | 서버 → 봇 | 연결 직후 전송 (heartbeat_interval) |
| 11 | `HEARTBEAT_ACK` | 서버 → 봇 | HEARTBEAT 응답 |

### 5.3 HELLO (op=10, 서버 → 봇)

| 필드 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | `10` 고정 |
| `d.heartbeat_interval` | Integer | O | HEARTBEAT 전송 주기 (ms, 기본 41250) |

```json
{ "op": 10, "d": { "heartbeat_interval": 41250 } }
```

### 5.4 IDENTIFY (op=2, 봇 → 서버)

| 필드 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | `2` 고정 |
| `d.token` | String | O | 봇 인증 토큰 |

```json
{ "op": 2, "d": { "token": "${BOT_TOKEN}" } }
```

### 5.5 READY (op=3, 서버 → 봇)

| 필드 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | `3` 고정 |
| `d.session_id` | String | O | 세션 식별자. 재연결 시 RESUME에 사용 |
| `d.bot.id` | String | O | 봇 식별자 |

```json
{ "op": 3, "d": { "session_id": "sess_abc12345", "bot": { "id": "69faff070249322a44bff744" } } }
```

### 5.6 HEARTBEAT (op=1) / HEARTBEAT_ACK (op=11)

```json
{ "op": 1 }
```
```json
{ "op": 11 }
```

### 5.7 RESUME (op=6, 봇 → 서버)

| 필드 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | `6` 고정 |
| `d.token` | String | O | 봇 인증 토큰 |
| `d.session_id` | String | O | 이전 READY의 `d.session_id` |
| `d.seq` | Integer | O | 마지막으로 받은 DISPATCH의 `s` |

```json
{ "op": 6, "d": { "token": "${BOT_TOKEN}", "session_id": "sess_abc12345", "seq": 5 } }
```

> [NOTE] 원문에는 RESUME 성공 시 서버가 어떤 프레임으로 응답하는지 나와 있지 않습니다. 원문 예제 코드도 RESUME을 보낸 뒤 응답을 기다리지 않고 바로 수신 루프로 들어갑니다.

### 5.8 DISPATCH (op=0, 서버 → 봇)

| 필드 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | `0` 고정 |
| `s` | Integer | O | 연결마다 1부터 증가하는 시퀀스 번호. 매번 저장 |
| `t` | Enum | O | `MESSAGE_CREATE` / `ENTRANCE` / `CHAT_JOIN` / `LEAVE` / `AD_REWARD` |
| `d` | JSON | O | 이벤트별 페이로드 (`t`에 따라 구성이 다름) |

#### MESSAGE_CREATE

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `id` | Long | O | 메시지 구분키 |
| `content` | String | O | 메시지 본문 |
| `timestamp` | String | O | 메시지 수신 시각 (ISO-8601) |
| `isChannelChatroom` | Boolean | O | `true`면 채널 채팅방에서 발생한 메시지 |
| `botGroupKey` | String | O | 채팅방 구분키 |
| `botUserKey` | String | O | 발화자 구분키 |
| `callbackToken` | String | X | 메시지 콜백 API 호출에 필요한 인증 토큰 |

```json
{
  "op": 0,
  "s": 1,
  "t": "MESSAGE_CREATE",
  "d": {
    "id": 558185822630215770,
    "content": "안녕하세요",
    "timestamp": "2026-06-09T12:34:56.789Z",
    "isChannelChatroom": false,
    "botGroupKey": "bgk_xxx",
    "botUserKey": "buk_xxx",
    "callbackToken": "cb_token_xxx"
  }
}
```

> [NOTE] `id`는 JavaScript `Number`의 안전 범위(2^53)를 넘는 값입니다. JS/TS에서 파싱하면 정밀도가 손실되므로 BigInt 파서를 쓰거나 문자열로 다뤄야 합니다. Java는 `long`을 쓰면 됩니다.

#### ENTRANCE (봇 입장)

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `botGroupKey` | String | O | 채팅방 구분키 |
| `inviter.botUserKey` | String | O | 봇을 초대한 사용자 구분키 |
| `params` | JSON | O | 입장 관련 부가 파라미터 |
| `timestamp` | String | O | 이벤트 발생 시각 (ISO-8601) |
| `callbackToken` | String | X | 콜백 API 인증 토큰 |

```json
{
  "op": 0,
  "s": 2,
  "t": "ENTRANCE",
  "d": {
    "botGroupKey": "bgk_xxx",
    "inviter": { "botUserKey": "buk_xxx" },
    "params": {},
    "timestamp": "2026-06-09T12:34:56.789Z",
    "callbackToken": "cb_token_xxx"
  }
}
```

#### CHAT_JOIN (사용자 입장)

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `botGroupKey` | String | O | 채팅방 구분키 |
| `user.botUserKey` | String | O | 입장한 사용자 구분키 |
| `timestamp` | String | O | 이벤트 발생 시각 (ISO-8601) |
| `callbackToken` | String | X | 콜백 API 인증 토큰 |

```json
{
  "op": 0,
  "s": 3,
  "t": "CHAT_JOIN",
  "d": {
    "botGroupKey": "bgk_xxx",
    "user": { "botUserKey": "buk_xxx" },
    "timestamp": "2026-06-09T12:34:56.789Z",
    "callbackToken": "cb_token_xxx"
  }
}
```

#### LEAVE (봇 퇴장)

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `botGroupKey` | String | O | 채팅방 구분키 |
| `timestamp` | String | O | 이벤트 발생 시각 (ISO-8601) |

```json
{
  "op": 0,
  "s": 4,
  "t": "LEAVE",
  "d": { "botGroupKey": "bgk_xxx", "timestamp": "2026-06-09T12:34:56.789Z" }
}
```

#### AD_REWARD (광고 리워드)

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `botGroupKey` | String | O | 채팅방 구분키 |
| `viewer.botUserKey` | String | O | 광고를 시청한 사용자 구분키 |
| `params` | JSON | O | 광고 리워드 관련 부가 파라미터 |
| `timestamp` | String | O | 이벤트 발생 시각 (ISO-8601) |
| `callbackToken` | String | X | 콜백 API 인증 토큰 |

```json
{
  "op": 0,
  "s": 5,
  "t": "AD_REWARD",
  "d": {
    "botGroupKey": "bgk_xxx",
    "viewer": { "botUserKey": "buk_xxx" },
    "params": {},
    "timestamp": "2026-06-09T12:34:56.789Z",
    "callbackToken": "cb_token_xxx"
  }
}
```

### 5.9 Close code

| Code | 의미 | 대응 |
|---|---|---|
| `1001` | 서버 재시작 (Graceful shutdown) | RESUME |
| `4001` | 인증 실패 (토큰 누락 또는 오류) | 중단 |
| `4003` | 유효하지 않은 페이로드 | 중단 |
| `4004` | 다른 연결로 대체됨 (중복 IDENTIFY) | 중단 |
| `4009` | 세션 만료 | 새 IDENTIFY |

## 6. 타입 정의 (TypeScript)

```ts
type GatewayFrame =
  | { op: 10; d: { heartbeat_interval: number } }                         // HELLO
  | { op: 2;  d: { token: string } }                                      // IDENTIFY
  | { op: 3;  d: { session_id: string; bot: { id: string } } }            // READY
  | { op: 1 }                                                             // HEARTBEAT
  | { op: 11 }                                                            // HEARTBEAT_ACK
  | { op: 6;  d: { token: string; session_id: string; seq: number } }     // RESUME
  | DispatchFrame;                                                        // op 0

type DispatchFrame =
  | { op: 0; s: number; t: "MESSAGE_CREATE"; d: MessageCreate }
  | { op: 0; s: number; t: "ENTRANCE";       d: Entrance }
  | { op: 0; s: number; t: "CHAT_JOIN";      d: ChatJoin }
  | { op: 0; s: number; t: "LEAVE";          d: Leave }
  | { op: 0; s: number; t: "AD_REWARD";      d: AdReward };

interface MessageCreate {
  id: string | bigint;        // 원문 타입 Long (JS Number 범위 초과 주의)
  content: string;
  timestamp: string;          // ISO-8601
  isChannelChatroom: boolean;
  botGroupKey: string;
  botUserKey: string;
  callbackToken?: string;
}
interface Entrance { botGroupKey: string; inviter: { botUserKey: string }; params: Record<string, unknown>; timestamp: string; callbackToken?: string }
interface ChatJoin { botGroupKey: string; user: { botUserKey: string }; timestamp: string; callbackToken?: string }
interface Leave    { botGroupKey: string; timestamp: string }
interface AdReward { botGroupKey: string; viewer: { botUserKey: string }; params: Record<string, unknown>; timestamp: string; callbackToken?: string }

const CloseCode = { SERVER_RESTART: 1001, AUTH_FAILED: 4001, INVALID_PAYLOAD: 4003, REPLACED: 4004, SESSION_TIMEOUT: 4009 } as const;
```

## 7. 구현 체크리스트

- [ ] HELLO를 받은 뒤 IDENTIFY를 보내고, READY의 `session_id`를 저장하는가
- [ ] HEARTBEAT를 `heartbeat_interval`보다 약간 짧게 보내는가 (90초 무응답이면 4009)
- [ ] HEARTBEAT_ACK가 오지 않는 것을 감지해 재연결하는가
- [ ] 모든 DISPATCH의 `s`를 저장하는가
- [ ] Close code별로 RESUME, 새 IDENTIFY, 종료를 나눠 처리하는가 (4001·4003·4004는 재시도 금지)
- [ ] 재시도에 지수 백오프(최대 30초)를 적용하는가
- [ ] `callbackToken`이 없는 이벤트(LEAVE 등)는 답장하지 않는가
- [ ] 콜백 토큰을 5분 안에 **한 번만** 쓰는가 (재사용하면 -881)
- [ ] 같은 봇을 여러 프로세스에서 동시에 연결하지 않는가 (4004)
- [ ] 웹훅 URL이 등록되어 있지 않은가
