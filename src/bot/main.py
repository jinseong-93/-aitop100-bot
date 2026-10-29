"""진입점: 설정 로드 → 로깅 → 게이트웨이 실행.

종료 코드
  0: 정상 종료(Ctrl+C, SIGTERM)
  1: 설정 오류 / 예상치 못한 예외 → systemd가 재시작
  2: 재시도 금지 close(4001·4003·4004) → systemd RestartPreventExitStatus=2 로 재시작 막기
"""
from __future__ import annotations

import asyncio
import json
import logging
import logging.handlers
import os
import signal
import sys
import time
from datetime import datetime, timezone

from .config import Config, ConfigError, load_config
from .gateway import FatalClose, Gateway
from .app import build_agent
from .eventlog import EventLog
from .handler import Handler
from .kakao import KakaoClient
from .menu import Menu, load_menu
from .ratelimit import RateLimiter

EXIT_FATAL_CLOSE = 2
HEALTH_INTERVAL_SEC = 30

log = logging.getLogger("bot")


def _setup_logging(cfg: Config) -> None:
    # Windows 콘솔(cp949)에서 한글이 깨지지 않게 UTF-8 고정
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    file = logging.handlers.RotatingFileHandler(
        cfg.log_dir / "bot.log", maxBytes=10_000_000, backupCount=5, encoding="utf-8"
    )
    file.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers[:] = [console, file]
    # httpx가 요청 URL을 INFO로 찍는다. 토큰은 헤더라 안 찍히지만 소음이 많아 WARNING으로
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


async def _health_writer(cfg: Config, gateway: Gateway, handler: Handler) -> None:
    """logs/health.json을 주기적으로 갱신 → scripts/watchdog.py가 프로세스 밖에서 읽는다."""
    path = cfg.log_dir / "health.json"
    tmp = path.with_suffix(".tmp")
    started = time.monotonic()
    while True:
        now = time.monotonic()
        ago = lambda t: round(now - t, 1) if t else None  # noqa: E731
        state = {
            "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "uptime_sec": round(now - started),
            "connected": gateway.connected,
            "session": bool(gateway.session_id),
            "last_ack_ago_sec": ago(gateway.last_ack_at),
            "last_frame_ago_sec": ago(gateway.last_frame_at),
            "last_dispatch_ago_sec": ago(gateway.last_dispatch_at),
            "reconnects": gateway.reconnect_count,
            "in_flight": handler.in_flight,
        }
        try:
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            log.exception("health.json 기록 실패")
        await asyncio.sleep(HEALTH_INTERVAL_SEC)


async def _amain(cfg: Config, menu: Menu) -> None:
    bundle = build_agent(cfg, menu)
    client = KakaoClient(cfg.bot_token)
    events = EventLog(cfg.log_dir / "events.jsonl")
    handler = Handler(
        client, bundle.agent, menu, events,
        guard=bundle.guard,
        max_concurrency=cfg.max_concurrency,
        deadline_sec=cfg.response_deadline_sec,
        limiter=RateLimiter(cfg.rate_user_max, cfg.rate_user_window_sec, cfg.rate_daily_max),
    )
    gateway = Gateway(cfg.bot_token, handler.on_dispatch)
    events.write("startup", config=repr(cfg),
                 tools=bundle.registry.names() if bundle.registry else [],
                 knowledge=bundle.knowledge.summary() if bundle.knowledge else None)

    main_task = asyncio.current_task()
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, main_task.cancel)

    health = asyncio.create_task(_health_writer(cfg, gateway, handler))
    try:
        await gateway.run_forever()
    finally:
        health.cancel()
        await handler.aclose()
        await client.aclose()
        await bundle.aclose()
        events.write("shutdown")
        events.close()


def run() -> None:
    try:
        cfg = load_config()
        menu = load_menu()  # 프롬프트·메뉴는 시작 시 1회 로드 (심사 중 변경 금지 → 핫리로드 없음)
    except ConfigError as e:
        print(f"[config] {e}", file=sys.stderr)
        sys.exit(1)

    _setup_logging(cfg)
    log.info("bot starting — %r", cfg)  # Config.__repr__가 토큰을 마스킹한다

    try:
        asyncio.run(_amain(cfg, menu))
    except ConfigError as e:  # build_agent: system.md 없음 등
        log.critical("설정 오류로 시작 실패: %s", e)
        sys.exit(1)
    except FatalClose as e:
        log.critical("게이트웨이 치명적 종료 %s — 재시작하지 않음", e)
        sys.exit(EXIT_FATAL_CLOSE)
    except (KeyboardInterrupt, asyncio.CancelledError):
        log.info("bot stopped")


if __name__ == "__main__":
    run()
