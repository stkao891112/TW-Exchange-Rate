import os
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main


class TestBankParsers(unittest.TestCase):
    def test_parse_ctbc_html_valid(self):
        html = (
            '{"unitCurrency":"USD","targetCurrency":"TWD",'
            '"cashBuyRate":"32.5560","cashSellRate":"33.2730",'
            '"spotBuyRate":"32.8620","spotSellRate":"33.0620"}'
        )
        res = main.parse_ctbc_html(html)
        self.assertEqual(res["name"], "CTBC Bank")
        self.assertAlmostEqual(res["buy"], 32.862)
        self.assertAlmostEqual(res["sell"], 33.062)

    def test_parse_ctbc_html_invalid(self):
        with self.assertRaises(ValueError):
            main.parse_ctbc_html("<html>no quote</html>")

    def test_parse_bot_snapshot_valid(self):
        snap = {
            "quotes": [
                {
                    "quoteSeriesId": "fx3:bot:cash:branch:TW:-:USD-TWD",
                    "fromCurrency": "USD",
                    "toCurrency": "TWD",
                    "sourceQuote": {"providerBuyPrice": "32.54", "providerSellPrice": "33.21"},
                },
                {
                    "quoteSeriesId": "fx3:bot:account:online:TW:-:USD-TWD",
                    "fromCurrency": "USD",
                    "toCurrency": "TWD",
                    "sourceQuote": {"providerBuyPrice": "32.86500", "providerSellPrice": "33.01500"},
                },
            ]
        }
        res = main.parse_bot_snapshot(snap)
        self.assertEqual(res["name"], "Bank of Taiwan")
        self.assertAlmostEqual(res["buy"], 32.865)
        self.assertAlmostEqual(res["sell"], 33.015)

    def test_parse_bot_csv_valid_and_waf(self):
        cols = ["USD", "本行買入", "32.54", "32.865"] + ["0"] * 9 + ["33.015"]
        csv_text = "幣別,匯率,現金,即期,...\n" + ",".join(cols)
        res = main.parse_bot_csv(csv_text)
        self.assertAlmostEqual(res["buy"], 32.865)
        self.assertAlmostEqual(res["sell"], 33.015)

        with self.assertRaises(ValueError):
            main.parse_bot_csv("<!DOCTYPE html><html><body>WAF</body></html>")

    def test_parse_esun_json_valid(self):
        payload = {
            "Rates": [
                {"CCY": "JPY/TWD", "BBoardRate": 0.20, "SBoardRate": 0.21},
                {"CCY": "USD/TWD", "BBoardRate": 32.94, "SBoardRate": 33.04},
            ]
        }
        res = main.parse_esun_json(payload)
        self.assertEqual(res["name"], "E.SUN Bank")
        self.assertAlmostEqual(res["buy"], 32.94)
        self.assertAlmostEqual(res["sell"], 33.04)

    def test_parse_findrate_html_valid(self):
        html = """
        <table>
          <tr><td>匯豐銀行</td><td>32.67</td><td>33.27</td><td>32.9235</td><td>33.0235</td><td>15:44</td></tr>
          <tr><td>星展銀行</td><td>32.64</td><td>33.26</td><td>32.854</td><td>33.074</td><td>15:44</td></tr>
        </table>
        """
        res = main.parse_findrate_html(html)
        self.assertIn("DBS Bank", res)
        self.assertIn("HSBC Bank", res)
        self.assertAlmostEqual(res["DBS Bank"]["buy"], 32.854)
        self.assertAlmostEqual(res["DBS Bank"]["sell"], 33.074)
        self.assertAlmostEqual(res["HSBC Bank"]["buy"], 32.9235)
        self.assertAlmostEqual(res["HSBC Bank"]["sell"], 33.0235)

    def test_invalid_spread_rejected(self):
        with self.assertRaises(ValueError):
            main._validate_bank_quote(33.5, 32.0, "BadBank")


