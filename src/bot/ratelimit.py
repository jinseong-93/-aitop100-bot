"""속도 제한: 사용자별 슬라이딩 윈도 + 하루 전체 상한. 남용·비용 폭주 방지.

제한에 걸린 메시지는 LLM을 부르지 않고 안내 문구로 답한다 (콜백 1회는 그대로 사용).
메모리에만 기록하므로 재시작하면 초기화된다 (그래도 재시작은 드물고 상한은 다시 쌓인다).
"""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

USER = "user"
DAILY = "daily"


class RateLimiter:
    def __init__(self, user_max: int = 30, user_window_sec: float = 600, daily_max: int = 3000) -> None:
        self.user_max = user_max          # 0이면 사용자별 제한 없음
        self.user_window = user_window_sec
        self.daily_max = daily_max        # 0이면 하루 상한 없음
        self._hits: dict[str, deque[float]] = {}
        self._day = ""
        self.daily_count = 0
        self.daily_tripped = False        # 오늘 하루 상한에 처음 닿았는지 (알림 1회용)

    def check(self, user: str, now: float | None = None) -> str | None:
        """허용이면 None(그리고 카운트), 제한이면 USER 또는 DAILY."""
        now = time.monotonic() if now is None else now
        day = datetime.now(KST).strftime("%Y-%m-%d")
        if day != self._day:
            self._day, self.daily_count, self.daily_tripped = day, 0, False

        if self.daily_max and self.daily_count >= self.daily_max:
            return DAILY

        if self.user_max:
            q = self._hits.setdefault(user, deque())
            while q and now - q[0] > self.user_window:
                q.popleft()
            if len(q) >= self.user_max:
                return USER
            q.append(now)

        self.daily_count += 1
        if len(self._hits) > 5000:  # 오래 안 쓴 사용자 기록 정리
            for u in [u for u, q in self._hits.items() if not q or now - q[-1] > self.user_window]:
                self._hits.pop(u, None)
        return None
