import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main


class TestWithdrawFees(unittest.TestCase):
    def setUp(self):
        self.r = main.build_withdraw_fee_ranking()

    def test_counts(self):
        self.assertEqual(len(self.r["USDT"]["overall"]), 5 + 7 + 4)
        self.assertEqual(len(self.r["USDC"]["overall"]), 3 + 4 + 3)

    def test_usdt_overall_first_is_max_avax_zero(self):
        top = self.r["USDT"]["overall"][0]
        self.assertEqual((top["provider"], top["chain"], top["fee"], top["rank"]), ("MAX", "AVAX", 0.0, 1))

    def test_ties_share_rank(self):
        bnb = self.r["USDT"]["by_chain"]["BNB"]
        self.assertEqual([(x["provider"], x["rank"]) for x in bnb],
                         [("HOYABIT", 1), ("MAX", 1), ("BitoPro", 3)])

    def test_usdc_erc20_bitopro_cheapest(self):
        erc = self.r["USDC"]["by_chain"]["ERC20"]
        self.assertEqual(erc[0]["provider"], "BitoPro")
        self.assertEqual([x["fee"] for x in erc], [0.3, 0.5, 1.2])

    def test_endpoint(self):
        res = main.app.test_client().get("/api/withdraw-fees")
        self.assertEqual(res.status_code, 200)
        self.assertIn("by_chain", res.get_json()["USDC"])


if __name__ == "__main__":
    unittest.main()
