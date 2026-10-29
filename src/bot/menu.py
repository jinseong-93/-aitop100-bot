"""prompts/menu.json 로드: 인사말·메뉴 카드·퀵리플라이·기본 안내 문구. 대회 당일 이 파일만 교체한다.

메뉴는 카드 버튼으로 보여 준다 (채널채팅에서 퀵리플라이는 화면에 표시되지 않았고, 카드 버튼은 PC·모바일 모두 동작).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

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
DEFAULT_KEYWORDS = ["메뉴", "도움말", "처음", "처음으로", "시작", "help", "menu"]
MENU_BUTTONS_MAX = kakao.CARD_BUTTONS_VERTICAL_MAX  # 세로 버튼 최대 3개


def _norm(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", s or "").lower()


@dataclass(frozen=True)
class Menu:
    greeting: str
    fallback_timeout: str
    fallback_error: str
    blocked: str
    rate_limited: str
    daily_limited: str
    quick_replies: list[dict] = field(default_factory=list)  # kakao.quick_reply 형식 (채널채팅에서 표시 안 됐음)
    greet_first_message: bool = True  # 채널채팅은 입장 이벤트가 안 와서 첫 답변 앞에 인사말을 붙인다
    # 메뉴 카드
    menu_title: str = ""
    menu_description: str = ""
    menu_buttons: list[dict] = field(default_factory=list)   # kakao.button 형식
    menu_keywords: frozenset[str] = frozenset()              # 정규화된 키워드 — 정확히 일치하면 LLM 없이 메뉴 카드
    menu_on_first_turn: bool = True

    @property
    def has_menu_card(self) -> bool:
        return bool(self.menu_buttons)

    def is_menu_request(self, text: str) -> bool:
        return self.has_menu_card and _norm(text) in self.menu_keywords

    def menu_card(self) -> dict:
        return kakao.text_card(self.menu_title or "메뉴",
                               self.menu_description or "아래 버튼을 누르거나 직접 입력해 주세요.",
                               self.menu_buttons)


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
    if len(qrs) > kakao.MAX_QUICK_REPLIES:
        raise ConfigError(f"menu.json quick_replies는 최대 {kakao.MAX_QUICK_REPLIES}개")

    card = data.get("menu_card") or {}
    buttons = []
    for b in card.get("buttons") or []:
        if not isinstance(b, dict) or not b.get("label"):
            raise ConfigError(f"menu.json menu_card.buttons 항목 형식 오류: {b!r}")
        if len(b["label"]) > kakao.BUTTON_LABEL_MAX:
            log.warning("메뉴 버튼 라벨 %d자 초과 — 잘림: %s", kakao.BUTTON_LABEL_MAX, b["label"])
        buttons.append(kakao.button(b["label"], message_text=b.get("message") or b["label"]))
    if len(buttons) > MENU_BUTTONS_MAX:
        raise ConfigError(f"menu.json menu_card.buttons는 최대 {MENU_BUTTONS_MAX}개 (카드 세로 버튼 제한)")
    keywords = frozenset(_norm(k) for k in (card.get("keywords") or DEFAULT_KEYWORDS) if _norm(k))

    return Menu(
        quick_replies=qrs,
        greet_first_message=bool(data.get("greet_first_message", True)),
        menu_title=str(card.get("title") or "").strip(),
        menu_description=str(card.get("description") or "").strip(),
        menu_buttons=buttons,
        menu_keywords=keywords,
        menu_on_first_turn=bool(card.get("on_first_turn", True)),
        **texts,
    )
