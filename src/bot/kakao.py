"""카카오톡 봇 REST API: 메시지 콜백 호출 + SkillResponse 빌더 + 카톡용 텍스트 정리·분할.

기준 문서: docs/kakaotalk-bot-rest-api.md, docs/kakaotalk-bot-error-codes.md
- 빌더는 글자 수·개수 제한을 넘기면 예외 대신 잘라낸다 (심사 중 -878로 답장이 통째로 실패하는 것보다 낫다).
- 콜백 토큰은 일회용이다. 재시도는 '요청이 서버에 닿지 않았을 가능성이 있는 경우'에만 1회.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger("bot.kakao")

API_BASE = "https://kapi.kakao.com"

# ── 제한값 (문서 기준) ──────────────────────────────────────────────
MAX_OUTPUTS = 3
MAX_QUICK_REPLIES = 10
SIMPLE_TEXT_MAX = 1000
SIMPLE_TEXT_FOLD = 500           # 이 길이를 넘으면 카톡에서 '전체 보기'로 접힌다
# 대회 심사 기준 (plan/problem.md A): 말풍선당 500자 초과면 평가 제외, 말풍선 수·글자 수는 적을수록 유리.
# LLM 답변(text_response)에는 아래 값을 쓴다. 450자는 500자 기준에 여유를 둔 값.
REPLY_TEXT_MAX = 450
REPLY_BUBBLES_MAX = 2
BUTTON_LABEL_MAX = 14
BUTTON_LABEL_MAX_HORIZONTAL = 8  # 가로 2개 배치 시
# [NOTE] 퀵리플라이 label 길이 제한은 문서에 없다. 버튼과 같은 14자로 자른다.
# [NOTE] 채널채팅 퀵리플라이 실측 (2026-10-29): 문서 형식 그대로 보내고 콜백도 200/errorCount 0이지만
#   PC·모바일 모두 화면에 표시되지 않았다 (에코·LLM, 1개·3개 모두). 원인 미상.
#   → 퀵리플라이에 의존하지 않는다. 메뉴 버튼이 필요하면 카드 버튼(PC·모바일 모두 표시 확인됨)을 쓴다.
QUICK_REPLY_LABEL_MAX = 14
CARD_TITLE_MAX = 50
BASIC_CARD_DESC_MAX = 230
TEXT_CARD_TOTAL_MAX = 400        # 단일형 textCard: title 포함
LIST_CARD_ITEMS_MAX = 5
CARD_BUTTONS_VERTICAL_MAX = 3
CARD_BUTTONS_HORIZONTAL_MAX = 2
ALT_TEXT_MAX = 50

MORE_SUFFIX = "\n\n(더 필요하시면 말씀해 주세요)"
EMPTY_FALLBACK = "답변을 만들지 못했어요. 다시 한 번 말씀해 주시겠어요?"


def truncate(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: max(n - 1, 0)] + "…"


# ── 빌더 ───────────────────────────────────────────────────────────
def text(t: str) -> dict:
    return {"simpleText": {"text": truncate(t.strip() or EMPTY_FALLBACK, SIMPLE_TEXT_MAX)}}


def image(url: str, alt: str = "") -> dict:
    d: dict[str, Any] = {"imageUrl": url}
    if alt:
        d["altText"] = truncate(alt, ALT_TEXT_MAX)
    return {"simpleImage": d}


def button(
    label: str,
    *,
    action: str = "message",
    message_text: str | None = None,
    url: str | None = None,
    phone: str | None = None,
) -> dict:
    """action: message / webLink / phone / share / operator (채널채팅 기준)."""
    b: dict[str, Any] = {"action": action, "label": truncate(label, BUTTON_LABEL_MAX)}
    if action == "message":
        b["messageText"] = message_text or label
    elif action == "webLink":
        if not url:
            raise ValueError("webLink 버튼에는 url이 필요합니다")
        b["webLinkUrl"] = url
    elif action == "phone":
        if not phone:
            raise ValueError("phone 버튼에는 phone이 필요합니다")
        b["phoneNumber"] = phone
    return b


def _fit_buttons(buttons: list[dict] | None, layout: str | None) -> tuple[list[dict], str | None]:
    """카드 버튼 개수·라벨 길이 맞추기. 가로 2개면 라벨 8자."""
    buttons = list(buttons or [])
    if layout == "horizontal":
        buttons = buttons[:CARD_BUTTONS_HORIZONTAL_MAX]
        if len(buttons) == 2:
            buttons = [{**b, "label": truncate(b["label"], BUTTON_LABEL_MAX_HORIZONTAL)} for b in buttons]
    else:
        buttons = buttons[:CARD_BUTTONS_VERTICAL_MAX]
    return buttons, layout


def _card_common(card: dict, buttons: list[dict] | None, layout: str | None) -> dict:
    # 문서상 buttons는 필수. 빈 배열도 허용됨을 실제 채널채팅에서 확인 (2026-10-29, textCard).
    card["buttons"], layout = _fit_buttons(buttons, layout)
    if layout:
        card["buttonLayout"] = layout
    return card


def text_card(title: str, description: str, buttons: list[dict] | None = None,
              layout: str | None = None) -> dict:
    title = truncate(title, CARD_TITLE_MAX)
    description = truncate(description, max(TEXT_CARD_TOTAL_MAX - len(title), 0))
    return {"textCard": _card_common({"title": title, "description": description}, buttons, layout)}


def basic_card(title: str, description: str, image_url: str, buttons: list[dict] | None = None,
               layout: str | None = None, fixed_ratio: bool = False) -> dict:
    card = {
        "title": truncate(title, CARD_TITLE_MAX),
        "description": truncate(description, BASIC_CARD_DESC_MAX),
        "thumbnail": {"imageUrl": image_url, **({"fixedRatio": True} if fixed_ratio else {})},
    }
    return {"basicCard": _card_common(card, buttons, layout)}


def list_item(title: str, description: str = "", *, message_text: str | None = None,
              image_url: str | None = None) -> dict:
    item: dict[str, Any] = {"title": title}
    if description:
        item["description"] = description
    if image_url:
        item["imageUrl"] = image_url
    if message_text:
        item["action"] = "message"
        item["messageText"] = message_text
    return item


def list_card(header: str, items: list[dict], buttons: list[dict] | None = None,
              layout: str | None = None) -> dict:
    card = {"header": {"title": truncate(header, CARD_TITLE_MAX)}, "items": items[:LIST_CARD_ITEMS_MAX]}
    return {"listCard": _card_common(card, buttons, layout)}


def quick_reply(label: str, message_text: str | None = None) -> dict:
    return {
        "label": truncate(label, QUICK_REPLY_LABEL_MAX),
        "action": "message",
        "messageText": message_text or label,
    }


def quick_replies(*labels: str | tuple[str, str]) -> list[dict]:
    """quick_replies("재고 조회", ("주문", "주문하고 싶어요")) 형태."""
    out = []
    for item in labels:
        out.append(quick_reply(*item) if isinstance(item, tuple) else quick_reply(item))
    return out


def skill_response(outputs: list[dict], quick_replies: list[dict] | None = None) -> dict:
    """outputs 1~3개, quickReplies 최대 10개로 맞춘다."""
    if not outputs:
        outputs = [text(EMPTY_FALLBACK)]
    if len(outputs) > MAX_OUTPUTS:
        log.warning("outputs %d개 → %d개로 자름", len(outputs), MAX_OUTPUTS)
        outputs = outputs[:MAX_OUTPUTS]
    template: dict[str, Any] = {"outputs": outputs}
    if quick_replies:
        if len(quick_replies) > MAX_QUICK_REPLIES:
            log.warning("quickReplies %d개 → %d개로 자름", len(quick_replies), MAX_QUICK_REPLIES)
        template["quickReplies"] = quick_replies[:MAX_QUICK_REPLIES]
    return {"version": "2.0", "template": template}


def text_response(answer: str, quick_replies: list[dict] | None = None) -> dict:
    """LLM 답변 → sanitize → REPLY_TEXT_MAX자 이하 말풍선 최대 REPLY_BUBBLES_MAX개로 분할 → SkillResponse."""
    chunks = split_text(sanitize(answer), REPLY_BUBBLES_MAX, REPLY_TEXT_MAX)
    return skill_response([text(c) for c in chunks], quick_replies)


# ── 카톡용 텍스트 정리 ──────────────────────────────────────────────
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _table_row(line: str) -> str:
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return " / ".join(c for c in cells if c)


_ZERO_WIDTH = re.compile("[​-‍⁠﻿]")
# 모델이 드물게 답 앞에 흘리는 내부 토막("thinking…", "antml:…", "reasoning_effort…"). 첫 마침표·줄바꿈까지 잘라낸다.
_STRAY_PREFIX = re.compile(r"^(?:thinking|antml:|reasoning_effort|<\s*thinking)", re.I)


def _strip_stray(text: str) -> str:
    text = _ZERO_WIDTH.sub("", text)
    lines = text.split("\n")
    cleaned: list[str] = []
    for i, line in enumerate(lines):
        st = line.lstrip()
        if _STRAY_PREFIX.match(st):
            # 같은 줄 안에 본문이 이어 붙은 경우(예: "thinking…안내.죄송하지만…") 첫 마침표 뒤부터 살린다
            m = re.search(r"[.。!?]\s*", st)
            rest = st[m.end():] if m else ""
            if rest.strip():
                cleaned.append(rest)
            continue
        cleaned.append(line)
    return "\n".join(cleaned)


def sanitize(md: str) -> str:
    """마크다운 기호를 카톡 평문으로. 카톡은 마크다운을 렌더링하지 않아 기호가 그대로 보인다."""
    if not md:
        return ""
    md = _strip_stray(md)
    out: list[str] = []
    for line in md.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            continue                                   # 코드블록 울타리 제거, 내용은 유지
        if "|" in stripped and _TABLE_SEP.match(stripped):
            continue                                   # 표 구분선 |---|---|
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            continue                                   # 가로줄
        if stripped.startswith("|") and stripped.count("|") >= 2:
            line = _table_row(stripped)
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)   # 제목
        line = re.sub(r"^\s*>\s?", "", line)            # 인용
        line = re.sub(r"^(\s*)[-*+]\s+", r"\1· ", line)  # 글머리표
        out.append(line)
    s = "\n".join(out)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)
    s = re.sub(r"`([^`\n]+)`", r"\1", s)
    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", r"\1 \2", s)   # 이미지
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"\1 (\2)", s)   # 링크
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ── 길이 분할 ──────────────────────────────────────────────────────
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)|(?<=요\.)")


def _hard_pieces(block: str, limit: int, sep: str) -> list[tuple[str, str]]:
    """limit보다 긴 블록을 줄 → 문장 → 글자 단위 순으로 쪼갠다. (조각, 앞 조각과 이을 구분자) 목록."""
    if len(block) <= limit:
        return [(block, sep)]
    for joiner, parts in (
        ("\n", block.split("\n")),
        (" ", _SENTENCE_END.split(block)),
    ):
        parts = [p.strip() for p in parts if p and p.strip()]
        if len(parts) > 1:
            out: list[tuple[str, str]] = []
            for i, p in enumerate(parts):
                out.extend(_hard_pieces(p, limit, sep if i == 0 else joiner))
            return out
    return [(block[i:i + limit], sep if i == 0 else "") for i in range(0, len(block), limit)]


def split_text(t: str, max_bubbles: int = MAX_OUTPUTS, limit: int = SIMPLE_TEXT_MAX) -> list[str]:
    """문단 단위로 묶어 limit 이하 말풍선 최대 max_bubbles개. 넘치면 마지막에 안내 문구."""
    t = (t or "").strip()
    if not t:
        return [EMPTY_FALLBACK]

    units: list[tuple[str, str]] = []  # (조각, 앞 조각과 이을 구분자)
    for para in re.split(r"\n\s*\n", t):
        para = para.strip()
        if not para:
            continue
        units.extend(_hard_pieces(para, limit, "\n\n"))

    chunks: list[str] = []
    cur = ""
    for piece, sep in units:
        candidate = f"{cur}{sep}{piece}" if cur else piece
        if len(candidate) <= limit:
            cur = candidate
        else:
            chunks.append(cur)
            cur = piece
    if cur:
        chunks.append(cur)

    if len(chunks) > max_bubbles:
        chunks = chunks[:max_bubbles]
        last = chunks[-1]
        room = limit - len(MORE_SUFFIX)
        if len(last) > room:
            last = last[: room - 1].rstrip() + "…"
        chunks[-1] = last + MORE_SUFFIX
    return chunks


# ── 콜백 API 클라이언트 ─────────────────────────────────────────────
RETRYABLE_CODES = {-1}
FIX_REQUEST_CODES = {-2, -874, -875, -876, -878}
STATE_CODES = {-873, -877, -879, -880}
TOKEN_CODES = {-881}
DETAIL_CODES = {-870, -871, -872}


def classify(code: int | None) -> str:
    if code in RETRYABLE_CODES:
        return "retryable"
    if code in FIX_REQUEST_CODES:
        return "fix_request"
    if code in STATE_CODES:
        return "bot_state"
    if code in TOKEN_CODES:
        return "callback_token"
    if code in DETAIL_CODES:
        return "detail"
    return "unknown"


@dataclass
class CallbackResult:
    ok: bool
    status: int | None = None          # HTTP 상태 (네트워크 실패면 None)
    code: int | None = None            # 카카오 에러 코드 (-881 등)
    extras_code: str | None = None     # 문서마다 문자열/숫자가 달라 문자열로 통일
    message: str = ""
    total: int = 0
    sent: int = 0
    errors: int = 0
    attempts: int = 0
    elapsed_ms: int = 0

    @property
    def category(self) -> str:
        if self.ok:
            return "ok"
        if self.status is None:
            return "network"
        if self.status == 200:
            return "partial"           # HTTP 200인데 errorCount > 0
        return classify(self.code)

    def as_log(self) -> dict:
        return {
            "ok": self.ok, "category": self.category, "status": self.status, "code": self.code,
            "extras_code": self.extras_code, "message": self.message[:200], "total": self.total,
            "sent": self.sent, "errors": self.errors, "attempts": self.attempts,
            "elapsed_ms": self.elapsed_ms,
        }


def _parse_result(resp: httpx.Response) -> CallbackResult:
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if resp.status_code == 200:
        total = int(body.get("totalCount") or 0)
        sent = int(body.get("sendCount") or 0)
        errors = int(body.get("errorCount") or 0)
        return CallbackResult(ok=errors == 0 and sent > 0, status=200, total=total, sent=sent,
                              errors=errors, message="" if errors == 0 else "errorCount > 0")
    extras = body.get("extras") if isinstance(body.get("extras"), dict) else {}
    code = body.get("code")
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    extras_code = extras.get("code")
    msg = " ".join(str(x) for x in (body.get("msg"), extras.get("message")) if x) or resp.text[:200]
    return CallbackResult(ok=False, status=resp.status_code, code=code,
                          extras_code=str(extras_code) if extras_code is not None else None,
                          message=msg)


class KakaoClient:
    def __init__(self, bot_token: str, *, base_url: str = API_BASE, timeout: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None, retry_delay: float = 0.5) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout, connect=5.0),
            headers={"Authorization": f"KakaoAK {bot_token}"},
            transport=transport,
        )
        self._retry_delay = retry_delay

    async def callback(self, callback_token: str, response: dict) -> CallbackResult:
        """메시지 콜백 1회. 같은 콜백 토큰으로 이 메서드를 두 번 부르지 말 것 (-881).

        내부 재시도는 연결 실패·5xx·-1 일 때 1회만. 서버가 이미 받았을 수 있는 경우라도
        재시도 결과가 -881이면 '앞선 시도가 실제로는 성공'일 수 있으므로 그 사실을 로그에 남긴다.
        """
        loop = asyncio.get_running_loop()
        started = loop.time()
        body = {"skillResponse": response}
        headers = {"X-Bot-Callback-Token": callback_token}
        result = CallbackResult(ok=False)
        for attempt in (1, 2):
            try:
                resp = await self._http.post("/v1/bot/callback", json=body, headers=headers)
                result = _parse_result(resp)
                retry = resp.status_code >= 500 or result.code in RETRYABLE_CODES
            except httpx.TransportError as e:
                result = CallbackResult(ok=False, message=f"{type(e).__name__}: {e}")
                # 연결 자체가 안 된 경우만 재시도. 응답 대기 중 타임아웃은 이미 발송됐을 수 있다.
                retry = isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            result.attempts = attempt
            if result.ok or not retry or attempt == 2:
                break
            log.warning("callback 재시도 — %s", result.as_log())
            await asyncio.sleep(self._retry_delay)

        result.elapsed_ms = int((loop.time() - started) * 1000)
        if result.ok:
            log.info("callback ok %s", result.as_log())
        else:
            if result.code in TOKEN_CODES and result.attempts > 1:
                result.message += " (재시도에서 -881: 첫 시도가 실제로는 발송됐을 수 있음)"
            log.error("callback 실패 %s", result.as_log())
        return result

    async def get_commands(self) -> httpx.Response:
        """preflight용: 토큰·호출 허용 IP 확인 (GET /v1/bot/commands)."""
        return await self._http.get("/v1/bot/commands")

    async def aclose(self) -> None:
        await self._http.aclose()
