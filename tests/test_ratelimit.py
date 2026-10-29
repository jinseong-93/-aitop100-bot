import unittest

from bot.ratelimit import DAILY, USER, RateLimiter


class RateLimiterTest(unittest.TestCase):
    def test_user_window_slides(self):
        r = RateLimiter(user_max=2, user_window_sec=10, daily_max=0)
        self.assertIsNone(r.check("u", 0))
        self.assertIsNone(r.check("u", 1))
        self.assertEqual(r.check("u", 2), USER)
        self.assertIsNone(r.check("u", 11))   # 첫 기록이 창 밖으로 빠짐
        self.assertIsNone(r.check("other", 2))

    def test_daily(self):
        r = RateLimiter(user_max=0, daily_max=3)
        self.assertEqual([r.check(f"u{i}", i) for i in range(5)], [None, None, None, DAILY, DAILY])

    def test_disabled(self):
        r = RateLimiter(0, 0, 0)
        self.assertTrue(all(r.check("u", i) is None for i in range(1000)))

    def test_limited_not_counted_toward_daily(self):
        r = RateLimiter(user_max=1, user_window_sec=100, daily_max=10)
        r.check("u", 0)
        for i in range(5):
            r.check("u", i + 1)                 # 사용자 제한에 걸린 건 하루 카운트에 안 들어감
        self.assertEqual(r.daily_count, 1)


if __name__ == "__main__":
    unittest.main()
