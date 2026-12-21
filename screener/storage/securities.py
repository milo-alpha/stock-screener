"""Stable security IDs (Sol Phase 2).

Ticker is a label, not an identity: tickers get renamed and reused,
and one issuer CIK covers several share classes (GOOG/GOOGL,
BRK-A/BRK-B), so CIK alone must never key a security. Identity lives
in this registry: security_id (SEC000001, assigned once, never
reused) plus effective-dated identifiers (ticker/cusip/figi, at most
one active owner each). Matching order: FIGI > CUSIP > ticker, with
two guards -- a ticker whose issuer CIK changed is a reuse (new
security, old identifier closed), and an unambiguous same-CIK rename
(exactly one departing ticker, exactly one arriving) keeps its ID.
Ambiguity is never guessed: conflicting strong identifiers raise.
"""
import re


class AmbiguousIdentity(Exception):
    pass


def _norm_ticker(t):
    return str(t).strip().upper().replace(".", "-")


class SecurityRegistry:
    def __init__(self, conn, clock):
        self.conn = conn
        self.clock = clock

    # ------------------------------------------------------------- lookup
    def _active_owner(self, id_type, value):
        row = self.conn.execute(
            "SELECT security_id FROM security_identifiers "
            "WHERE id_type=? AND id_value=? AND valid_to IS NULL",
            (id_type, value)).fetchone()
        return row[0] if row else None

    def by_ticker(self, ticker):
        return self._active_owner("ticker", _norm_ticker(ticker))

    def get(self, security_id):
        row = self.conn.execute(
            "SELECT * FROM securities WHERE security_id=?",
            (security_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["identifiers"] = [dict(r) for r in self.conn.execute(
            "SELECT id_type,id_value,valid_from,valid_to "
            "FROM security_identifiers WHERE security_id=? "
            "ORDER BY id_type,valid_from", (security_id,))]
        out["ticker"] = next((i["id_value"] for i in out["identifiers"]
                              if i["id_type"] == "ticker"
                              and i["valid_to"] is None), None)
        return out

    def count(self):
        return self.conn.execute(
            "SELECT COUNT(*) FROM securities").fetchone()[0]

    # --------------------------------------------------------------- sync
    def sync(self, constituents, ticker_cik=None):
        """Register a universe snapshot; return {ticker: security_id}.

        constituents: [{symbol, name?, cusip?, figi?}]. ticker_cik:
        {ticker: {cik, title}} (SEC company_tickers shape) or {ticker: cik}.
        Whole sync is one transaction: a conflict rolls everything back.
        """
        ticker_cik = ticker_cik or {}
        incoming = {}
        for c in constituents:
            t = _norm_ticker(c["symbol"])
            if t in incoming:
                raise AmbiguousIdentity(f"duplicate ticker in universe: {t}")
            cik = ticker_cik.get(t) or ticker_cik.get(t.replace("-", "."))
            if isinstance(cik, dict):
                cik = cik.get("cik")
            incoming[t] = {"ticker": t, "name": c.get("name"),
                           "cik": int(cik) if cik else None,
                           "cusip": (c.get("cusip") or None),
                           "figi": (c.get("figi") or None)}
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            rename = self._rename_candidates(incoming)
            out, created = {}, 0
            for t, inc in incoming.items():
                sid = self._match(inc, rename)
                if sid is None:
                    sid = self._create(inc, now)
                    created += 1
                else:
                    self._update(sid, inc, now)
                out[t] = sid
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        return out

    def _rename_candidates(self, incoming):
        """{arriving_ticker: security_id} for unambiguous same-CIK renames."""
        by_cik = {}
        for inc in incoming.values():
            if inc["cik"] and not self._active_owner("ticker", inc["ticker"]):
                by_cik.setdefault(inc["cik"], []).append(inc["ticker"])
        out = {}
        for cik, arriving in by_cik.items():
            if len(arriving) != 1:
                continue
            departing = [r[0] for r in self.conn.execute(
                "SELECT s.security_id FROM securities s "
                "JOIN security_identifiers i ON i.security_id=s.security_id "
                "AND i.id_type='ticker' AND i.valid_to IS NULL "
                "WHERE s.issuer_cik=?", (cik,))
                if self.get(r[0])["ticker"] not in incoming]
            if len(departing) == 1:
                out[arriving[0]] = departing[0]
        return out

    def _match(self, inc, rename):
        strong = {self._active_owner(k, inc[k])
                  for k in ("figi", "cusip") if inc[k]} - {None}
        if len(strong) > 1:
            raise AmbiguousIdentity(
                f"{inc['ticker']}: FIGI/CUSIP point at {sorted(strong)}")
        if strong:
            return strong.pop()
        owner = self._active_owner("ticker", inc["ticker"])
        if owner:
            stored = self.conn.execute(
                "SELECT issuer_cik FROM securities WHERE security_id=?",
                (owner,)).fetchone()[0]
            if inc["cik"] and stored and inc["cik"] != stored:
                return None  # ticker reuse by another issuer: new security
            return owner
        return rename.get(inc["ticker"])

    def _create(self, inc, now):
        cur = self.conn.execute(
            "INSERT INTO securities(security_id,name,issuer_cik,"
            "created_at,updated_at) VALUES ('',?,?,?,?)",
            (inc["name"], inc["cik"], now, now))
        sid = f"SEC{cur.lastrowid:06d}"
        self.conn.execute(
            "UPDATE securities SET security_id=? WHERE seq=?",
            (sid, cur.lastrowid))
        self._set_identifiers(sid, inc, now)
        return sid

    def _update(self, sid, inc, now):
        self.conn.execute(
            "UPDATE securities SET name=COALESCE(?,name), "
            "issuer_cik=COALESCE(?,issuer_cik), updated_at=? "
            "WHERE security_id=?", (inc["name"], inc["cik"], now, sid))
        self._set_identifiers(sid, inc, now)

    def _set_identifiers(self, sid, inc, now):
        for id_type in ("ticker", "cusip", "figi"):
            value = inc[id_type]
            if not value:
                continue
            owner = self._active_owner(id_type, value)
            if owner == sid:
                continue
            if owner is not None:
                # Ticker reuse (guarded in _match) or identifier moved:
                # close the old owner's claim, never share it.
                self.conn.execute(
                    "UPDATE security_identifiers SET valid_to=? "
                    "WHERE id_type=? AND id_value=? AND valid_to IS NULL",
                    (now, id_type, value))
            # Same security, new value for this type (rename): close old.
            self.conn.execute(
                "UPDATE security_identifiers SET valid_to=? "
                "WHERE security_id=? AND id_type=? AND valid_to IS NULL "
                "AND id_value<>?", (now, sid, id_type, value))
            self.conn.execute(
                "INSERT OR IGNORE INTO security_identifiers VALUES (?,?,?,?,NULL)",
                (sid, id_type, value, now))
