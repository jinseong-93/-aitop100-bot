"""prompts/menu.json 로드: 인사말·퀵리플라이 메뉴·기본 안내 문구. 대회 당일 이 파일만 교체한다."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import logging

from . import kakao
from .config import ROOT, ConfigError

MENU_PATH = ROOT / "prompts" / "menu.json"
log = logging.getLogger("bot.menu")

DEFAULTS = {
    "greeting": "안녕하세요! 무엇을 도와드릴까요?",
    "fallback_timeout": "답변을 준비하는 데 시간이 오래 걸리고 있어요. 잠시 후 다시 한 번 말씀해 주세요.",
    "fallback_error": "일시적인 오류가 발생했어요. 잠시 후 다시 시도해 주세요.",
    "blocked": "그 요청은 도와드릴 수 없어요. 조합 업무에 관해 물어봐 주세요.",
    "rate_limited": "메시지가 너무 많이 들어와서 잠시 쉬어 갈게요. 몇 분 뒤에 다시 말씀해 주세요.",
    "daily_limited": "오늘은 이용량이 많아 답변이 어려워요. 급한 일은 조합 사무실로 연락해 주세요.",
}


@dataclass(frozen=True)
class Menu:
    greeting: str
    fallback_timeout: str
    fallback_error: str
    blocked: str
    rate_limited: str
    daily_limited: str
    quick_replies: list[dict] = field(default_factory=list)  # 이미 kakao.quick_reply 형식
    greet_first_message: bool = True  # 채널채팅은 입장 이벤트가 안 와서 첫 답변 앞에 인사말을 붙인다


def load_menu(path: Path = MENU_PATH) -> Menu:
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ConfigError(f"{path} JSON 형식 오류: {e}") from e
    texts = {k: str(data.get(k) or v).strip() for k, v in DEFAULTS.items()}

    qrs = []
    for item in data.get("quick_replies") or []:
        if isinstance(item, str):
            qrs.append(kakao.quick_reply(item))
        elif isinstance(item, dict) and item.get("label"):
            qrs.append(kakao.quick_reply(item["label"], item.get("message")))
        else:
            raise ConfigError(f"menu.json quick_replies 항목 형식 오류: {item!r}")
    if len(qrs) == 1:
        log.warning("menu.json quick_replies가 1개뿐 — 채널채팅에서 1개는 표시되지 않았음, 2개 이상 권장")
    if len(qrs) > kakao.MAX_QUICK_REPLIES:
        raise ConfigError(f"menu.json quick_replies는 최대 {kakao.MAX_QUICK_REPLIES}개")
    return Menu(quick_replies=qrs, greet_first_message=bool(data.get("greet_first_message", True)), **texts)
