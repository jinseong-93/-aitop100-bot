"""kakao.py 단위 테스트. 실행: uv run python -m unittest discover -s tests -v"""
import asyncio
import json
import unittest

import httpx

from bot import kakao as k


class SanitizeTest(unittest.TestCase):
    def test_markdown_removed(self):
        md = "## 재고 현황\n\n**사과**는 `120kg` 남았어요.\n- 배: 30kg\n* 감: 10kg\n> 참고\n---\n[링크](https://a.b)"
        out = k.sanitize(md)
        for sym in ("##", "**", "`", "> ", "---", "]("):
            self.assertNotIn(sym, out)
        self.assertIn("재고 현황", out)
        self.assertIn("사과는 120kg 남았어요.", out)
        self.assertIn("· 배: 30kg", out)
        self.assertIn("· 감: 10kg", out)
        self.assertIn("링크 (https://a.b)", out)

    def test_table(self):
        md = "| 품목 | 수량 |\n|---|:--:|\n| 사과 | 3 |"
        self.assertEqual(k.sanitize(md), "품목 / 수량\n사과 / 3")

    def test_code_fence_keeps_content(self):
        self.assertEqual(k.sanitize("```\nA=1\n```"), "A=1")

    def test_math_not_broken(self):
        self.assertEqual(k.sanitize("3 * 4 = 12"), "3 * 4 = 12")

    def test_empty(self):
        self.assertEqual(k.sanitize(""), "")


class SplitTextTest(unittest.TestCase):
    def test_short_single(self):
        self.assertEqual(k.split_text("안녕하세요"), ["안녕하세요"])

    def test_empty_fallback(self):
        self.assertEqual(k.split_text("   "), [k.EMPTY_FALLBACK])

    def test_paragraph_packing(self):
        paras = ["가" * 400, "나" * 400, "다" * 400]
        chunks = k.split_text("\n\n".join(paras))
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0], paras[0] + "\n\n" + paras[1])
        self.assertTrue(all(len(c) <= 1000 for c in chunks))

    def test_overflow_suffix(self):
        t = "\n\n".join(["가" * 900] * 5)
        chunks = k.split_text(t)
        self.assertEqual(len(chunks), 3)
        self.assertTrue(chunks[-1].endswith(k.MORE_SUFFIX))
        self.assertTrue(all(len(c) <= 1000 for c in chunks))

    def test_long_paragraph_sentences_joined_with_space(self):
        sent = "사과 재고는 충분합니다. "
        t = (sent * 120).strip()  # 한 문단 ~1500자
        chunks = k.split_text(t)
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(len(c) <= 1000 for c in chunks))
        self.assertNotIn("\n", chunks[0])
        self.assertTrue(chunks[0].startswith("사과 재고는 충분합니다. 사과"))

    def test_no_whitespace_hard_cut(self):
        chunks = k.split_text("가" * 2500)
        self.assertEqual([len(c) for c in chunks], [1000, 1000, 500])

    def test_overflow_last_bubble_fits(self):
        chunks = k.split_text("\n\n".join(["가" * 1000] * 4))
        self.assertEqual(len(chunks[-1]), 1000)
        self.assertTrue(chunks[-1].endswith(k.MORE_SUFFIX))


class BuilderTest(unittest.TestCase):
    def test_skill_response_limits(self):
        r = k.skill_response([k.text(str(i)) for i in range(5)],
                             k.quick_replies(*[f"q{i}" for i in range(12)]))
        self.assertEqual(r["version"], "2.0")
        self.assertEqual(len(r["template"]["outputs"]), 3)
        self.assertEqual(len(r["template"]["quickReplies"]), 10)

    def test_empty_outputs_fallback(self):
        r = k.skill_response([])
        self.assertEqual(r["template"]["outputs"][0]["simpleText"]["text"], k.EMPTY_FALLBACK)

    def test_text_truncate(self):
        self.assertEqual(len(k.text("가" * 1500)["simpleText"]["text"]), 1000)

    def test_quick_reply(self):
        q = k.quick_reply("아주아주아주아주긴퀵리플라이라벨입니다")
        self.assertLessEqual(len(q["label"]), 14)
        self.assertEqual(q["action"], "message")
        self.assertEqual(q["messageText"], "아주아주아주아주긴퀵리플라이라벨입니다")
        self.assertEqual(k.quick_replies(("주문", "주문하고 싶어요"))[0]["messageText"], "주문하고 싶어요")

    def test_buttons_horizontal(self):
        btns = [k.button("열네글자까지되는버튼라벨"), k.button("두번째버튼라벨입니다"), k.button("세번째")]
        card = k.text_card("제목", "설명", btns, layout="horizontal")["textCard"]
        self.assertEqual(len(card["buttons"]), 2)
        self.assertTrue(all(len(b["label"]) <= 8 for b in card["buttons"]))
        self.assertEqual(card["buttonLayout"], "horizontal")

    def test_buttons_vertical(self):
        btns = [k.button(f"b{i}") for i in range(5)]
        card = k.basic_card("t", "d" * 300, "https://img", btns)["basicCard"]
        self.assertEqual(len(card["buttons"]), 3)
        self.assertEqual(len(card["description"]), 230)
        self.assertNotIn("buttonLayout", card)

    def test_button_validation(self):
        with self.assertRaises(ValueError):
            k.button("링크", action="webLink")
        self.assertEqual(k.button("전화", action="phone", phone="010")["phoneNumber"], "010")

    def test_list_card(self):
        items = [k.list_item(f"항목{i}", "설명", message_text=f"항목{i}") for i in range(7)]
        card = k.list_card("목록", items)["listCard"]
        self.assertEqual(len(card["items"]), 5)
        self.assertEqual(card["items"][0]["action"], "message")

    def test_text_response(self):
        r = k.text_response("## 제목\n\n**본문**", k.quick_replies("처음으로"))
        self.assertEqual(r["template"]["outputs"], [{"simpleText": {"text": "제목\n\n본문"}}])
        self.assertEqual(r["template"]["quickReplies"][0]["label"], "처음으로")


