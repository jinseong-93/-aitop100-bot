"""botUserKey별 최근 대화 N턴 (SQLite). 재시작해도 유지된다.

저장하는 것은 사용자 입력과 최종 답변 텍스트뿐이다 (도구 호출·thinking 블록은 그 턴 안에서만 쓴다).
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class Memory:
    def __init__(self, path: Path | str, turns: int = 10) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS turns ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, user_key TEXT NOT NULL,"
            " ts REAL NOT NULL, user_text TEXT NOT NULL, bot_text TEXT NOT NULL)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS ix_turns_user ON turns(user_key, id)")
        # 사용자별 현재 TC ID (심사: 한 계정으로 여러 케이스를 이어서 보낼 수 있다)
        self._db.execute("CREATE TABLE IF NOT EXISTS cases (user_key TEXT PRIMARY KEY, test_case_id TEXT NOT NULL)")
        self._db.commit()
        self.turns = turns

    def history(self, user_key: str) -> list[dict[str, str]]:
        """오래된 것부터 [{"role":"user"}, {"role":"assistant"}, ...] (항상 user로 시작)."""
        rows = self._db.execute(
            "SELECT user_text, bot_text FROM turns WHERE user_key=? ORDER BY id DESC LIMIT ?",
            (user_key, self.turns),
        ).fetchall()
        out: list[dict[str, str]] = []
        for u, b in reversed(rows):
            out.append({"role": "user", "content": u})
            out.append({"role": "assistant", "content": b})
        return out

    def has_history(self, user_key: str) -> bool:
        return self._db.execute("SELECT 1 FROM turns WHERE user_key=? LIMIT 1", (user_key,)).fetchone() is not None

    def append(self, user_key: str, user_text: str, bot_text: str) -> None:
        self._db.execute(
            "INSERT INTO turns(user_key, ts, user_text, bot_text) VALUES (?,?,?,?)",
            (user_key, time.time(), user_text, bot_text),
        )
        self._db.commit()

    def clear(self, user_key: str) -> None:
        self._db.execute("DELETE FROM turns WHERE user_key=?", (user_key,))
        self._db.commit()

    def test_case(self, user_key: str) -> str | None:
        row = self._db.execute("SELECT test_case_id FROM cases WHERE user_key=?", (user_key,)).fetchone()
        return row[0] if row else None

    def set_test_case(self, user_key: str, test_case_id: str) -> None:
        self._db.execute("INSERT INTO cases(user_key, test_case_id) VALUES (?,?) "
                         "ON CONFLICT(user_key) DO UPDATE SET test_case_id=excluded.test_case_id",
                         (user_key, test_case_id))
        self._db.commit()

    def close(self) -> None:
        self._db.close()
