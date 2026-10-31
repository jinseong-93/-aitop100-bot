"""agent·tools·knowledge·memory·action_server 단위 테스트 (LLM·네트워크 없이)."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from bot.agent import LLMAgent, load_system_prompt
from bot.config import ROOT
from bot.config import ConfigError
from bot.knowledge import KnowledgeBase
from bot.llm import LLMResponse, ToolCall
from bot.memory import Memory
from bot.tools import Tool, ToolError, ToolRegistry
from bot.tools import action_server, knowledge_search


class FakeLLM:
    """script: 각 호출에 돌려줄 (text, [(name, input)]) 목록."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []  # (messages 사본, allow_tools)

    async def create(self, system, messages, tools, *, allow_tools=True, context=""):
        self.calls.append((json.loads(json.dumps(messages, default=str)), allow_tools, context))
        text, tcs = self.script.pop(0) if self.script else ("끝", [])
        calls = [ToolCall(id=f"t{len(self.calls)}_{i}", name=n, input=inp) for i, (n, inp) in enumerate(tcs)]
        if not allow_tools:
            calls = []
        content = ([{"type": "text", "text": text}] if text else []) + [
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls]
        return LLMResponse(text=text, tool_calls=calls, stop_reason="tool_use" if calls else "end_turn",
                           assistant_message={"role": "assistant", "content": content},
                           usage={"input": 10, "output": 5}, model="fake")

    def tool_results_message(self, results):
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": t, "content": c, **({"is_error": True} if e else {})}
            for t, c, e in results]}

    def system_note(self, text):
        return {"role": "system", "content": text}

    async def aclose(self):
        pass


def registry_with(*tools):
    r = ToolRegistry()
    for t in tools:
        r.register(t)
    return r


async def echo_tool(inp):
    return {"got": inp}


async def boom_tool(inp):
    raise RuntimeError("secret internal detail")


class AgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mem = Memory(":memory:", turns=10)

    def tearDown(self):
        self.mem.close()

    def agent(self, llm, registry=None, **kw):
        return LLMAgent(llm, registry or ToolRegistry(), self.mem, "SYS", **kw)

    async def test_plain_answer_and_memory(self):
        llm = FakeLLM([("안녕하세요", [])])
        r = await self.agent(llm).run("u1", "hi")
        self.assertEqual(r.text, "안녕하세요")
        self.assertEqual(self.mem.history("u1"), [{"role": "user", "content": "hi"},
                                                  {"role": "assistant", "content": "안녕하세요"}])
        self.assertIn("서버 시각", llm.calls[0][2])

    async def test_tool_loop(self):
        llm = FakeLLM([("", [("echo", {"x": 1}), ("echo", {"x": 2})]), ("결과입니다", [])])
        r = await self.agent(llm, registry_with(Tool("echo", "d", {"type": "object"}, echo_tool))).run("u1", "q")
        self.assertEqual(r.text, "결과입니다")
        self.assertEqual([t["name"] for t in r.meta["tools"]], ["echo", "echo"])
        msgs = llm.calls[1][0]
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user"])
        results = msgs[2]["content"]
        self.assertEqual(len(results), 2)  # 병렬 호출 결과는 한 메시지에
        self.assertEqual(json.loads(results[0]["content"]), {"got": {"x": 1}})

    async def test_tool_error_returned_not_leaked(self):
        llm = FakeLLM([("", [("boom", {}), ("nope", {})]), ("확인되지 않았어요", [])])
        r = await self.agent(llm, registry_with(Tool("boom", "d", {"type": "object"}, boom_tool))).run("u1", "q")
        results = llm.calls[1][0][2]["content"]
        self.assertTrue(all(x.get("is_error") for x in results))
        self.assertNotIn("secret internal detail", results[0]["content"])
        self.assertIn("알 수 없는 도구", results[1]["content"])
        self.assertEqual([t["ok"] for t in r.meta["tools"]], [False, False])

    async def test_max_rounds_forces_answer(self):
        llm = FakeLLM([("", [("echo", {})])] * 10)
        r = await self.agent(llm, registry_with(Tool("echo", "d", {"type": "object"}, echo_tool)),
                             max_tool_rounds=2).run("u1", "q")
        self.assertEqual(len(llm.calls), 3)
        self.assertEqual([c[1] for c in llm.calls], [True, True, False])
        self.assertEqual(r.meta["rounds"], 3)

    async def test_history_used_and_greeting_first_turn_only(self):
        a = self.agent(FakeLLM([("A1", []), ("A2", [])]), greeting="반가워요")
        r1 = await a.run("u1", "q1")
        r2 = await a.run("u1", "q2")
        self.assertEqual(r1.text, "반가워요\n\nA1")
        self.assertEqual(r2.text, "A2")
        self.assertEqual(self.mem.history("u1")[1]["content"], "A1")  # 인사말은 기억에 넣지 않음

    async def test_empty_answer_fallback(self):
        r = await self.agent(FakeLLM([("", [])]), empty_text="EMPTY").run("u1", "q")
        self.assertEqual(r.text, "EMPTY")

    async def test_refusal(self):
        class RefusingLLM(FakeLLM):
            async def create(self, *a, **k):
                resp = await super().create(*a, **k)
                resp.refusal_category = "cyber"
                return resp

        r = await self.agent(RefusingLLM([("x", [])]), refusal_text="NO").run("u1", "q")
        self.assertEqual(r.text, "NO")
        self.assertEqual(self.mem.history("u1"), [])


