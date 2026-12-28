"""Last-good vendor cache with soft/hard TTL (stale-while-revalidate).

Holders: 7d soft / 30d hard. Negative results are cached only when
semantic: confirmed_empty 24h, unsupported 7d. Errors (429/timeout/
parse) never overwrite a last-good row — there is simply no API for it.
"""
import json

DAY = 86400.0
HOLDERS_SOFT = 7 * DAY
HOLDERS_HARD = 30 * DAY
EMPTY_TTL = 1 * DAY
UNSUPPORTED_TTL = 7 * DAY


class VendorCache:
    def __init__(self, conn, clock):
        self.conn = conn
        self.clock = clock

    @staticmethod
    def key(provider, dataset, symbol):
        return f"{provider}:{dataset}:{symbol.upper()}"

    def put_ok(self, provider, dataset, symbol, payload, report_date=None,
               soft=HOLDERS_SOFT, hard=HOLDERS_HARD):
        now = self.clock()
        self._put(provider, dataset, symbol, "ok", payload, report_date,
                  now + soft, now + hard)

    def put_negative(self, provider, dataset, symbol, status):
        """Cache a semantic negative; never destroys last-good.

        If an 'ok' row is still within its hard TTL the negative is
        dropped (returns False): a later empty/unsupported answer
        must not erase servable data. An expired ok row may be
        replaced. Returns True iff the negative was stored.
        """
        assert status in ("confirmed_empty", "unsupported")
        ttl = EMPTY_TTL if status == "confirmed_empty" else UNSUPPORTED_TTL
        now = self.clock()
        cur = self.conn.execute(
            "INSERT INTO vendor_cache VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(cache_key) DO UPDATE SET "
            "status=excluded.status, payload_json=excluded.payload_json, "
            "report_date=excluded.report_date, "
            "fetched_at=excluded.fetched_at, "
            "soft_expires_at=excluded.soft_expires_at, "
            "hard_expires_at=excluded.hard_expires_at, "
            "updated_at=excluded.updated_at "
            "WHERE vendor_cache.status<>'ok' "
            "OR vendor_cache.hard_expires_at<=excluded.fetched_at",
            (self.key(provider, dataset, symbol), provider, dataset,
             symbol.upper(), status, None, None, now,
             now + ttl, now + ttl, now))
        return cur.rowcount == 1

    def _put(self, provider, dataset, symbol, status, payload, report_date,
             soft_exp, hard_exp):
        now = self.clock()
        self.conn.execute(
            "INSERT INTO vendor_cache VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(cache_key) DO UPDATE SET status=excluded.status, "
            "payload_json=excluded.payload_json, "
            "report_date=excluded.report_date, fetched_at=excluded.fetched_at, "
            "soft_expires_at=excluded.soft_expires_at, "
            "hard_expires_at=excluded.hard_expires_at, "
            "updated_at=excluded.updated_at",
            (self.key(provider, dataset, symbol), provider, dataset,
             symbol.upper(), status,
             json.dumps(payload) if payload is not None else None,
             report_date, now, soft_exp, hard_exp, now))

    def get(self, provider, dataset, symbol):
        """Envelope: status fresh|stale|expired|negative|miss.

        fresh: serve, no refresh. stale: serve last-good + refresh in
        background. expired: past hard TTL, do not serve as current.
        negative: confirmed_empty/unsupported still within TTL.
        """
        row = self.conn.execute(
            "SELECT * FROM vendor_cache WHERE cache_key=?",
            (self.key(provider, dataset, symbol),)).fetchone()
        if row is None:
            return {"status": "miss", "data": None}
        now = self.clock()
        env = {"data": json.loads(row["payload_json"])
               if row["payload_json"] else None,
               "reportDate": row["report_date"],
               "fetchedAt": row["fetched_at"],
               "cacheStatus": row["status"]}
        if row["status"] != "ok":
            env["status"] = "negative" if now < row["hard_expires_at"] else "miss"
            if env["status"] == "miss":
                env["data"] = None
            return env
        if now < row["soft_expires_at"]:
            env["status"] = "fresh"
        elif now < row["hard_expires_at"]:
            env["status"] = "stale"
        else:
            env["status"] = "expired"
        return env
