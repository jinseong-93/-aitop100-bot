"""지식 데이터 조회 도구."""
from __future__ import annotations

from ..knowledge import KnowledgeBase
from . import Tool, ToolRegistry


def register(registry: ToolRegistry, kb: KnowledgeBase) -> None:
    async def handler(inp: dict) -> dict:
        return kb.search(
            inp.get("query", ""),
            source=inp.get("source") or None,
            filters=inp.get("filters") or None,
            limit=inp.get("limit") or 10,
        )

    registry.register(Tool(
        name="knowledge_search",
        description=(
            "조합의 정제된 내부 데이터(품목·재고·가격·규칙 등)를 조회한다. "
            "수치·사실을 답하기 전에 반드시 이 도구로 확인한다. 결과가 없으면 지어내지 말고 확인되지 않는다고 답한다.\n"
            "query는 공백으로 구분한 키워드(모두 포함한 행이 우선), filters는 {컬럼명: 값} 부분 일치.\n"
            "사용 가능한 데이터:\n" + kb.catalog()
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "검색 키워드. 예: '광어 재고'"},
                "source": {"type": "string", "description": "특정 파일만 조회할 때 파일명(확장자 없어도 됨)"},
                "filters": {
                    "type": "object",
                    "description": "컬럼 조건. 예: {\"품목\": \"사과\"}",
                    "additionalProperties": {"type": "string"},
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "최대 결과 수(기본 10)"},
            },
        },
        handler=handler,
    ))