class MemoryTest(unittest.TestCase):
    def test_turn_limit_and_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "m.db"
            m = Memory(path, turns=2)
            for i in range(5):
                m.append("u", f"q{i}", f"a{i}")
            m.append("other", "x", "y")
            self.assertEqual([h["content"] for h in m.history("u")], ["q3", "a3", "q4", "a4"])
            m.close()
            m2 = Memory(path, turns=2)  # 재시작해도 유지
            self.assertTrue(m2.has_history("u"))
            self.assertFalse(m2.has_history("nobody"))
            m2.close()


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "재고.csv").write_text("품목,수량,단위\n사과,120,kg\n배,30,kg\n광어,40,마리\n", encoding="utf-8")
        (root / "cp.csv").write_bytes("품목,가격\n감,1000\n".encode("cp949"))
        (root / "rules.json").write_text(json.dumps({"items": [{"규칙": "당일 어획분 우선 출하"}]},
                                                    ensure_ascii=False), encoding="utf-8")
        (root / "guide.md").write_text("# 출하\n오전 9시 마감\n# 반품\n3일 이내", encoding="utf-8")
        (root / "raw").mkdir()
        (root / "raw" / "secret.csv").write_text("a\n1\n", encoding="utf-8")
        self.kb = KnowledgeBase.load(root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_load(self):
        self.assertEqual(sorted(self.kb.sources), ["cp.csv", "guide.md", "rules.json", "재고.csv"])
        self.assertEqual(self.kb.record_count, 3 + 1 + 1 + 2)
        self.assertIn("재고.csv: 3건", self.kb.catalog())

    def test_search(self):
        r = self.kb.search("광어")
        self.assertEqual(r["results"][0]["수량"], "40")
        r = self.kb.search(filters={"품목": "사 과"})  # 공백 무시
        self.assertEqual(len(r["results"]), 1)
        r = self.kb.search("반품", source="guide")
        self.assertEqual(r["results"][0]["section"], "반품")
        self.assertEqual(self.kb.search("감")["results"][0]["가격"], "1000")  # cp949
        self.assertIn("error", self.kb.search("x", source="없는파일"))
        self.assertEqual(self.kb.search("고래")["total_matches"], 0)

    def test_tool_registered(self):
        reg = ToolRegistry()
        knowledge_search.register(reg, self.kb)
        spec = reg.specs()[0]
        self.assertEqual(spec["name"], "knowledge_search")
        self.assertIn("재고.csv", spec["description"])
        run = asyncio.run(reg.execute("knowledge_search", {"query": "사과"}))
        self.assertTrue(run.ok)
        self.assertIn("120", run.content)


class RegistryTest(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_and_tool_error_and_truncation(self):
        async def slow(inp):
            await asyncio.sleep(1)

        async def bad(inp):
            raise ToolError("품목을 입력하세요")

        async def big(inp):
            return "x" * 20000

        reg = registry_with(Tool("slow", "", {}, slow, timeout_sec=0.05), Tool("bad", "", {}, bad),
                            Tool("big", "", {}, big))
        self.assertIn("시간 초과", (await reg.execute("slow", {})).content)
        self.assertEqual((await reg.execute("bad", {})).content, "Error: 품목을 입력하세요")
        self.assertLess(len((await reg.execute("big", {})).content), 8200)
        with self.assertRaises(ValueError):
            reg.register(Tool("big", "", {}, big))


class ActionServerTest(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_tools(self):
        seen = []

        def h(req):
            seen.append((req.method, str(req.url), req.headers.get("Authorization"), req.content))
            if req.method == "GET" and len(seen) == 1:
                return httpx.Response(503)
            return httpx.Response(200, json={"ok": True})

        client = action_server.ActionServerClient("https://act.example/api", "KEY",
                                                  transport=httpx.MockTransport(h), retry_delay=0)
        eps = [
            action_server.Endpoint("get_item", "조회", "GET", "/items/{item_id}",
                                   {"type": "object", "properties": {"item_id": {"type": "string"}}}),
            action_server.Endpoint("create_order", "주문", "POST", "/orders", {"type": "object"}, mutating=True),
        ]
        reg = ToolRegistry()
        self.assertEqual(action_server.register(reg, client, eps), 2)
        self.assertIn("[접수]", reg.specs()[1]["description"])

        r = await reg.execute("get_item", {"item_id": "A1", "detail": "y"})
        self.assertTrue(r.ok)
        self.assertEqual(seen[1][:3], ("GET", "https://act.example/api/items/A1?detail=y", "Bearer KEY"))
        self.assertEqual(len(seen), 2)  # 503 → GET 1회 재시도

        r = await reg.execute("create_order", {"item": "사과", "quantity": 3})
        self.assertEqual(json.loads(seen[2][3]), {"item": "사과", "quantity": 3})

        r = await reg.execute("get_item", {})
        self.assertFalse(r.ok)
        self.assertIn("item_id", r.content)
        await client.aclose()

    async def test_no_client_no_tools(self):
        self.assertEqual(action_server.register(ToolRegistry(), None), 0)

    async def test_openapi_tools_and_tc_header(self):
        server, eps = action_server.load_openapi(ROOT / "prompts" / "action_api.json")
        self.assertTrue(server.startswith("https://"))
        by = {e.name: e for e in eps}
        self.assertEqual(len(eps), 40)                       # API-01~40 (초기화 API는 operationId가 달라 제외)
        self.assertNotIn("reset", " ".join(by))
        self.assertEqual(by["api_11"].query_params, ("order_no",))
        self.assertTrue(by["api_29"].mutating and not by["api_07"].mutating)

        seen = []

        def h(req):
            seen.append(req)
            if req.url.path == "/api/orders/999":
                return httpx.Response(404)
            return httpx.Response(200, json={"ok": True})

        client = action_server.ActionServerClient(server, "aitop100_x", transport=httpx.MockTransport(h))
        reg = ToolRegistry()
        action_server.register(reg, client, eps)

        r = await reg.execute("api_07", {"order_no": "100100003"})
        self.assertFalse(r.ok)                                # TC ID 없으면 호출하지 않는다
        self.assertEqual(seen, [])

        token = action_server.current_test_case.set("L-03")
        try:
            await reg.execute("api_11", {"order_no": "100100004"})
            self.assertEqual(str(seen[-1].url), server + "/api/shipments?order_no=100100004")
            self.assertEqual(seen[-1].headers["X-Aitop100-Test-Case-Id"], "L-03")
            self.assertEqual(seen[-1].headers["Authorization"], "Bearer aitop100_x")

            await reg.execute("api_24", {"order_no": "1001", "new_address": "경기 성남시"})
            self.assertEqual(seen[-1].url.path, "/api/orders/1001/address-change-requests")
            self.assertEqual(json.loads(seen[-1].content), {"new_address": "경기 성남시"})

            r = await reg.execute("api_07", {"order_no": "999"})
            self.assertIn("대상 없음", r.content)
        finally:
            action_server.current_test_case.reset(token)
        await client.aclose()


class TestCaseIdTest(unittest.TestCase):
    def test_find(self):
        f = action_server.find_test_case_id
        self.assertEqual(f("X-Aitop100-Test-Case-Id: Y-24"), "Y-24")
        self.assertEqual(f("TC ID: R-05-a 입니다"), "R-05-a")
        self.assertEqual(f("[L-03] 주소 바꿔주세요"), "L-03")
        self.assertIsNone(f("로트 KD-WTM-370624-03, SKU WTM-STD-8, 주문 100100033, PAY-3706-0003, MB-77016"))
        self.assertIsNone(f("주소 잘못 넣었어요"))

    def test_new_case_clears_memory(self):
        mem = Memory(":memory:", 10)
        agent = LLMAgent(None, ToolRegistry(), mem, "sys")  # type: ignore[arg-type]
        self.assertEqual(agent._test_case("u", "TC ID: L-03"), "L-03")
        mem.append("u", "질문", "답")
        self.assertEqual(agent._test_case("u", "그 다음 질문"), "L-03")
        self.assertTrue(mem.has_history("u"))
        self.assertEqual(agent._test_case("u", "TC ID: L-05"), "L-05")
        self.assertFalse(mem.has_history("u"))


class PromptTest(unittest.TestCase):
    def test_load_system_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "system.md"
            with self.assertRaises(ConfigError):
                load_system_prompt(p)
            p.write_text("<!-- 메모 -->\n   ", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_system_prompt(p)
            p.write_text("<!-- 메모 -->\n규칙", encoding="utf-8")
            self.assertEqual(load_system_prompt(p), "규칙")


if __name__ == "__main__":
    unittest.main()
