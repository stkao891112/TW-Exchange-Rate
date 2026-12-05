import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main

EX = lambda name, v: {"usdt": v, "usdt_buy": v, "usdt_sell": v, "usdc": v, "usdc_buy": v, "usdc_sell": v, "name": name}
BK = lambda name, s, b: {"sell": s, "buy": b, "name": name}

ORIGINAL_FEES = {
    "HOYABIT": {
        "USDT": {"ERC20": 1.5, "AVAX": 0.14, "Polygon": 0.1, "BNB": 0.02, "TRON": 2.9},
        "USDC": {"ERC20": 1.2, "Polygon": 0.1, "ARB": 0.11},
    },
    "MAX": {
        "USDT": {"ERC20": 0.4, "TRON": 3, "Polygon": 0.02, "BNB": 0.02, "ARB": 0.11, "AVAX": 0, "Aptos": 0.11},
        "USDC": {"ERC20": 0.5, "Polygon": 0.02, "Solana": 0.32, "ARB": 0.11},
    },
    "BitoPro": {
        "USDT": {"ERC20": 0.3, "TRON": 2.5, "BNB": 0.1, "Polygon": 0.1},
        "USDC": {"ERC20": 0.3, "BNB": 0.15, "Polygon": 0.15},
    },
}


def _all_ok_patches(counter=None):
    def wrap(value):
        def f():
            if counter is not None:
                counter["n"] += 1
            return value
        return f
    mapping = {
        "fetch_max": EX("MAX", 33.1),
        "fetch_bitopro": EX("BitoPro", 33.2),
        "fetch_hoyabit": EX("HOYABIT", 33.3),
        "fetch_line_bank": BK("LINE Bank", 33.0, 32.9),
        "fetch_next_bank": BK("NEXT Bank", 33.01, 32.91),
        "fetch_cathay_bank": BK("CU BANK", 33.02, 32.92),
        "fetch_sinopac_bank": BK("SinoPac Bank", 33.03, 32.93),
        "fetch_richart_bank": BK("Taishin Bank", 33.04, 32.94),
        "fetch_ctbc_bank": BK("CTBC Bank", 33.06, 32.86),
        "fetch_bot_bank": BK("Bank of Taiwan", 33.015, 32.865),
        "fetch_esun_bank": BK("E.SUN Bank", 33.04, 32.94),
        "fetch_findrate_banks": {"DBS Bank": BK("DBS Bank", 33.074, 32.854),
                                 "HSBC Bank": BK("HSBC Bank", 33.0235, 32.9235)},
    }
    return {k: wrap(v) for k, v in mapping.items()}


class RatesApiBase(unittest.TestCase):
    def setUp(self):
        main.clear_rates_cache()
        self.client = main.app.test_client()

    def tearDown(self):
        main.clear_rates_cache()


class TestRatesCache(RatesApiBase):
    def test_cache_hit_does_not_refetch(self):
        counter = {"n": 0}
        with patch.multiple(main, **_all_ok_patches(counter)):
            r1 = self.client.get("/api/rates").get_json()
            calls = counter["n"]
            self.assertEqual(calls, 12)  # 12 個 fetcher 各一次（FindRate 只抓一次）
            r2 = self.client.get("/api/rates").get_json()
            self.assertEqual(counter["n"], calls)
            self.assertEqual(r1["fetched_at"], r2["fetched_at"])
            self.client.get("/api/rates?refresh=1")
            self.assertEqual(counter["n"], calls * 2)

    def test_cache_header_and_structure(self):
        with patch.multiple(main, **_all_ok_patches()):
            resp = self.client.get("/api/rates")
        self.assertEqual(resp.headers["Cache-Control"], "public, s-maxage=30, stale-while-revalidate=30")
        data = resp.get_json()
        self.assertEqual(data["errors"], {})
        self.assertTrue(data["fetched_at"].endswith("+08:00"))
        self.assertEqual([x["provider"] for x in data["USDT"]], ["MAX", "BitoPro", "HOYABIT"])
        self.assertEqual(set(data["USDT"][0]), {"provider", "rate", "buy", "sell"})
        self.assertEqual(set(data["USD_BANK"][0]), {"provider", "sell", "buy"})
        self.assertEqual(len(data["USD_BANK"]), 10)
        self.assertEqual(data["WITHDRAW_FEES"]["updated"], "2026-12-05")


class TestRatesConcurrency(RatesApiBase):
    def test_refresh_is_not_cached_by_cdn(self):
        with patch.multiple(main, **_all_ok_patches()):
            resp = self.client.get("/api/rates?refresh=1")
        self.assertEqual(resp.headers["Cache-Control"], "no-store")

    def test_concurrent_cold_requests_fetch_once(self):
        import threading, time as _t
        counter = {"n": 0}
        patches = _all_ok_patches(counter)
        slow_max = patches["fetch_max"]
        def slow():
            _t.sleep(0.2)
            return slow_max()
        patches["fetch_max"] = slow
        with patch.multiple(main, **patches):
            results = []
            threads = [threading.Thread(target=lambda: results.append(main.get_rates_data())) for _ in range(5)]
            for t in threads: t.start()
            for t in threads: t.join()
        self.assertEqual(counter["n"], 12)  # 5 個同時請求只抓一輪
        self.assertEqual(len({r["fetched_at"] for r in results}), 1)


class TestRatesErrors(RatesApiBase):
    def test_errors_list_failed_providers(self):
        patches = _all_ok_patches()
        patches["fetch_max"] = lambda: None

        def boom():
            raise RuntimeError("timeout")
        patches["fetch_esun_bank"] = boom
        patches["fetch_findrate_banks"] = lambda: {"DBS Bank": BK("DBS Bank", 33.074, 32.854)}
        with patch.multiple(main, **patches):
            data = self.client.get("/api/rates").get_json()
        self.assertEqual(set(data["errors"]), {"MAX", "E.SUN Bank", "HSBC Bank"})
        self.assertIn("timeout", data["errors"]["E.SUN Bank"])
        self.assertNotIn("MAX", [x["provider"] for x in data["USDT"]])
        self.assertEqual(len(data["USD_BANK"]), 8)


class TestWithdrawFeesJson(unittest.TestCase):
    def test_json_matches_original_26_numbers(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "withdraw_fees.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["updated"], "2026-12-05")
        self.assertEqual(data["fees"], ORIGINAL_FEES)
        self.assertEqual(main.WITHDRAW_FEES, ORIGINAL_FEES)
        n = sum(len(chains) for coins in data["fees"].values() for chains in coins.values())
        self.assertEqual(n, 26)

    def test_endpoint_has_updated(self):
        data = main.app.test_client().get("/api/withdraw-fees").get_json()
        self.assertEqual(data["updated"], "2026-12-05")
        self.assertIn("USDT", data)


if __name__ == "__main__":
    unittest.main()