class TestApiRatesEndpoint(unittest.TestCase):
    def test_api_rates_includes_all_10_banks(self):
        client = main.app.test_client()
        with patch.object(main, "fetch_max", return_value={"usdt": 33.1, "usdt_buy": 33.1, "usdt_sell": 33.1, "usdc": 33.1, "usdc_buy": 33.1, "usdc_sell": 33.1, "name": "MAX"}), \
             patch.object(main, "fetch_bitopro", return_value={"usdt": 33.2, "usdt_buy": 33.2, "usdt_sell": 33.2, "usdc": 33.2, "usdc_buy": 33.2, "usdc_sell": 33.2, "name": "BitoPro"}), \
             patch.object(main, "fetch_hoyabit", return_value={"usdt": 33.3, "usdt_buy": 33.3, "usdt_sell": 33.3, "usdc": 33.3, "usdc_buy": 33.3, "usdc_sell": 33.3, "name": "HOYABIT"}), \
             patch.object(main, "fetch_line_bank", return_value={"sell": 33.0, "buy": 32.9, "name": "LINE Bank"}), \
             patch.object(main, "fetch_next_bank", return_value={"sell": 33.01, "buy": 32.91, "name": "NEXT Bank"}), \
             patch.object(main, "fetch_cathay_bank", return_value={"sell": 33.02, "buy": 32.92, "name": "CU BANK"}), \
             patch.object(main, "fetch_sinopac_bank", return_value={"sell": 33.03, "buy": 32.93, "name": "SinoPac Bank"}), \
             patch.object(main, "fetch_richart_bank", return_value={"sell": 33.04, "buy": 32.94, "name": "Taishin Bank"}), \
             patch.object(main, "fetch_ctbc_bank", return_value={"sell": 33.06, "buy": 32.86, "name": "CTBC Bank"}), \
             patch.object(main, "fetch_bot_bank", return_value={"sell": 33.015, "buy": 32.865, "name": "Bank of Taiwan"}), \
             patch.object(main, "fetch_esun_bank", return_value={"sell": 33.04, "buy": 32.94, "name": "E.SUN Bank"}), \
             patch.object(main, "fetch_findrate_banks", return_value={
                 "DBS Bank": {"sell": 33.074, "buy": 32.854, "name": "DBS Bank"},
                 "HSBC Bank": {"sell": 33.0235, "buy": 32.9235, "name": "HSBC Bank"},
             }):
            resp = client.get("/api/rates")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            providers = [b["provider"] for b in data["USD_BANK"]]
            self.assertEqual(len(providers), 10)
            for expected in ["CTBC Bank", "Bank of Taiwan", "E.SUN Bank", "DBS Bank", "HSBC Bank"]:
                self.assertIn(expected, providers)


class TestFrontendConsistency(unittest.TestCase):
    def test_index_html_contains_all_10_banks(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "index.html"), "r", encoding="utf-8") as f:
            html = f.read()
        bank_ids = [
            "linebank", "nextbank", "cubank", "sinopac", "richart",
            "ctbc", "bot", "esun", "dbs", "hsbc"
        ]
        for bid in bank_ids:
            self.assertIn(f'id="card-{bid}"', html, f"Missing card-{bid}")
            self.assertIn(f'id="{bid}-rate"', html, f"Missing {bid}-rate")
            self.assertIn(f'id="{bid}-fee-twd"', html, f"Missing {bid}-fee-twd")
            self.assertIn(f'id="{bid}-fee-usd"', html, f"Missing {bid}-fee-usd")
            self.assertIn(f'id="{bid}-usd"', html, f"Missing {bid}-usd")
            self.assertIn(f'id="{bid}-fee-note"', html, f"Missing {bid}-fee-note")
            self.assertIn(f'id="{bid}-diff"', html, f"Missing {bid}-diff")
        self.assertIn("updateBestBank", html)
        self.assertIn("getStandardBankFee", html)


if __name__ == "__main__":
    unittest.main()
