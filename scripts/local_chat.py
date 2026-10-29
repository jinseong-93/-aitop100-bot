"""카카오 없이 터미널에서 에이전트와 대화 (가드·분할·퀵리플라이까지 실제 파이프라인 그대로).

  uv run python scripts/local_chat.py                 # 대화형
  uv run python scripts/local_chat.py --once "안녕"   # 한 번만 묻고 종료
  uv run python scripts/local_chat.py --user tester2  # 가짜 botUserKey 지정
  uv run python scripts/local_chat.py --reset         # 이 사용자의 로컬 대화 기억 삭제 후 시작

대화 기억은 운영용과 섞이지 않게 data/local_memory.db를 쓴다. 대화형에서 /reset, /quit 사용 가능.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from bot.config import ConfigError, load_config
from bot.local import LocalResult, LocalRunner
from bot.memory import Memory
from bot.menu import load_menu


def show(r: LocalResult, verbose: bool) -> None:
    for i, b in enumerate(r.bubbles, 1):
        print(f"\n봇[{i}]> {b}")
    if r.quick_replies:
        print(f"   (퀵리플라이: {' | '.join(r.quick_replies)})")
    u = r.meta.get("usage", {})
    print(f"   -- status={r.status} {r.latency_ms}ms tools={r.tools or '-'} "
          f"tokens in/out={u.get('input', '-')}/{u.get('output', '-')} cache_read={u.get('cache_read', '-')}")
    if verbose:
        print(json.dumps(r.meta, ensure_ascii=False, indent=1, default=str)[:3000])


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default="local-tester")
    ap.add_argument("--once")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true", help="도구 호출 등 meta 출력")
    args = ap.parse_args()

    for s in (sys.stdout, sys.stderr, sys.stdin):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s %(message)s")

    try:
        cfg = load_config(require_bot_token=False)
        menu = load_menu()
        memory = Memory(cfg.memory_db.with_name("local_memory.db"), cfg.memory_turns)
        if args.reset:
            memory.clear(args.user)
        runner = LocalRunner(cfg, menu, memory=memory, events_path=cfg.log_dir / "local_events.jsonl")
    except ConfigError as e:
        print(f"[config] {e}", file=sys.stderr)
        return 1

    print(f"model={cfg.llm_provider}/{cfg.llm_model} effort={cfg.llm_effort} user={args.user}")
    if runner.bundle.knowledge:
        print(f"knowledge: {runner.bundle.knowledge.summary()}")
    try:
        if args.once:
            print(f"\n나> {args.once}")
            show(await runner.ask(args.user, args.once), args.verbose)
            return 0
        print("종료: /quit  기억 삭제: /reset")
        while True:
            try:
                text = (await asyncio.to_thread(input, "\n나> ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not text:
                continue
            if text in ("/quit", "/exit"):
                break
            if text == "/reset":
                memory.clear(args.user)
                print("(기억 삭제)")
                continue
            show(await runner.ask(args.user, text), args.verbose)
    finally:
        await runner.aclose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
