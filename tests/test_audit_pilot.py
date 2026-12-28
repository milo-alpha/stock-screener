import unittest

from screener import audit_pilot as AP


class AuditPilotTest(unittest.TestCase):
    def test_classify_index(self):
        text = ("Vanguard Mega Cap Growth Index Fund seeks to track "
                "the performance of a benchmark index.")
        disp, excerpt = AP.classify_prospectus(
            text, "VANGUARD MEGA CAP GROWTH INDEX FUND")
        self.assertEqual(disp, "supported_index")
        self.assertIn("track", excerpt)

    def test_classify_active(self):
        text = ("New Perspective Fund is actively managed; portfolio "
                "managers select securities worldwide.")
        disp, _ = AP.classify_prospectus(text, "New Perspective Fund")
        self.assertEqual(disp, "supported_active")

    def test_classify_mixed_earliest_wins(self):
        # Objective language precedes generic active risk text.
        text = ("Acme Fund seeks to track an index and is actively "
                "managed to outperform it.")
        disp, _ = AP.classify_prospectus(text, "Acme Fund")
        self.assertEqual(disp, "supported_index")

    def test_validate_labels(self):
        AP._validate_labels([{"blindId": "B01",
                              "comparability": "comparable",
                              "finding": "no_contradiction"}])
        with self.assertRaises(ValueError):
            AP._validate_labels([{"blindId": "B01",
                                  "comparability": "non_comparable",
                                  "finding": "no_contradiction"}])

    def test_kappa_perfect(self):
        out = AP._kappa([("a", "a"), ("b", "b")])
        self.assertEqual(out["rawAgreement"], 1.0)
        self.assertEqual(out["kappa"], 1.0)


if __name__ == "__main__":
    unittest.main()
