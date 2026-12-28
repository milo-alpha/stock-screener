#!/usr/bin/env bash
# Monorepo panel sync. panel/ in this repo is source of truth in git;
# ~/workspace/ts-spaces/stock-screener is the Space deployment target
# (builder-owned). No symlinks either direction.
#   panel-sync.sh check      drift report, exit 1 if drift (default)
#   panel-sync.sh deploy     panel/ -> ts-spaces (source files only)
#   panel-sync.sh sync-back  ts-spaces -> panel/ (after builder edits)
# Never touches app.db, node_modules, audits/, .harness/, .space-build*/
# in the deployment target. Embedded *-data.json snapshots sync locally
# but are gitignored (generated market-data releases, not source).
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PANEL="$ROOT/panel"
TARGET="${PANEL_TARGET:-$HOME/workspace/ts-spaces/stock-screener}"
MODE="${1:-check}"
ROOT_FILES="package.json bun.lock bunfig.toml tsconfig.base.json space.json AGENTS.md DATA-PLAN.md icon.webp"
EXCLUDES=(--exclude node_modules --exclude dist --exclude dist-cvm
  --exclude '.tsbuildinfo*' --exclude app.db --exclude '.env*')
[ -d "$TARGET/client" ] || { echo "target $TARGET missing client/ — refusing" >&2; exit 2; }
sync_dir() { # src dst extra...
  local src="$1" dst="$2"; shift 2
  if [ "$MODE" = check ]; then
    rsync -rcn --delete --itemize-changes "${EXCLUDES[@]}" "$@" "$src/" "$dst/"
  else
    rsync -rc --delete "${EXCLUDES[@]}" "$@" "$src/" "$dst/"
  fi
}
drift=0
run() { # panel_dir target_dir
  local p="$1" t="$2" out
  for d in client server drizzle; do
    if [ "$MODE" = deploy ]; then out="$(sync_dir "$p/$d" "$t/$d")"
    elif [ "$MODE" = sync-back ]; then out="$(sync_dir "$t/$d" "$p/$d")"
    else out="$(sync_dir "$p/$d" "$t/$d")"; fi
    [ -n "$out" ] && { echo "$out"; drift=1; }
  done
  for f in $ROOT_FILES; do
    if [ "$MODE" = deploy ]; then src="$p/$f"; dst="$t/$f"
    elif [ "$MODE" = sync-back ]; then src="$t/$f"; dst="$p/$f"
    else src="$p/$f"; dst="$t/$f"; fi
    if [ "$MODE" = check ]; then
      cmp -s "$src" "$dst" || { echo "differs: $f"; drift=1; }
    else cp "$src" "$dst"; fi
  done
}
case "$MODE" in check|deploy|sync-back) run "$PANEL" "$TARGET" ;;
  *) echo "usage: $0 [check|deploy|sync-back]" >&2; exit 2;; esac
if [ "$MODE" = check ]; then
  [ "$drift" = 0 ] && echo "panel in sync with $TARGET" || { echo "DRIFT: run sync-back (builder edited) or deploy (repo edited)" >&2; exit 1; }
else echo "$MODE done: panel <-> $TARGET"; fi
