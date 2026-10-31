"""knowledge/ 폴더 로딩·검색. 시작 시 1회 로드 (심사 중 변경 금지 → 핫리로드 없음).

- CSV(utf-8 / utf-8-sig / cp949): 행 = 레코드
- JSON: 객체 배열이면 원소 = 레코드, 객체면 그 자체 1레코드 ({"items": [...]}처럼 배열 하나만 가진 객체는 펼침)
- MD/TXT: 제목(#) 단위 섹션 = 레코드 {"section", "text"}
- raw/ 폴더와 이름이 .으로 시작하는 파일은 읽지 않는다 (원본 보존용)
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("bot.knowledge")

SKIP_DIRS = {"raw"}
TEXT_EXT = {".md", ".txt"}


@dataclass
class Source:
    name: str                 # knowledge/ 기준 상대 경로 (확장자 포함)
    kind: str                 # table / text
    records: list[dict[str, Any]]
    columns: list[str] = field(default_factory=list)


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _load_csv(path: Path) -> tuple[list[dict], list[str]]:
    reader = csv.DictReader(io.StringIO(_read_text(path)))
    cols = [c.strip() for c in (reader.fieldnames or [])]
    rows = []
    for row in reader:
        rows.append({(k or "").strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k})
    return rows, cols


def _load_json(path: Path) -> tuple[list[dict], list[str]]:
    data = json.loads(_read_text(path))
    if isinstance(data, dict):
        lists = [v for v in data.values() if isinstance(v, list)]
        if len(data) == 1 and lists:
            data = lists[0]
    items = data if isinstance(data, list) else [data]
    records = [x if isinstance(x, dict) else {"value": x} for x in items]
    cols: list[str] = []
    for r in records:
        for k in r:
            if k not in cols:
                cols.append(k)
    return records, cols


def _load_text(path: Path) -> list[dict]:
    text = _read_text(path)
    sections, title, buf = [], path.stem, []
    for line in text.splitlines():
        m = re.match(r"^\s{0,3}#{1,6}\s+(.*)", line)
        if m:
            if "".join(buf).strip():
                sections.append({"section": title, "text": "\n".join(buf).strip()})
            title, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append({"section": title, "text": "\n".join(buf).strip()})
    return sections


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s)).lower()


class KnowledgeBase:
    def __init__(self, sources: list[Source]) -> None:
        self.sources = {s.name: s for s in sources}

    @classmethod
    def load(cls, root: Path) -> "KnowledgeBase":
        sources: list[Source] = []
        if not root.exists():
            log.warning("knowledge 폴더 없음: %s", root)
            return cls(sources)
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root)
            if not path.is_file() or path.name.startswith(".") or any(p in SKIP_DIRS for p in rel.parts[:-1]):
                continue
            name = rel.as_posix()
            ext = path.suffix.lower()
            try:
                if ext == ".csv":
                    records, cols = _load_csv(path)
                    sources.append(Source(name, "table", records, cols))
                elif ext == ".json":
                    records, cols = _load_json(path)
                    sources.append(Source(name, "table", records, cols))
                elif ext in TEXT_EXT:
                    sources.append(Source(name, "text", _load_text(path), ["section", "text"]))
            except Exception:
                log.exception("knowledge 로드 실패 — 건너뜀: %s", name)
        kb = cls(sources)
        log.info("knowledge 로드: %s", kb.summary())
        return kb

    @property
    def record_count(self) -> int:
        return sum(len(s.records) for s in self.sources.values())

    def summary(self) -> str:
        return ", ".join(f"{n}({len(s.records)})" for n, s in self.sources.items()) or "없음"

    def catalog(self) -> str:
        """도구 설명에 넣을 데이터 목록. 시작 시 고정이라 프롬프트 캐시를 깨지 않는다."""
        if not self.sources:
            return "(등록된 데이터 없음)"
        lines = []
        for n, s in self.sources.items():
            cols = ", ".join(s.columns[:20])
            lines.append(f"- {n}: {len(s.records)}건" + (f" / 컬럼: {cols}" if s.kind == "table" else " / 문서"))
        return "\n".join(lines)

    def search(self, query: str = "", *, source: str | None = None, filters: dict[str, Any] | None = None,
               limit: int = 10) -> dict[str, Any]:
        """키워드(공백 구분, 모두 포함일수록 높은 점수) + 컬럼 필터(부분 일치, 공백·대소문자 무시)."""
        limit = max(1, min(int(limit or 10), 50))
        names = [n for n in self.sources if not source or source in (n, Path(n).stem)]
        if source and not names:
            return {"error": f"source '{source}' 없음", "available": list(self.sources)}

        terms = [_norm(t) for t in (query or "").split() if t.strip()]
        filt = {k: _norm(v) for k, v in (filters or {}).items() if str(v).strip()}
        hits = []
        for n in names:
            for rec in self.sources[n].records:
                if filt and not all(_norm(rec.get(k, "")).find(v) >= 0 for k, v in filt.items()):
                    continue
                if terms:
                    blob = _norm(" ".join(str(v) for v in rec.values()))
                    score = sum(1 for t in terms if t in blob)
                    if score == 0:
                        continue
                else:
                    score = 1
                hits.append((score, n, rec))
        hits.sort(key=lambda h: -h[0])
        return {
            "total_matches": len(hits),
            "returned": min(len(hits), limit),
            "results": [{"source": n, **rec} for _, n, rec in hits[:limit]],
        }

def inline_text(root: Path, exclude: list[str] | None = None) -> tuple[str, list[str]]:
    """knowledge/ 아래 텍스트 자료(md·txt, raw 제외)를 시스템 프롬프트에 붙일 한 덩어리로.
    자료가 작을 때 검색 도구 왕복 없이 바로 답하게 해 응답 속도를 줄인다 (KNOWLEDGE_INLINE).
    exclude(상대 경로 glob)에 걸린 큰 원장·표는 빼고 그 경로 목록을 돌려준다 — knowledge_search로 찾게 한다."""
    import fnmatch
    parts, skipped = [], []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if (not path.is_file() or path.name.startswith(".") or path.suffix.lower() not in TEXT_EXT
                or any(p in SKIP_DIRS for p in rel.parts[:-1])):
            continue
        name = rel.as_posix()
        if any(fnmatch.fnmatch(name, pat) for pat in (exclude or [])):
            skipped.append(name)
            continue
        parts.append(f"<자료 파일=\"{name}\">\n{path.read_text(encoding='utf-8').strip()}\n</자료>")
    return "\n\n".join(parts), skipped
