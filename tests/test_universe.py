import unittest

from screener.data import merge_universe, parse_constituents_table

TABLE = """
<table class="wikitable sortable">
<tr><th>Ticker</th><th>Company</th><th>GICS Sector</th></tr>
<tr><td>AAA</td><td>Alpha</td><td>Industrials</td></tr>
<tr><td>BRK.B</td><td>Berkshire</td><td>Financials</td></tr>
<tr><td>AAA</td><td>Alpha dup</td><td>Industrials</td></tr>
</table>
<table><tr><th>Year</th><th>Close</th></tr><tr><td>2020</td><td>1</td></tr></table>
"""


def snap(index, rows):
    return {"index": index, "source": f"test {index}", "snapshotDate": "2026-12-17",
            "retrievedAt": "2026-12-17T00:00:00+00:00", "count": len(rows),
            "constituents": [{"symbol": s, "symbol_raw": s, "name": n, "sector": sec}
                             for s, n, sec in rows]}


class TestUniverse(unittest.TestCase):
    def test_parse_table_dedupes_and_normalises_symbol(self):
        out = parse_constituents_table(TABLE, 2)
        self.assertEqual([c["symbol"] for c in out], ["AAA", "BRK-B"])
        self.assertEqual(out[0]["sector"], "Industrials")

    def test_parse_table_min_rows(self):
        with self.assertRaises(RuntimeError):
            parse_constituents_table(TABLE, 90)

    def test_merge_union_memberships_overlap(self):
        u = merge_universe({
            "SPX": snap("SPX", [("AAA", "Alpha", "Industrials"),
                                ("BBB", "Beta", "Financials")]),
            "NDX": snap("NDX", [("BBB", "Beta", "Financials"),
                                ("CCC", "Gamma", "Information Technology")]),
            "DJI": snap("DJI", [("BBB", "Beta", "Banks"),
                                ("DDD", "Delta", "Energy")]),
        })
        self.assertEqual(u["count"], 4)
        self.assertEqual(u["indexCounts"], {"SPX": 2, "NDX": 2, "DJI": 2})
        self.assertEqual(u["overlap"]["SPX&NDX"], 1)
        self.assertEqual(u["overlap"]["SPX&DJI"], 1)
        self.assertEqual(u["overlap"]["SPX&NDX&DJI"], 1)
        self.assertEqual(u["newVsSpx"], ["CCC", "DDD"])
        by = {c["symbol"]: c for c in u["constituents"]}
        self.assertEqual(by["BBB"]["indices"], ["SPX", "NDX", "DJI"])
        self.assertEqual(by["BBB"]["sector"], "Financials")  # GICS beats DJI industry
        self.assertEqual(by["CCC"]["indices"], ["NDX"])
        # SPX order first, then NDX-only, then DJI-only
        self.assertEqual([c["symbol"] for c in u["constituents"]],
                         ["AAA", "BBB", "CCC", "DDD"])


if __name__ == "__main__":
    unittest.main()
