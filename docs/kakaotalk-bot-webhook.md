---
title: 카카오톡 봇 웹훅 (HTTP) 레퍼런스
source: https://developers.kakao.com/docs/ko/bot/webhook
retrieved: 2026-10-27
related: kakaotalk-bot-gateway.md (이벤트 d 페이로드 명세), kakaotalk-bot-setup.md (웹훅 등록)
purpose: 게이트웨이 대신 HTTP 웹훅으로 이벤트를 받는 서버를 구현할 때 참조
---

# 카카오톡 봇 웹훅 레퍼런스

> 코드는 원문 그대로입니다. 원문에 없는 내용은 `[NOTE]`로 표시했습니다.

## 0. 핵심 요약

| 항목 | 값 |
|---|---|
| 방향 | 카카오톡 서버 → 봇 서버 (`POST`) |
| URL | 앱 관리 > [카카오톡 봇] > [봇] > [웹훅]에 등록한 URL (**HTTPS, 공개 URL만**) |
| 필수 응답 | **1초 이내** HTTP **2xx**, 본문 없음 (예: `204 No Content`) |
| 요청 검증 | 웹훅 등록 시 설정한 **커스텀 헤더**(최대 3개)로 확인 |
| 본문 | 게이트웨이 DISPATCH와 같은 `{op, t, d}` 구조 (`s`는 없음) |
| 답장 | 2xx 응답 뒤 **비동기로** 메시지 콜백 API 호출 (콜백 토큰 5분 안에) |
| 게이트웨이와 관계 | 웹훅 URL을 등록하면 게이트웨이를 쓸 수 없음 (둘 중 하나만) |

## 1. 등록 방법

자세한 화면 순서는 kakaotalk-bot-setup.md의 '웹훅'에 있습니다.

1. 앱 관리 페이지 > **[제품 설정] > [카카오톡 봇] > [봇]** > **[웹훅 등록]**
2. **웹훅 URL**: 이벤트를 받을 URL. 공개 URL만, **HTTPS만** 지원, 메서드는 POST 고정
3. **헤더**: 웹훅 인증용 커스텀 헤더, **최대 3개**
4. 게이트웨이로 돌아가려면 [삭제]로 웹훅을 지웁니다.

## 2. 요청 검증 (서명 검증)

원문에는 **HMAC 서명 같은 별도 서명 검증 방식이 없습니다.** 검증 수단은 웹훅 등록 때 직접 정한 **커스텀 헤더**뿐입니다.

- 등록: 헤더 이름과 값을 직접 정합니다 (예: `X-Bot-Secret: <임의의 긴 랜덤 문자열>`).
- 수신: 요청에 그 헤더가 있고 값이 맞는지 비교합니다. 다르면 거부합니다.

> [NOTE] 원문에는 검증에 실패했을 때 어떤 상태 코드를 돌려줘야 하는지 나와 있지 않습니다. 일반적으로 `401`이나 `403`을 쓰고, 비교는 타이밍 공격을 막는 상수 시간 비교(Python `hmac.compare_digest`, Java `MessageDigest.isEqual`)로 하는 편이 안전합니다. 원문 예제 코드에는 헤더 검증이 들어 있지 않습니다.

## 3. 채팅방 이벤트 웹훅 명세

| 메서드 | URL | 필수 응답 | 인증 |
|---|---|---|---|
| `POST` | 등록한 웹훅 URL | HTTP 2xx | 웹훅 설정에서 등록한 커스텀 헤더 |

사전 요구 사항: 봇 생성, 웹훅 URL 등록, 봇 인증 토큰

### 주의 사항

- 웹훅을 받은 봇 서버는 **이벤트 처리를 시작하기 전에** 1초 이내로 2xx 응답을 보내야 합니다.
- 웹훅 응답(204)은 **수신 확인용**입니다. 답장은 `MESSAGE_CREATE`처럼 `callbackToken`이 있는 이벤트에만 메시지 콜백 API로 보낼 수 있습니다. `LEAVE`처럼 `callbackToken`이 없는 이벤트는 수신 확인만 하면 됩니다.
- `callbackToken`이 있으면 만료(5분) 전에 메시지 콜백 API를 호출해야 합니다.

