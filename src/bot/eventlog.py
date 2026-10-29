"""logs/events.jsonl 기록. 디브리프 근거 자료이자 장애 분석용.

한 줄 = 한 이벤트 {"ts", "type", ...}. 콜백 토큰·봇 토큰 같은 비밀값은 넣지 않는다.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("bot.eventlog")

_SECRET_KEYS = {"callbackToken", "token", "api_key", "authorization", "Authorization"}


def _scrub(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: ("****" if k in _SECRET_KEYS else _scrub(x)) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_scrub(x) for x in v]
    return v


class EventLog:
    def __init__(self, path: Path | None) -> None:
        self._fp = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fp = open(path, "a", encoding="utf-8")

    def write(self, type_: str, **fields: Any) -> None:
        """로그 실패가 봇을 죽이면 안 되므로 예외는 삼킨다."""
        if self._fp is None:
            return
        try:
            rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "type": type_}
            rec.update(_scrub(fields))
            self._fp.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            self._fp.flush()
        except Exception:
            log.exception("events.jsonl 기록 실패 (type=%s)", type_)

    def close(self) -> None:
        if self._fp is not None:
            self._fp.close()
            self._fp = None
