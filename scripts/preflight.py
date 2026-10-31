"""배포·제출 전 점검. FAIL이 하나라도 있으면 종료 코드 1.

  uv run python scripts/preflight.py            # 전체 (LLM 1회·카카오 조회 API 1회 호출)
  uv run python scripts/preflight.py --strict   # WARN도 실패로 (제출 직전용: 임시 프롬프트·더미 데이터 남았는지)
  uv run python scripts/preflight.py --offline  # 네트워크 호출 생략

카카오 점검은 GET /v1/bot/commands (조회 API)만 쓴다 — 게이트웨이에 접속하지 않으므로 서버가 떠 있어도 안전.
"""
from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

import httpx

from bot.agent import load_system_prompt
from bot.config import ROOT, ConfigError, load_config
from bot.knowledge import KnowledgeBase
from bot.menu import load_menu
from bot.tools import action_server

results: list[tuple[str, str, str]] = []  # (level, name, detail)


def rec(level: str, name: str, detail: str = "") -> None:
    results.append((level, name, detail))
    mark = {"PASS": "✅", "WARN": "⚠️ ", "FAIL": "❌"}[level]
    print(f"{mark} {level:<4} {name:<22} {detail}")


async def check_llm(cfg) -> None:
    if cfg.llm_provider != "anthropic":
        rec("WARN", "LLM", f"LLM_PROVIDER={cfg.llm_provider} (에코 모드)")
        return
    from bot.llm import AnthropicLLM, LLMError

    llm = AnthropicLLM(cfg.llm_api_key, cfg.llm_model, effort="low", max_tokens=200,
                       timeout_sec=cfg.llm_timeout_sec, fallback=cfg.llm_fallback, max_retries=1)
    try:
        r = await llm.create("짧게 답한다.", [{"role": "user", "content": "'확인'이라고만 답해."}], [])
        rec("PASS", "LLM 호출", f"{r.model} → {r.text[:20]!r} (in {r.usage.get('input')} / out {r.usage.get('output')})")
    except LLMError as e:
        rec("FAIL", "LLM 호출", str(e)[:200])
    finally:
        await llm.aclose()


async def check_kakao(cfg) -> None:
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://kapi.kakao.com/v1/bot/commands",
                            headers={"Authorization": f"KakaoAK {cfg.bot_token}"})
        if r.status_code == 200:
            rec("PASS", "카카오 토큰·허용 IP", "GET /v1/bot/commands 200")
        else:
            hint = ""
            body = r.text[:200]
            if r.status_code in (401, 403) or "-401" in body or "ip" in body.lower():
                hint = " → 토큰 또는 이 서버 IP가 '호출 허용 IP'에 있는지 확인"
            rec("FAIL", "카카오 토큰·허용 IP", f"HTTP {r.status_code} {body}{hint}")
    except httpx.HTTPError as e:
        rec("FAIL", "카카오 토큰·허용 IP", f"{type(e).__name__}: {e}")


async def check_action_server(cfg) -> None:
    if not cfg.action_server_base_url:
        rec("WARN", "액션 서버", "ACTION_SERVER_BASE_URL 미설정 (대회 당일 필수 연동)")
        return
    n_spec = 0
    if cfg.action_spec_path.exists():
        try:
            n_spec = len(action_server.load_openapi(cfg.action_spec_path)[1])
        except Exception as e:  # 명세가 깨져 있으면 시작 시 도구 생성이 실패한다
            rec("FAIL", "액션 서버 명세", f"{cfg.action_spec_path}: {type(e).__name__}: {e}")
    n_tools = n_spec + len(action_server.ENDPOINTS)
    if not n_tools:
        rec("WARN", "액션 서버", "도구 0개 — 명세(ACTION_SPEC_PATH)도 ENDPOINTS도 없음")
    else:
        rec("PASS", "액션 서버 도구", f"{n_tools}개 (명세 {n_spec} + 수동 {len(action_server.ENDPOINTS)})")
    if not cfg.action_server_api_key:
        rec("FAIL", "액션 서버 토큰", "ACTION_SERVER_API_KEY 미설정")
    # 엔드포인트는 호출하지 않는다 (대회 측 시스템에 자동 요청 금지). 연결만 확인.
    try:
        async with httpx.AsyncClient(timeout=cfg.action_server_timeout_sec) as c:
            r = await c.head(cfg.action_server_base_url)
        rec("PASS", "액션 서버 연결", f"HEAD {cfg.action_server_base_url} → {r.status_code}")
    except httpx.HTTPError as e:
        rec("FAIL", "액션 서버 연결", f"{type(e).__name__}: {e}")


def check_files(cfg) -> None:
    # 시스템 프롬프트
    try:
        prompt = load_system_prompt(cfg.prompt_path)
        raw = cfg.prompt_path.read_text(encoding="utf-8")
        if "{{" in prompt:
            rec("FAIL", "시스템 프롬프트", "채우지 않은 {{ }} 자리가 남아 있음")
        elif "[임시]" in raw:
            rec("WARN", "시스템 프롬프트", "[임시] 표시가 남아 있음 — 당일 작성본으로 교체 필요")
        else:
            rec("PASS", "시스템 프롬프트", f"{len(prompt)}자")
    except ConfigError as e:
        rec("FAIL", "시스템 프롬프트", str(e))

    # 메뉴
    try:
        menu = load_menu()
        rec("PASS", "menu.json", f"퀵리플라이 {len(menu.quick_replies)}개")
    except ConfigError as e:
        rec("FAIL", "menu.json", str(e))

    # 지식 데이터
    kb = KnowledgeBase.load(cfg.knowledge_dir)
    dummy = [n for n in kb.sources if n.startswith("_dummy/")]
    if kb.record_count == 0:
        rec("WARN", "지식 데이터", f"{cfg.knowledge_dir} 에 로드된 레코드 없음")
    elif dummy:
        rec("WARN", "지식 데이터", f"더미 데이터가 남아 있음: {', '.join(dummy)}")
    else:
        rec("PASS", "지식 데이터", f"{kb.record_count}건 — {kb.summary()[:120]}")

    # 쓰기 가능 여부·디스크
    for name, d in (("로그 폴더", cfg.log_dir), ("데이터 폴더", cfg.memory_db.parent)):
        try:
            d.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=d):
                pass
            rec("PASS", name, str(d))
        except OSError as e:
            rec("FAIL", name, f"쓰기 불가 {d}: {e}")
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    rec("PASS" if free_gb > 1 else "WARN", "디스크 여유", f"{free_gb:.1f} GB")

    # 설정값
    if cfg.response_deadline_sec >= 290:
        rec("FAIL", "데드라인", f"{cfg.response_deadline_sec}s — 콜백 토큰 5분 만료보다 여유가 없음")
    else:
        rec("PASS", "데드라인", f"{cfg.response_deadline_sec:.0f}s (< 콜백 토큰 300s)")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="WARN도 실패로 처리")
    ap.add_argument("--offline", action="store_true", help="LLM·카카오·액션 서버 호출 생략")
    args = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")

    try:
        cfg = load_config()
        rec("PASS", ".env", repr(cfg)[:150])
    except ConfigError as e:
        rec("FAIL", ".env", str(e))
        return 1

    check_files(cfg)
    if not args.offline:
        await check_llm(cfg)
        await check_kakao(cfg)
        await check_action_server(cfg)

    fails = sum(1 for lv, _, _ in results if lv == "FAIL")
    warns = sum(1 for lv, _, _ in results if lv == "WARN")
    print(f"\nFAIL {fails} / WARN {warns}")
    return 1 if fails or (args.strict and warns) else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
