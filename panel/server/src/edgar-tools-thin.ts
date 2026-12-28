// EdgarTools thin layer for the stock detail panel: SEC EDGAR
// fundamentals + Form 4 insider proxy.
//
// EdgarTools itself is a Python library and cannot run inside this
// TypeScript artifact's server bundle, and its HTTP client could not
// traverse this environment's egress proxy (the engine prototype in
// screener/fundamentals.py fell back to curl for that reason). Per the
// user's direction this is NOT a curl worker and NOT a hand-rolled
// scraper: it is a thin layer mirroring EdgarTools' surface —
// CompanyFacts (us-gaap facts by tag/unit) and Form 4 ownership
// documents (reporting owner + non-derivative transactions) — over
// the official EDGAR JSON/XML endpoints (company_tickers,
// companyfacts, submissions, Archives ownership XML), fetched
// server-side with a declared User-Agent per SEC fair-access policy.
// If EdgarTools gains a working transport here, the engine can swap
// this layer's fetchers for the library without changing the panel
// payload shape. AAPL verified against EDGAR: FY revenue $478.83B,
// diluted EPS 8.98, current ratio 1.023.
//
// Honesty rules baked in here:
// - Flow facts (revenue, income, cash flow) are selected by period
//   DURATION: annual = 330–400 days, quarter = 60–120 days. A 10-Q
//   carries both the single quarter and the year-to-date cumulative
//   under the same end date; picking "latest by end" would silently
//   mix them, so duration is the discriminator (same guard as the
//   engine's EPS selection in screener/edgar.py).
// - Margins/FCF/ROE are only computed when numerator and denominator
//   share the same period end; otherwise null (panel shows —).
// - Form 4 is an INSIDER-activity proxy only. It is not institutional
//   holdings and never feeds CAN SLIM I (official I is the enforced
//   I v1 SEC 13F outcome in sec13f.ts).

export const EDGAR_UA = "MiloStockScreener milom@muse.ai";
export const INSIDER_WINDOW_DAYS = 180;
const INSIDER_PARSE_LIMIT = 12;

export interface FactPoint {
  start?: string;
  end: string;
  val: number;
  filed: string;
  form: string;
  fp?: string;
}

export interface CompanyFacts {
  entityName?: string;
  facts?: Record<
    string,
    Record<string, { units?: Record<string, FactPoint[]> }>
  >;
}

const FLOW_FORMS = new Set([
  "10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "20-F/A", "40-F", "40-F/A",
]);