### 요청 헤더

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `Content-Type` | String | O | `application/json` |
| `${CUSTOM_HEADER}` | String | X | 웹훅 설정 때 등록한 커스텀 헤더. 요청이 카카오톡 서버에서 왔는지 검증할 때 사용 |

### 요청 본문

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `op` | Integer | O | 프레임 종류 (게이트웨이 > Opcode, 실제로는 `0` = DISPATCH) |
| `t` | String | O | 이벤트 종류: `MESSAGE_CREATE` / `ENTRANCE` / `CHAT_JOIN` / `LEAVE` / `AD_REWARD` |
| `d` | JSON | O | 이벤트별 페이로드. 구성은 kakaotalk-bot-gateway.md 5.8과 같음 |

### 응답

- 웹훅 요청을 받은 뒤 **1초 이내** HTTP 2xx. **본문 없음.** 모든 이벤트에 공통입니다.
- 메시지 콜백 API 호출은 웹훅 응답 뒤에 **비동기로** 처리해도 됩니다.

```
HTTP/1.1 204 No Content
```

### 예제: 카카오톡 서버 → 봇 서버 요청

```bash
curl -v -X POST "${WEBHOOK_URL}" \
  -H "Content-Type: application/json" \
  -H "${CUSTOM_HEADER_NAME}: ${CUSTOM_HEADER_VALUE}" \
  -d '{
    "op": 0,
    "t": "MESSAGE_CREATE",
    "d": {
      "id": 558185822630215770,
      "content": "안녕하세요",
      "isChannelChatroom": false,
      "botGroupKey": "bgk_xxx",
      "botUserKey": "buk_xxx",
      "timestamp": "2026-06-09T12:34:56.789Z",
      "callbackToken": "cb_token_xxx"
    }
  }'
```

### 예제: 2xx 응답 뒤 콜백 API로 답장

```bash
curl -X POST "https://kapi.kakao.com/v1/bot/callback" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}" \
  -H "X-Bot-Callback-Token: ${CALLBACK_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "skillResponse": {
      "version": "2.0",
      "template": {
        "outputs": [
          { "simpleText": { "text": "처리가 완료되었습니다." } }
        ]
      }
    }
  }'
```

## 4. 에코봇 예제 (FastAPI)

`MESSAGE_CREATE`만 처리합니다. ENTRANCE, CHAT_JOIN, LEAVE는 다루지 않습니다. 이 예제로 다음을 확인할 수 있습니다.

- 등록한 웹훅 URL로 DISPATCH 이벤트가 도착하는지
- 204 수신 확인 뒤 메시지 콜백 API로 답장이 가는지
- 카카오톡에 `echo: {원문}` 형태로 메시지가 오는지

환경: Python 3.11 이상, uv, `fastapi`, `uvicorn`, `httpx`

```bash
# 1. 환경 변수 설정
export BOT_TOKEN="${봇 인증 토큰}"
export WEBHOOK_PORT=8000

# 2. 파일 생성 → 아래 코드를 ~/bot-test/webhook_echo_bot.py로 저장
mkdir -p ~/bot-test

# 3. 실행
uv run ~/bot-test/webhook_echo_bot.py
```

등록한 웹훅 URL(예: `https://your-host/webhook`)로 카카오톡 서버가 DISPATCH를 POST합니다.