def _client(handler):
    return k.KakaoClient("TOKEN", transport=httpx.MockTransport(handler), retry_delay=0)


class CallbackTest(unittest.TestCase):
    def run_cb(self, handler):
        async def go():
            c = _client(handler)
            try:
                return await c.callback("CB", k.skill_response([k.text("hi")]))
            finally:
                await c.aclose()
        return asyncio.run(go())

    def test_ok_and_headers(self):
        seen = {}

        def h(req):
            seen["auth"] = req.headers["Authorization"]
            seen["cb"] = req.headers["X-Bot-Callback-Token"]
            seen["body"] = json.loads(req.content)
            return httpx.Response(200, json={"totalCount": 1, "sendCount": 1, "errorCount": 0})

        r = self.run_cb(h)
        self.assertTrue(r.ok)
        self.assertEqual(r.category, "ok")
        self.assertEqual(seen["auth"], "KakaoAK TOKEN")
        self.assertEqual(seen["cb"], "CB")
        self.assertEqual(seen["body"]["skillResponse"]["version"], "2.0")

    def test_partial_error_count(self):
        r = self.run_cb(lambda req: httpx.Response(200, json={"totalCount": 2, "sendCount": 1, "errorCount": 1}))
        self.assertFalse(r.ok)
        self.assertEqual(r.category, "partial")

    def test_881_no_retry(self):
        calls = []

        def h(req):
            calls.append(1)
            return httpx.Response(400, json={"code": -881, "msg": "expired"})

        r = self.run_cb(h)
        self.assertEqual((r.ok, r.code, r.category, len(calls)), (False, -881, "callback_token", 1))

    def test_extras_code_string_or_int(self):
        for raw in ("10001", 10001):
            r = self.run_cb(lambda req, raw=raw: httpx.Response(
                400, json={"code": -870, "msg": "X", "extras": {"code": raw, "message": "유효하지 않은 앱"}}))
            self.assertEqual(r.extras_code, "10001")
            self.assertEqual(r.category, "detail")
            self.assertIn("유효하지 않은 앱", r.message)

    def test_retry_on_minus1_then_ok(self):
        calls = []

        def h(req):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(400, json={"code": -1, "msg": "internal"})
            return httpx.Response(200, json={"totalCount": 1, "sendCount": 1, "errorCount": 0})

        r = self.run_cb(h)
        self.assertTrue(r.ok)
        self.assertEqual(r.attempts, 2)

    def test_connect_error_retried_once(self):
        calls = []

        def h(req):
            calls.append(1)
            raise httpx.ConnectError("down", request=req)

        r = self.run_cb(h)
        self.assertEqual((r.ok, r.category, len(calls)), (False, "network", 2))

    def test_read_timeout_not_retried(self):
        calls = []

        def h(req):
            calls.append(1)
            raise httpx.ReadTimeout("slow", request=req)

        r = self.run_cb(h)
        self.assertEqual((r.ok, len(calls)), (False, 1))

    def test_non_json_error(self):
        r = self.run_cb(lambda req: httpx.Response(502, text="Bad Gateway"))
        self.assertFalse(r.ok)
        self.assertEqual(r.attempts, 2)  # 5xx는 1회 재시도


if __name__ == "__main__":
    unittest.main()

class StrayPrefixTest(unittest.TestCase):
    def test_thinking_prefix_same_line(self):
        self.assertEqual(k.sanitize("thinking요청 거절하고 안내.죄송하지만 어렵습니다."), "죄송하지만 어렵습니다.")

    def test_antml_prefix_sentence(self):
        out = k.sanitize("antml:reasoning_effort" + chr(0x2060) + "는 낮게 설정되어 있지만, 답합니다. 안녕하세요, 상담입니다.")
        self.assertEqual(out, "안녕하세요, 상담입니다.")

    def test_thinking_line_dropped(self):
        self.assertEqual(k.sanitize("thinking: 거절" + chr(10) + "안녕하세요"), "안녕하세요")

    def test_normal_text_untouched(self):
        self.assertEqual(k.sanitize("생각보다 빨리 도착했어요."), "생각보다 빨리 도착했어요.")