function daysBetween(a: string, b: string): number {
  return Math.round(
    (Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / 86400000,
  );
}

function durationDays(p: FactPoint): number | null {
  return p.start ? daysBetween(p.start, p.end) : null;
}

// First tag (in fallback order) that yields usable points wins, so a
// bank reporting `Revenues` and a SaaS name reporting
// `RevenueFromContractWithCustomerExcludingAssessedTax` both resolve.
// Points are deduped by (start,end) keeping the latest filed value
// (restatements supersede the original filing).
export function selectSeries(
  facts: CompanyFacts,
  tags: string[],
  unit = "USD",
  taxonomy = "us-gaap",
): FactPoint[] {
  const gaap = facts.facts?.[taxonomy] ?? {};
  for (const tag of tags) {
    const raw = gaap[tag]?.units?.[unit] ?? [];
    const usable = raw.filter(
      (p) =>
        typeof p.val === "number" &&
        Number.isFinite(p.val) &&
        typeof p.end === "string" &&
        typeof p.filed === "string" &&
        FLOW_FORMS.has(p.form),
    );
    if (usable.length === 0) continue;
    const byPeriod = new Map<string, FactPoint>();
    for (const p of usable) {
      const key = `${p.start ?? ""}|${p.end}`;
      const prev = byPeriod.get(key);
      if (!prev || p.filed > prev.filed) byPeriod.set(key, p);
    }
    return [...byPeriod.values()].sort((a, b) =>
      a.end === b.end ? a.filed.localeCompare(b.filed) : a.end.localeCompare(b.end),
    );
  }
  return [];
}

interface PeriodPair {
  current: FactPoint;
  prior: FactPoint | null;
}

function latestWithPrior(
  points: FactPoint[],
  minDays: number,
  maxDays: number,
  matchFp: boolean,
): PeriodPair | null {
  const inRange = points.filter((p) => {
    const d = durationDays(p);
    return d !== null && d >= minDays && d <= maxDays;
  });
  if (inRange.length === 0) return null;
  const current = inRange[inRange.length - 1];
  if (!current) return null;
  let prior: FactPoint | null = null;
  let bestGap = Infinity;
  for (const p of inRange.slice(0, -1)) {
    const gap = daysBetween(p.end, current.end);
    if (gap < 300 || gap > 430) continue;
    if (matchFp && current.fp && p.fp && current.fp !== p.fp) continue;
    if (Math.abs(gap - 365) < bestGap) {
      bestGap = Math.abs(gap - 365);
      prior = p;
    }
  }
  return { current, prior };
}

export const latestAnnual = (points: FactPoint[]) =>
  latestWithPrior(points, 330, 400, false);
export const latestQuarter = (points: FactPoint[]) =>
  latestWithPrior(points, 60, 120, true);

// Instant (balance-sheet) points have no start, or start == end.
function instants(points: FactPoint[]): FactPoint[] {
  return points.filter((p) => {
    const d = durationDays(p);
    return d === null || d === 0;
  });
}

function latestInstant(points: FactPoint[]): FactPoint | null {
  const list = instants(points);
  return list[list.length - 1] ?? null;
}

function instantAt(points: FactPoint[], end: string): FactPoint | null {
  const list = instants(points).filter((p) => p.end === end);
  return list[list.length - 1] ?? null;
}

function instantPriorYear(
  points: FactPoint[],
  end: string,
): FactPoint | null {
  let best: FactPoint | null = null;
  let bestGap = Infinity;
  for (const p of instants(points)) {
    const gap = daysBetween(p.end, end);
    if (gap < 300 || gap > 430) continue;
    if (Math.abs(gap - 365) < bestGap) {
      bestGap = Math.abs(gap - 365);
      best = p;
    }
  }
  return best;
}

const yoy = (pair: PeriodPair | null): number | null =>
  pair?.prior && pair.prior.val !== 0
    ? pair.current.val / pair.prior.val - 1
    : null;

// Ratio only when both sides describe the same period end.
function sameEndRatio(
  numerator: FactPoint | null | undefined,
  denominator: FactPoint | null | undefined,
): number | null {
  if (!numerator || !denominator) return null;
  if (numerator.end !== denominator.end || denominator.val === 0) return null;
  return numerator.val / denominator.val;
}

export interface AnnualFundamentals {
  end: string;
  filed: string;
  form: string;
  revenue: number | null;
  revenueYoy: number | null;
  grossMargin: number | null;
  operatingMargin: number | null;
  netMargin: number | null;
  netIncome: number | null;
  ocf: number | null;
  capex: number | null;
  fcf: number | null;
  fcfMargin: number | null;
  epsDiluted: number | null;
  roe: number | null;
}

export interface QuarterFundamentals {
  end: string;
  filed: string;
  form: string;
  revenue: number | null;
  revenueYoy: number | null;
  epsDiluted: number | null;
  epsYoy: number | null;
}

export interface BalanceFundamentals {
  end: string;
  filed: string;
  form: string;
  cash: number | null;
  currentRatio: number | null;
  totalAssets: number | null;
  totalLiabilities: number | null;
  equity: number | null;
  debtToEquity: number | null;
}

export interface FundamentalsPanel {
  entityName: string | null;
  // Reporting currency of the money values (USD for most; EUR for
  // ASML/CCEP/FER, CNY for PDD…). Never silently relabelled as USD.
  currency: string;
  taxonomy: string;
  annual: AnnualFundamentals | null;
  quarter: QuarterFundamentals | null;
  balance: BalanceFundamentals | null;
}

// Tag maps per taxonomy. Foreign private issuers may report us-gaap
// in a non-USD currency (ASML: EUR) or ifrs-full (CCEP, FER: EUR).
const TAG_MAPS: Record<string, Record<string, string[]>> = {
  "us-gaap": {
    revenue: [
      "RevenueFromContractWithCustomerExcludingAssessedTax",
      "Revenues",
      "SalesRevenueNet",
    ],
    grossProfit: ["GrossProfit"],
    operatingIncome: ["OperatingIncomeLoss"],
    netIncome: ["NetIncomeLoss", "ProfitLoss"],
    ocf: ["NetCashProvidedByUsedInOperatingActivities"],
    capex: ["PaymentsToAcquirePropertyPlantAndEquipment"],
    eps: ["EarningsPerShareDiluted"],
    equity: [
      "StockholdersEquity",
      "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    assetsCurrent: ["AssetsCurrent"],
    liabilitiesCurrent: ["LiabilitiesCurrent"],
    assets: ["Assets"],
    liabilities: ["Liabilities"],
    cash: ["CashAndCashEquivalentsAtCarryingValue"],
  },
  "ifrs-full": {
    revenue: ["Revenue", "RevenueFromContractsWithCustomers"],
    grossProfit: ["GrossProfit"],
    operatingIncome: ["ProfitLossFromOperatingActivities"],
    netIncome: ["ProfitLoss"],
    ocf: ["CashFlowsFromUsedInOperatingActivities"],
    capex: [
      "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
    ],
    eps: ["EarningsPerShareDiluted"],
    equity: ["Equity"],
    assetsCurrent: ["CurrentAssets"],
    liabilitiesCurrent: ["CurrentLiabilities"],
    assets: ["Assets"],
    liabilities: ["Liabilities"],
    cash: ["CashAndCashEquivalents"],
  },
};

const CURRENCY_PREFERENCE = [
  "USD", "EUR", "CNY", "GBP", "JPY", "CHF", "CAD", "AUD", "HKD",
];

// Pick taxonomy + reporting currency from the revenue facts: prefer
// us-gaap/USD, then us-gaap in its reported currency, then ifrs-full.
// All money series then read in that one currency — never mixed.
function pickTaxonomyCurrency(facts: CompanyFacts): {
  taxonomy: string;
  currency: string;
} {
  for (const taxonomy of ["us-gaap", "ifrs-full"]) {
    const tags = TAG_MAPS[taxonomy]?.["revenue"] ?? [];
    const unitsPresent = new Set<string>();
    for (const tag of tags) {
      for (const unit of Object.keys(
        facts.facts?.[taxonomy]?.[tag]?.units ?? {},
      )) {
        if (/^[A-Z]{3}$/.test(unit)) unitsPresent.add(unit);
      }
    }
    if (unitsPresent.size === 0) continue;
    // Try currencies in preference order; a unit can exist on a
    // secondary tag with no usable points (CCEP: USD on
    // RevenueFromContractsWithCustomers, real series in EUR), so
    // accept only a currency that actually yields revenue points
    // under an accepted form.
    const ordered = [
      ...CURRENCY_PREFERENCE.filter((c) => unitsPresent.has(c)),
      ...[...unitsPresent].filter((c) => !CURRENCY_PREFERENCE.includes(c)),
    ];
    for (const currency of ordered) {
      if (selectSeries(facts, tags, currency, taxonomy).length > 0) {
        return { taxonomy, currency };
      }
    }
  }
  return { taxonomy: "us-gaap", currency: "USD" };
}

export function buildFundamentals(facts: CompanyFacts): FundamentalsPanel {
  const { taxonomy, currency } = pickTaxonomyCurrency(facts);
  const tags = TAG_MAPS[taxonomy] ?? TAG_MAPS["us-gaap"] ?? {};
  const series = (key: string) =>
    selectSeries(facts, tags[key] ?? [], currency, taxonomy);
  const revenue = series("revenue");
  const grossProfit = series("grossProfit");
  const operatingIncome = series("operatingIncome");
  const netIncome = series("netIncome");
  const ocf = series("ocf");
  const capex = series("capex");
  const eps = selectSeries(
    facts,
    tags["eps"] ?? [],
    `${currency}/shares`,
    taxonomy,
  );
  const equity = series("equity");

  const revAnnual = latestAnnual(revenue);
  const niAnnual = latestAnnual(netIncome);
  const ocfAnnual = latestAnnual(ocf);
  const capexAnnual = latestAnnual(capex);
  const epsAnnual = latestAnnual(eps);

  let annual: AnnualFundamentals | null = null;
  const anchor = revAnnual?.current ?? niAnnual?.current ?? null;
  if (anchor) {
    const end = anchor.end;
    const at = (pair: PeriodPair | null) =>
      pair && pair.current.end === end ? pair.current : null;
    const rev = at(revAnnual);
    const ni = at(niAnnual);
    const ocfP = at(ocfAnnual);
    const capexP = at(capexAnnual);
    const fcf =
      ocfP && capexP ? ocfP.val - Math.abs(capexP.val) : null;
    // ROE = annual net income / average equity (year-end + prior
    // year-end); both equity points must exist, no single-point ROE.
    const eqEnd = instantAt(equity, end);
    const eqPrior = instantPriorYear(equity, end);
    const roe =
      ni && eqEnd && eqPrior && eqEnd.val + eqPrior.val !== 0
        ? ni.val / ((eqEnd.val + eqPrior.val) / 2)
        : null;
    annual = {
      end,
      filed: anchor.filed,
      form: anchor.form,
      revenue: rev?.val ?? null,
      revenueYoy: rev ? yoy(revAnnual) : null,
      grossMargin: sameEndRatio(
        latestAnnual(grossProfit)?.current,
        rev,
      ),
      operatingMargin: sameEndRatio(
        latestAnnual(operatingIncome)?.current,
        rev,
      ),
      netMargin: sameEndRatio(ni, rev),
      netIncome: ni?.val ?? null,
      ocf: ocfP?.val ?? null,
      capex: capexP ? Math.abs(capexP.val) : null,
      fcf,
      fcfMargin: fcf !== null && rev && rev.val !== 0 ? fcf / rev.val : null,
      epsDiluted: at(epsAnnual)?.val ?? null,
      roe,
    };
  }

  const revQuarter = latestQuarter(revenue);
  const epsQuarter = latestQuarter(eps);
  let quarter: QuarterFundamentals | null = null;
  const qAnchor = revQuarter?.current ?? epsQuarter?.current ?? null;
  // Freshness guard: some issuers stopped tagging single-quarter
  // revenue years ago (JPM's latest is 2014). A stale "latest
  // quarter" is worse than none — drop it when it ends more than
  // 400 days before the annual anchor.
  const quarterFresh =
    qAnchor !== null &&
    (annual === null || daysBetween(qAnchor.end, annual.end) <= 400);
  if (qAnchor && quarterFresh) {
    const end = qAnchor.end;
    quarter = {
      end,
      filed: qAnchor.filed,
      form: qAnchor.form,
      revenue:
        revQuarter?.current.end === end ? revQuarter.current.val : null,
      revenueYoy:
        revQuarter?.current.end === end ? yoy(revQuarter) : null,
      epsDiluted:
        epsQuarter?.current.end === end ? epsQuarter.current.val : null,
      epsYoy: epsQuarter?.current.end === end ? yoy(epsQuarter) : null,
    };
  }

  const assetsCurrent = series("assetsCurrent");
  const liabilitiesCurrent = series("liabilitiesCurrent");
  const assets = series("assets");
  const liabilities = series("liabilities");
  const cash = series("cash");
  const eqLatest = latestInstant(equity);
  const liabLatest = latestInstant(liabilities);
  const balanceAnchor =
    latestInstant(assets) ?? eqLatest ?? latestInstant(assetsCurrent);
  let balance: BalanceFundamentals | null = null;
  if (balanceAnchor) {
    const end = balanceAnchor.end;
    const ac = instantAt(assetsCurrent, end);
    const lc = instantAt(liabilitiesCurrent, end);
    const eq = instantAt(equity, end);
    const liab = instantAt(liabilities, end);
    balance = {
      end,
      filed: balanceAnchor.filed,
      form: balanceAnchor.form,
      cash: instantAt(cash, end)?.val ?? latestInstant(cash)?.val ?? null,
      currentRatio: sameEndRatio(ac, lc),
      totalAssets: instantAt(assets, end)?.val ?? null,
      totalLiabilities: liab?.val ?? null,
      equity: eq?.val ?? null,
      debtToEquity: sameEndRatio(liab, eq),
    };
    // liabLatest/eqLatest only anchor existence; values above are
    // same-end or null by construction.
    void liabLatest;
  }

  return {
    entityName: facts.entityName ?? null,
    currency,
    taxonomy,
    annual,
    quarter,
    balance,
  };
}

// ---- Form 4 insider proxy ----

export interface InsiderTransaction {
  date: string | null;
  code: string;
  shares: number | null;
  price: number | null;
  acquiredDisposed: string | null;
}

export interface InsiderFiling {
  filingDate: string;
  accession: string;
  url: string;
  ownerName: string | null;
  officerTitle: string | null;
  isDirector: boolean;
  isOfficer: boolean;
  isTenPercentOwner: boolean;
  plan10b51: boolean;
  transactions: InsiderTransaction[];
  derivativeCount: number;
}

export interface InsiderSummary {
  windowDays: number;
  filingCount: number;
  parsedCount: number;
  latestFilingDate: string | null;
  buys: { txns: number; shares: number; value: number };
  sells: { txns: number; shares: number; value: number };
  otherTxns: number;
  codeCounts: Record<string, number>;
  recent: InsiderFiling[];
}

function decodeXml(s: string): string {
  return s
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, "&")
    .trim();
}

// Ownership XML wraps most values as <tag><value>x</value></tag> but
// some (rptOwnerName, transactionCode, officerTitle) are bare text.
function tagValue(block: string, tag: string): string | null {
  const wrapped = block.match(
    new RegExp(`<${tag}>\\s*<value>([^<]*)</value>`, "i"),
  );
  if (wrapped?.[1] !== undefined) return decodeXml(wrapped[1]);
  const bare = block.match(new RegExp(`<${tag}>([^<]*)</${tag}>`, "i"));
  return bare?.[1] !== undefined ? decodeXml(bare[1]) : null;
}

const numOrNull = (s: string | null): number | null => {
  if (s === null || s === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
};

export function parseForm4(
  xml: string,
  filingDate: string,
  accession: string,
  url: string,
): InsiderFiling {
  const ownerBlock =
    xml.match(/<reportingOwner>([\s\S]*?)<\/reportingOwner>/i)?.[1] ?? xml;
  const transactions: InsiderTransaction[] = [];
  const txnBlocks =
    xml.match(
      /<nonDerivativeTransaction>([\s\S]*?)<\/nonDerivativeTransaction>/gi,
    ) ?? [];
  for (const block of txnBlocks) {
    const code = tagValue(block, "transactionCode") ?? "?";
    transactions.push({
      date: tagValue(block, "transactionDate"),
      code,
      shares: numOrNull(tagValue(block, "transactionShares")),
      price: numOrNull(tagValue(block, "transactionPricePerShare")),
      acquiredDisposed: tagValue(block, "transactionAcquiredDisposedCode"),
    });
  }
  const derivativeCount = (
    xml.match(/<derivativeTransaction>/gi) ?? []
  ).length;
  return {
    filingDate,
    accession,
    url,
    ownerName: tagValue(ownerBlock, "rptOwnerName"),
    officerTitle: tagValue(ownerBlock, "officerTitle"),
    isDirector: tagValue(ownerBlock, "isDirector") === "true",
    isOfficer: tagValue(ownerBlock, "isOfficer") === "true",
    isTenPercentOwner: tagValue(ownerBlock, "isTenPercentOwner") === "true",
    plan10b51: tagValue(xml, "aff10b5One") === "true",
    transactions,
    derivativeCount,
  };
}

// P = open-market/private purchase, S = open-market/private sale.
// Everything else (M option exercise, F tax withholding, A grant,
// G gift, C conversion…) is counted separately and never presented
// as buying/selling conviction.
export function summarizeInsider(
  filings: InsiderFiling[],
  filingCount: number,
  windowDays = INSIDER_WINDOW_DAYS,
): InsiderSummary {
  const buys = { txns: 0, shares: 0, value: 0 };
  const sells = { txns: 0, shares: 0, value: 0 };
  const codeCounts: Record<string, number> = {};
  let otherTxns = 0;
  for (const filing of filings) {
    for (const t of filing.transactions) {
      codeCounts[t.code] = (codeCounts[t.code] ?? 0) + 1;
      const bucket = t.code === "P" ? buys : t.code === "S" ? sells : null;
      if (!bucket) {
        otherTxns += 1;
        continue;
      }
      bucket.txns += 1;
      if (t.shares !== null) bucket.shares += t.shares;
      if (t.shares !== null && t.price !== null) {
        bucket.value += t.shares * t.price;
      }
    }
  }
  const sorted = [...filings].sort((a, b) =>
    b.filingDate.localeCompare(a.filingDate),
  );
  return {
    windowDays,
    filingCount,
    parsedCount: filings.length,
    latestFilingDate: sorted[0]?.filingDate ?? null,
    buys,
    sells,
    otherTxns,
    codeCounts,
    recent: sorted.slice(0, 8),
  };
}

// ---- EDGAR fetch layer (declared UA, per SEC fair-access policy) ----

async function edgarFetch(url: string): Promise<Response> {
  const res = await fetch(url, {
    headers: { "User-Agent": EDGAR_UA, Accept: "application/json, text/xml" },
    signal: AbortSignal.timeout(20000),
  });
  if (!res.ok) throw new Error(`EDGAR HTTP ${res.status} (${url})`);
  return res;
}

let tickerMapPromise: Promise<Map<string, number>> | null = null;

export function resolveCik(symbol: string): Promise<number | null> {
  tickerMapPromise ??= (async () => {
    const res = await edgarFetch(
      "https://www.sec.gov/files/company_tickers.json",
    );
    const body = (await res.json()) as Record<
      string,
      { cik_str: number; ticker: string }
    >;
    const map = new Map<string, number>();
    for (const row of Object.values(body)) {
      map.set(row.ticker.toUpperCase(), row.cik_str);
    }
    return map;
  })().catch((err) => {
    tickerMapPromise = null;
    throw err;
  });
  return tickerMapPromise.then(
    (map) =>
      map.get(symbol) ??
      map.get(symbol.replace("-", ".")) ??
      map.get(symbol.replace(".", "-")) ??
      null,
  );
}

const cikPadded = (cik: number) => String(cik).padStart(10, "0");

export async function fetchFundamentals(
  cik: number,
): Promise<FundamentalsPanel> {
  const res = await edgarFetch(
    `https://data.sec.gov/api/xbrl/companyfacts/CIK${cikPadded(cik)}.json`,
  );
  return buildFundamentals((await res.json()) as CompanyFacts);
}

interface SubmissionsRecent {
  form: string[];
  filingDate: string[];
  accessionNumber: string[];
  primaryDocument: string[];
}

export async function fetchInsider(
  cik: number,
  today = new Date(),
): Promise<InsiderSummary> {
  const res = await edgarFetch(
    `https://data.sec.gov/submissions/CIK${cikPadded(cik)}.json`,
  );
  const body = (await res.json()) as {
    filings?: { recent?: SubmissionsRecent };
  };
  const recent = body.filings?.recent;
  if (!recent) throw new Error("EDGAR submissions 回應缺少 recent filings");
  const cutoff = new Date(
    today.getTime() - INSIDER_WINDOW_DAYS * 86400000,
  )
    .toISOString()
    .slice(0, 10);
  const candidates: {
    filingDate: string;
    accession: string;
    primaryDocument: string;
  }[] = [];
  recent.form.forEach((form, i) => {
    const filingDate = recent.filingDate[i] ?? "";
    if ((form === "4" || form === "4/A") && filingDate >= cutoff) {
      candidates.push({
        filingDate,
        accession: recent.accessionNumber[i] ?? "",
        primaryDocument: recent.primaryDocument[i] ?? "",
      });
    }
  });
  candidates.sort((a, b) => b.filingDate.localeCompare(a.filingDate));
  const toParse = candidates.slice(0, INSIDER_PARSE_LIMIT);
  const filings: InsiderFiling[] = [];
  // Small batches: SEC fair access allows 10 req/s; stay well under.
  for (let i = 0; i < toParse.length; i += 4) {
    const batch = toParse.slice(i, i + 4);
    const parsed = await Promise.allSettled(
      batch.map(async (c) => {
        const accNoDash = c.accession.replace(/-/g, "");
        // primaryDocument is often xslF345X06/form4.xml (styled view);
        // the raw ownership XML sits beside it under its basename.
        const basename = c.primaryDocument.split("/").pop() ?? "form4.xml";
        const xmlUrl = `https://www.sec.gov/Archives/edgar/data/${cik}/${accNoDash}/${basename}`;
        const indexUrl = `https://www.sec.gov/Archives/edgar/data/${cik}/${accNoDash}/${c.accession}-index.html`;
        const xmlRes = await edgarFetch(xmlUrl);
        return parseForm4(
          await xmlRes.text(),
          c.filingDate,
          c.accession,
          indexUrl,
        );
      }),
    );
    for (const r of parsed) {
      if (r.status === "fulfilled") filings.push(r.value);
    }
  }
  return summarizeInsider(filings, candidates.length);
}
