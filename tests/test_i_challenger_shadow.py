import unittest

from screener.i_challenger_shadow import (
    SENSITIVITY_CAPS_PCT, audit_rows, evaluate_capped,
    evaluate_challenger)
from screener.i_v2_shadow import evaluate_candidate


class ChallengerTest(unittest.TestCase):
    def test_positive_prior_below_hurdle_passes(self):
        # ABNB-like: prior +11 vs 64 required, latest strong
        counts = [(1268, 1279, 7000), (1295, 1404, 7000)]
        self.assertEqual(evaluate_candidate(counts)[0], "fail")
        self.assertEqual(evaluate_challenger(counts),
                         ("pass", None))

    def test_negative_prior_reversal_fails(self):
        # ACN-like
        counts = [(2105, 1858, 7000), (1880, 2035, 7000)]
        self.assertEqual(
            evaluate_challenger(counts),
            ("fail", "prior_gain_not_positive"))

    def test_zero_prior_gain_fails_challenger_but_cap0_passes(self):
        counts = [(100, 100, 7000), (100, 120, 7000)]
        self.assertEqual(evaluate_challenger(counts)[0], "fail")
        self.assertEqual(evaluate_capped(counts, 0), "pass")

    def test_latest_must_pass_full_hurdle(self):
        counts = [(100, 130, 7000), (130, 132, 7000)]
        self.assertEqual(
            evaluate_challenger(counts),
            ("fail", "latest_broadening_not_met"))

    def test_unknown_never_coerced(self):
        self.assertEqual(evaluate_challenger([None, (1, 2, 7000)]),
                         ("unknown", "cusip_not_in_aggregate"))
        self.assertEqual(
            evaluate_challenger([(1, 2, 50), (2, 30, 7000)]),
            ("unknown", "panel_too_small"))
        self.assertEqual(evaluate_capped([None, None], 3),
                         "unknown")

    def test_sensitivity_monotonic(self):
        counts = [(1000, 1030, 7000), (1030, 1100, 7000)]
        outs = [evaluate_capped(counts, c)
                for c in SENSITIVITY_CAPS_PCT]
        # 3% prior gain: caps 0,1,2,3 pass; 5 fails
        self.assertEqual(outs, ["pass"] * 4 + ["fail"])

    def test_audit_reconciles(self):
        rows = [
            {"symbol": "A", "v1": "pass", "v2": "fail",
             "v2Reason": "broadening_in_one_pair_only",
             "challenger": "pass",
             "pairCounts": [[1268, 1279, 7000],
                            [1295, 1404, 7000]]},
            {"symbol": "B", "v1": "pass", "v2": "fail",
             "v2Reason": "broadening_in_one_pair_only",
             "challenger": "fail",
             "pairCounts": [[2105, 1858, 7000],
                            [1880, 2035, 7000]]},
            {"symbol": "C", "v1": "fail", "v2": "fail",
             "v2Reason": "broadening_in_one_pair_only",
             "challenger": "fail",
             "pairCounts": [[100, 120, 7000],
                            [120, 121, 7000]]},
            {"symbol": "D", "v1": "fail", "v2": "fail",
             "v2Reason": "broadening_in_neither_pair",
             "challenger": "fail",
             "pairCounts": [[100, 101, 7000],
                            [101, 102, 7000]]},
        ]
        a = audit_rows(rows)
        self.assertEqual(a["onePairFailTotal"], 3)
        self.assertEqual(a["onePairSplit"],
                         {"latest_pass_prior_fail": 2,
                          "prior_pass_latest_fail": 1})
        self.assertTrue(a["onePairCellsReconcile"])
        self.assertEqual(a["v1PassV2FailTotal"], 2)
        self.assertEqual(a["v1PassV2FailPriorGainSign"],
                         {"positive": 1, "negative": 1})
        self.assertTrue(a["v1PassV2FailCellsReconcile"])
        self.assertEqual(a["v1PassV2FailChallengerOutcome"],
                         {"pass": 1, "fail": 1})


if __name__ == "__main__":
    unittest.main()