`webhook_echo_bot.py`:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "fastapi>=0.115",
#     "uvicorn>=0.30",
#     "httpx>=0.27",
# ]
# ///
import logging
import os
import sys
import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("echobot")
BOT_TOKEN = os.getenv("BOT_TOKEN")
WEBHOOK_PORT = int(os.getenv("WEBHOOK_PORT", "8000"))
KAKAO_API_URL = "https://kapi.kakao.com"
OP_DISPATCH = 0
app = FastAPI()
@app.post("/webhook")
async def webhook(request: Request) -> Response:
    """게이트웨이가 발송한 DISPATCH 이벤트를 받아 MESSAGE_CREATE만 처리한다."""
    payload = await request.json()
    op, t, d = payload.get("op"), payload.get("t"), payload.get("d", {})
    if op == OP_DISPATCH and t == "MESSAGE_CREATE":
        content = d.get("content", "")
        callback_token = d.get("callbackToken", "")
        log.info("MESSAGE_CREATE — content=%s", content[:100])
        if callback_token:
            await send_callback(callback_token, content)
        else:
            log.error("callbackToken 누락 — skip")
    return Response(status_code=204)
async def send_callback(callback_token: str, text: str) -> None:
    url = f"{KAKAO_API_URL}/v1/bot/callback"
    body = {
        "skillResponse": {
            "version": "2.0",
            "template": {"outputs": [
                {"simpleText": {"text": f"echo: {text}"}},
            ]},
        },
    }
    headers = {
        "X-Bot-Callback-Token": callback_token,
        "Authorization": f"KakaoAK {BOT_TOKEN}",
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=body, headers=headers)
    if resp.status_code != 200:
        log.error("callback failed — %d %s", resp.status_code, resp.text)
if __name__ == "__main__":
    if not BOT_TOKEN:
        log.error("BOT_TOKEN 환경변수를 설정하세요")
        sys.exit(1)
    log.info("webhook server listening on port %d", WEBHOOK_PORT)
    uvicorn.run(app, host="0.0.0.0", port=WEBHOOK_PORT)
```

> [NOTE] 원문 예제와 주의 사항이 서로 맞지 않는 부분
> 1. 예제는 `await send_callback(...)`이 끝난 **뒤에** 204를 돌려줍니다. 콜백 API가 느리면 "1초 이내 2xx" 규칙을 어길 수 있습니다. 운영 코드에서는 FastAPI `BackgroundTasks`나 `asyncio.create_task`로 콜백을 응답 뒤로 미뤄야 합니다.
> 2. 커스텀 헤더 검증이 없습니다.
> 3. 로컬에서 테스트하려면 공개 HTTPS URL이 필요합니다(예: 터널링 도구). 원문에는 이 부분에 대한 안내가 없습니다.

## 5. 운영용 핸들러 패턴 (원문 규칙 반영, [NOTE] 원문에 없는 코드)

```python
import hmac, os
from fastapi import BackgroundTasks, FastAPI, Request, Response

WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]          # 웹훅 등록 때 커스텀 헤더 값으로 넣은 값
app = FastAPI()

@app.post("/webhook")
async def webhook(request: Request, bg: BackgroundTasks) -> Response:
    if not hmac.compare_digest(request.headers.get("X-Bot-Secret", ""), WEBHOOK_SECRET):
        return Response(status_code=401)
    payload = await request.json()
    d = payload.get("d", {})
    if payload.get("op") == 0 and d.get("callbackToken"):
        bg.add_task(handle_event, payload["t"], d)       # 응답 후 실행
    return Response(status_code=204)                    # 1초 이내 2xx
```

## 6. 구현 체크리스트

- [ ] 웹훅 URL이 공개 HTTPS인가
- [ ] 커스텀 헤더로 요청 출처를 검증하는가
- [ ] 이벤트 처리 전에 **1초 이내** 2xx(본문 없음)로 응답하는가
- [ ] 콜백 API 호출을 응답 뒤 비동기로 처리하는가
- [ ] `callbackToken`이 없는 이벤트(LEAVE)는 수신 확인만 하는가
- [ ] 콜백 토큰을 5분 안에 한 번만 쓰는가
- [ ] [NOTE] 원문에는 재전송이나 중복 전달에 대한 언급이 없습니다. 필요하면 `d.id`(MESSAGE_CREATE)로 중복을 걸러냅니다.
