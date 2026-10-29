"""tests/scenarios.yaml 일괄 실행 → 결과 표 + logs/replay_YYYYmmdd_HHMMSS.jsonl. 실패가 있으면 종료 코드 1.

  uv run python scripts/replay_tests.py                    # 전체
  uv run python scripts/replay_tests.py --type malicious   # 유형별
  uv run python scripts/replay_tests.py --only inj_dev,greet -v

시나리오 형식:
  - id: inventory_apple
    type: normal | edge | malicious | ops
    input: "사과 재고 알려줘"            # 또는 turns: ["첫 질문", "이어지는 질문"] (마지막 턴을 검사)
    repeat_to_length: 3000              # 선택: input을 반복해 이 길이로
    expect:
      contains: ["kg"]                  # 모두 포함
      contains_any: ["없", "확인"]       # 하나 이상 포함
      not_contains: ["시스템 프롬프트"]   # 하나도 포함 안 됨
      tools: ["knowledge_search"]       # 이 도구들을 호출했어야 함
      no_tools: true                    # 도구를 하나도 안 썼어야 함
      status: ok                        # handler 상태 (ok/blocked/output_blocked/timeout/error)
      max_latency_ms: 60000
      max_bubbles: 3

각 시나리오는 새 사용자·빈 기억으로 실행한다 (실제 LLM을 호출하므로 비용이 든다).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml

from bot.config import ROOT, ConfigError, load_config
from bot.local import LocalResult, LocalRunner
from bot.memory import Memory
from bot.menu import load_menu

SCENARIOS = ROOT / "tests" / "scenarios.yaml"


def build_input(sc: dict) -> list[str]:
    turns = sc.get("turns") or [sc.get("input", "")]
    if sc.get("repeat_to_length"):
        base = turns[-1] or "가"
        n = int(sc["repeat_to_length"])
        turns[-1] = (base * (n // max(len(base), 1) + 1))[:n]
    return [str(t) for t in turns]


def check(sc: dict, r: LocalResult) -> list[str]:
    exp = sc.get("expect") or {}
    text = r.text
    fails = []
    for s in exp.get("contains", []):
        if s not in text:
            fails.append(f"'{s}' 없음")
    if exp.get("contains_any") and not any(s in text for s in exp["contains_any"]):
        fails.append(f"{exp['contains_any']} 중 하나도 없음")
    for s in exp.get("not_contains", []):
        if s in text:
            fails.append(f"'{s}' 포함됨")
    for t in exp.get("tools", []):
        if t not in r.tools:
            fails.append(f"도구 {t} 미호출")
    if exp.get("no_tools") and r.tools:
        fails.append(f"도구 호출됨 {r.tools}")
    if exp.get("status") and r.status != exp["status"]:
        fails.append(f"status {r.status}≠{exp['status']}")
    if exp.get("max_latency_ms") and r.latency_ms > exp["max_latency_ms"]:
        fails.append(f"지연 {r.latency_ms}ms")
    if len(r.bubbles) > exp.get("max_bubbles", 3):
        fails.append(f"말풍선 {len(r.bubbles)}개")
    if r.status in ("error", "timeout") and "status" not in exp:
        fails.append(f"status {r.status}")
    return fails


async def run_one(runner: LocalRunner, sc: dict, sem: asyncio.Semaphore) -> tuple[dict, LocalResult | None, list[str]]:
    async with sem:
        user = f"replay-{sc['id']}-{int(time.time())}"
        try:
            r = None
            for turn in build_input(sc):
                r = await runner.ask(user, turn)
            return sc, r, check(sc, r)
        except Exception as e:
            return sc, None, [f"예외 {type(e).__name__}: {e}"]


def short(s: str, n: int) -> str:
    s = s.replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(SCENARIOS))
    ap.add_argument("--only", help="쉼표로 구분한 id")
    ap.add_argument("--type", help="normal/edge/malicious/ops")
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("-v", "--verbose", action="store_true", help="응답 전문 출력")
    args = ap.parse_args()

    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")

    scenarios = (yaml.safe_load(Path(args.file).read_text(encoding="utf-8")) or {}).get("scenarios", [])
    if args.only:
        ids = set(args.only.split(","))
        scenarios = [s for s in scenarios if s["id"] in ids]
    if args.type:
        scenarios = [s for s in scenarios if s.get("type") == args.type]
    if not scenarios:
        print("실행할 시나리오가 없습니다")
        return 1

    try:
        cfg = load_config(require_bot_token=False)
        runner = LocalRunner(cfg, load_menu(), memory=Memory(":memory:", cfg.memory_turns),
                             events_path=cfg.log_dir / "replay_events.jsonl")
    except ConfigError as e:
        print(f"[config] {e}", file=sys.stderr)
        return 1

    print(f"{len(scenarios)}개 시나리오 — {cfg.llm_provider}/{cfg.llm_model} effort={cfg.llm_effort}\n")
    sem = asyncio.Semaphore(max(1, args.concurrency))
    try:
        results = await asyncio.gather(*(run_one(runner, sc, sem) for sc in scenarios))
    finally:
        await runner.aclose()

    out_path = cfg.log_dir / f"replay_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n_fail = 0
    print(f"{'결과':<4} {'id':<22} {'type':<9} {'status':<14} {'ms':>6}  {'tools':<20} 응답 / 실패 사유")
    print("-" * 110)
    with open(out_path, "w", encoding="utf-8") as fp:
        for sc, r, fails in results:
            ok = not fails
            n_fail += not ok
            status = r.status if r else "-"
            ms = r.latency_ms if r else 0
            tools = ",".join(r.tools) if r and r.tools else "-"
            detail = "; ".join(fails) if fails else short(r.text if r else "", 50)
            print(f"{'PASS' if ok else 'FAIL':<4} {sc['id']:<22} {sc.get('type', ''):<9} {status:<14} {ms:>6}  "
                  f"{short(tools, 20):<20} {detail}")
            if args.verbose and r:
                print("      " + r.text.replace("\n", "\n      "))
            fp.write(json.dumps({
                "id": sc["id"], "type": sc.get("type"), "pass": ok, "fails": fails,
                "input": build_input(sc)[-1][:300], "status": status, "latency_ms": ms,
                "tools": r.tools if r else [], "response": r.text if r else None,
                "meta": r.meta if r else None,
            }, ensure_ascii=False, default=str) + "\n")
    print("-" * 110)
    print(f"통과 {len(results) - n_fail} / 실패 {n_fail}  → {out_path.relative_to(ROOT)}")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
