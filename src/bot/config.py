"""설정 로드: .env → 환경 변수 → Config. 필수값이 없으면 시작을 거부한다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ConfigError(Exception):
    pass


def _load_dotenv(path: Path) -> None:
    """KEY=VALUE 형식의 .env를 읽어 os.environ에 넣는다. 이미 있는 환경 변수가 우선한다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def mask(secret: str | None) -> str:
    """로그용 마스킹: 앞 4자만 남긴다."""
    if not secret:
        return "<empty>"
    return secret[:4] + "****" if len(secret) > 8 else "****"


@dataclass(frozen=True)
class Config:
    bot_token: str
    log_dir: Path
    max_concurrency: int
    response_deadline_sec: float
    rate_user_max: int           # 사용자별 window 안 최대 메시지 (0=무제한)
    rate_user_window_sec: int
    rate_daily_max: int          # 하루(KST) 전체 최대 메시지 (0=무제한)
    # LLM
    llm_provider: str            # anthropic | echo
    llm_model: str
    llm_api_key: str
    llm_effort: str              # low | medium | high | xhigh | max
    llm_max_tokens: int
    llm_timeout_sec: float
    llm_fallback: bool           # 서버측 refusal fallback (fallbacks="default")
    max_tool_rounds: int
    # 데이터·기억
    prompt_path: Path
    knowledge_dir: Path
    memory_db: Path
    memory_turns: int
    knowledge_inline: bool          # knowledge/ 텍스트를 시스템 프롬프트에 통째로 붙인다
    knowledge_inline_exclude: list  # 인라인에서 뺄 상대 경로 glob (큰 원장·표 → knowledge_search로)
    # 액션 서버 (당일 공개)
    action_server_base_url: str
    action_server_api_key: str
    action_server_auth_header: str
    action_server_auth_scheme: str
    action_server_timeout_sec: float
    action_spec_path: Path          # OpenAPI 명세 → 도구 자동 생성 (없으면 ENDPOINTS만)
    action_test_case_id: str        # 대화에서 TC ID를 못 찾았을 때 쓸 값 (로컬 연습용. 서버에서는 비워 둔다)

    def __repr__(self) -> str:  # 실수로 config를 통째로 로그에 찍어도 비밀값이 새지 않게
        return (
            f"Config(bot_token={mask(self.bot_token)}, log_dir={self.log_dir}, "
            f"max_concurrency={self.max_concurrency}, "
            f"response_deadline_sec={self.response_deadline_sec}, "
            f"rate={self.rate_user_max}/{self.rate_user_window_sec}s daily={self.rate_daily_max}, "
            f"llm={self.llm_provider}/{self.llm_model} effort={self.llm_effort} "
            f"key={mask(self.llm_api_key)} fallback={self.llm_fallback}, "
            f"knowledge={self.knowledge_dir.name}, memory_turns={self.memory_turns}, "
            f"action_server={self.action_server_base_url or '<unset>'} "
            f"key={mask(self.action_server_api_key)})"
        )


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError as e:
        raise ConfigError(f"{name}은 정수여야 합니다: {raw!r}") from e


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _path(name: str, default: str) -> Path:
    p = Path(_str(name, default))
    return p if p.is_absolute() else ROOT / p


EFFORTS = {"low", "medium", "high", "xhigh", "max"}


def load_config(env_file: Path | None = None, *, require_bot_token: bool = True) -> Config:
    """require_bot_token=False: local_chat·replay_tests처럼 카카오 없이 에이전트만 돌릴 때."""
    _load_dotenv(env_file or ROOT / ".env")

    bot_token = _str("BOT_TOKEN")
    if require_bot_token and not bot_token:
        raise ConfigError("BOT_TOKEN이 비어 있습니다 (.env 확인)")

    provider = _str("LLM_PROVIDER", "echo").lower()
    api_key = _str("LLM_API_KEY")
    if provider not in ("anthropic", "echo"):
        raise ConfigError(f"LLM_PROVIDER는 anthropic 또는 echo: {provider!r}")
    if provider == "anthropic" and not api_key:
        raise ConfigError("LLM_PROVIDER=anthropic 인데 LLM_API_KEY가 비어 있습니다")
    effort = _str("LLM_EFFORT", "medium").lower()
    if effort not in EFFORTS:
        raise ConfigError(f"LLM_EFFORT는 {sorted(EFFORTS)} 중 하나: {effort!r}")

    return Config(
        bot_token=bot_token,
        log_dir=_path("LOG_DIR", "logs"),
        max_concurrency=_int("MAX_CONCURRENCY", 8),
        response_deadline_sec=float(_int("RESPONSE_DEADLINE_SEC", 240)),
        rate_user_max=_int("RATE_USER_MAX", 30),
        rate_user_window_sec=_int("RATE_USER_WINDOW_SEC", 600),
        rate_daily_max=_int("RATE_DAILY_MAX", 3000),
        llm_provider=provider,
        llm_model=_str("LLM_MODEL", "claude-opus-5-5"),
        llm_api_key=api_key,
        llm_effort=effort,
        llm_max_tokens=_int("LLM_MAX_TOKENS", 8000),
        llm_timeout_sec=float(_int("LLM_TIMEOUT_SEC", 60)),
        llm_fallback=_str("LLM_FALLBACK", "on").lower() not in ("off", "0", "false", "no"),
        max_tool_rounds=_int("MAX_TOOL_ROUNDS", 6),
        prompt_path=_path("PROMPT_PATH", "prompts/system.md"),
        knowledge_dir=_path("KNOWLEDGE_DIR", "knowledge"),
        memory_db=_path("MEMORY_DB", "data/memory.db"),
        memory_turns=_int("MEMORY_TURNS", 10),
        knowledge_inline=_str("KNOWLEDGE_INLINE", "off").lower() in ("on", "1", "true", "yes"),
        knowledge_inline_exclude=[x.strip() for x in _str("KNOWLEDGE_INLINE_EXCLUDE").split(",") if x.strip()],
        action_server_base_url=_str("ACTION_SERVER_BASE_URL"),
        action_server_api_key=_str("ACTION_SERVER_API_KEY"),
        action_server_auth_header=_str("ACTION_SERVER_AUTH_HEADER", "Authorization"),
        # none: 토큰만 그대로 보냄 (예: X-Team-Token: abc)
        action_server_auth_scheme="" if _str("ACTION_SERVER_AUTH_SCHEME", "Bearer").lower() in ("none", "-")
        else _str("ACTION_SERVER_AUTH_SCHEME", "Bearer"),
        action_server_timeout_sec=float(_int("ACTION_SERVER_TIMEOUT_SEC", 15)),
        action_spec_path=_path("ACTION_SPEC_PATH", "prompts/action_api.json"),
        action_test_case_id=_str("ACTION_TEST_CASE_ID"),
    )
