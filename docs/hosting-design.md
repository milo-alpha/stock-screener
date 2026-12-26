# Hosting design (R6, 2026-12-23) — design only, no deploy

Status: **no paid deploy, no account creation, no schedule** without
Karlos's explicit word. This document records the decision space so
the choice, when made, is informed. The panel Space currently embeds
engine releases (ownership JSON trimmed into the server bundle); the
Python engine and its ~5 GB `data/` tree live only in this workspace,
so the panel cannot reach the live engine API.

## What hosting would buy

1. Panel reads live pinned releases/ownership runs via API v1
   (`SCREENER_API_V1=on`) instead of embedded snapshots — refresh
   becomes "publish release", not "rebuild Space".
2. Scheduled workers (CNN F&G poll, 13F quarterly ingest, ownership
   materialize) could run unattended. Note: Karlos has explicitly
   said no daily auto-refresh for the screener; hosting does not
   change that ruling — any cron still needs its own approval.
3. Point-in-time replay / API consumers outside the Space.

## Constraints

- Data gravity: `data/` ≈ 5.3 GB (DB ~3.5 GB, archived ZIPs,
  downloads). Any host needs ≥10 GB disk headroom for ingest scratch
  + one recovery copy; retention policy keeps 8 quarters
  source-recoverable.
- Single-writer SQLite (WAL) is the store. Hosting = one small VM /
  container with a persistent volume; horizontal scaling is neither
  needed nor compatible without a store migration.
- API v1 is read-only by design (no mutating route, no auth story).
  Public exposure therefore still needs a decision: private network
  only, token-gated reads, or keep embedded-snapshot publishing.
  CORS-before-auth remains rejected (peer-review consensus).
- SEC/Yahoo egress: provider gates, contact UA and rate policies are
  already in-engine; a host IP change resets Yahoo reputation —
  re-verify bars/holders transport after any move.
- Secrets: API keys from `.env` at runtime only; nothing in git.

## Options (no prices asserted — verify at decision time)

| Option | Shape | Trade-off |
|---|---|---|
| A. Stay embedded (status quo) | Panel embeds releases; engine local | Zero cost/risk; refresh = rebuild; no live API |
| B. Single small VM + volume | Engine + API v1 behind token; panel fetches | Simplest live path; one box to patch/backup; paid |
| C. Oracle free Ampere (separate lane) | Same as B on free tier | No account yet; card/identity decision is Karlos's, not pushed; capacity grab uncertain |
| D. Object-storage snapshots | Publish release/ownership JSON to bucket; panel fetches static | No server to run; still snapshot semantics, no workers |

## Recommendation

A until a concrete need (live refresh cadence Karlos actually wants,
or external API consumer) exists; then D as the cheapest step that
removes Space rebuilds, B/C only if scheduled workers are approved.
Whichever is chosen: publish = atomic release pointer swap (already
implemented), rollback = previous pointer, and the embedded snapshot
remains the fallback so a host outage never blanks the panel.

## Decision needed from Karlos (not taken here)

Hosting yes/no, provider, public-vs-token API exposure, and whether
any scheduled worker is authorised. Silence = stay on A.

## Status update (2026-12-26)

Reviewed under the ownership next-steps go-ahead; decision
unchanged: design only. No paid deploy, no account creation,
no schedule was created. Recommendation remains A (stay
embedded) until Karlos picks otherwise.
