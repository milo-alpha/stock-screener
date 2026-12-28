#!/usr/bin/env bash
# Monorepo panel sync. panel/ in this repo is source of truth in git;
# ~/workspace/ts-spaces/stock-screener is the Space deployment target
# (builder-owned). No symlinks either direction.
#   panel-sync.sh check      drift report, exit 1 if drift (default)
#   panel-sync.sh deploy     panel/ -> ts-spaces (source files only)
#   panel-sync.sh sync-back  ts-spaces -> panel/ (after builder edits)
#   panel-sync.sh deploy --force-data
#                            also overwrite embedded data (see below)
# Never touches app.db, node_modules, audits/, .harness/, .space-build*/,
# .bun-cache/ or server/.generated/ (builder-generated privileged contract,
# see panel/{client,server}/tsconfig.json @space/privileged paths) in the
# deployment target: those live at the target root (not synced) or inside
# synced dirs (.generated), where --delete would otherwise destroy them on
# deploy and sync-back would copy them into git.
#
# Embedded data protection: server/src/*-data.json + charts.json +
# weekly-charts.json are generated market-data releases (gitignored,
# reseeded by scripts/panel-reseed.py), NOT source. They are excluded
# from the rsync --delete source sync in both directions, so a deploy
# from a fresh/stale clone can never delete or silently overwrite the
# target's embedded data, and sync-back can never overwrite the repo's
# newer reseed with the target's older copy. Instead each embedded
# file is handled explicitly:
#   check:     differing embedded files are reported as DATA-DRIFT
#              (counts as drift, exit 1, labelled separately).
#   deploy:    copied only when missing in the target or the repo
#              copy is newer; a newer target copy is kept and
#              reported. --force-data overwrites regardless of mtime.
#   sync-back: symmetric (target -> panel, newer wins).
#   A stub embedded file (panel-reseed.py --stub, CI only) NEVER
#   overwrites a real one, even with --force-data: the whole run
#   refuses before syncing anything. Delete the stub manually if
#   that is really intended.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PANEL="$ROOT/panel"
TARGET="${PANEL_TARGET:-$HOME/workspace/ts-spaces/stock-screener}"
MODE="${1:-check}"
FORCE_DATA=0
[ "${2:-}" = "--force-data" ] && FORCE_DATA=1
ROOT_FILES="package.json bun.lock bunfig.toml tsconfig.base.json space.json AGENTS.md DATA-PLAN.md icon.webp"
EXCLUDES=(--exclude node_modules --exclude dist --exclude dist-cvm
  --exclude '.tsbuildinfo*' --exclude app.db --exclude '.env*'
  --exclude .generated --exclude audits --exclude .harness
  --exclude '.space-build*' --exclude .bun-cache
  --exclude '*-data.json' --exclude charts.json
  --exclude weekly-charts.json)
[ -d "$TARGET/client" ] || { echo "target $TARGET missing client/ — refusing" >&2; exit 2; }

is_stub() { # file -> 0 if labelled stub / empty object
  [ -f "$1" ] || return 1
  head -c 2000 "$1" | grep -q STUB && return 0
  [ "$(tr -d ' \n' < "$1")" = "{}" ]
}
embedded_files() { # dir -> basenames of embedded data present
  local d="$1" f
  for f in "$d"/*-data.json "$d"/charts.json "$d"/weekly-charts.json; do
    [ -f "$f" ] && basename "$f"
  done
}

# Preflight: stub-over-real refusal, before any file moves.
if [ "$MODE" = deploy ] || [ "$MODE" = sync-back ]; then
  if [ "$MODE" = deploy ]; then SRC_DIR="$PANEL/server/src"; DST_DIR="$TARGET/server/src"
  else SRC_DIR="$TARGET/server/src"; DST_DIR="$PANEL/server/src"; fi
  for f in $(embedded_files "$SRC_DIR"); do
    if is_stub "$SRC_DIR/$f" && [ -f "$DST_DIR/$f" ] && ! is_stub "$DST_DIR/$f"; then
      echo "refusing: $SRC_DIR/$f is a STUB and would overwrite real embedded data at $DST_DIR/$f (nothing synced)" >&2
      exit 2
    fi
  done
fi

sync_dir() { # src dst extra...
  local src="$1" dst="$2"; shift 2
  if [ "$MODE" = check ]; then
    rsync -rcn --delete --itemize-changes "${EXCLUDES[@]}" "$@" "$src/" "$dst/"
  else
    rsync -rc --delete "${EXCLUDES[@]}" "$@" "$src/" "$dst/"
  fi
}
drift=0
data_drift=0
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
  # Embedded data: explicit, newer-wins, never deleted.
  local ps="$p/server/src" ts="$t/server/src" f
  local all
  all="$( { embedded_files "$ps"; embedded_files "$ts"; } | sort -u )"
  for f in $all; do
    if [ "$MODE" = check ]; then
      if [ ! -f "$ps/$f" ]; then
        echo "DATA-DRIFT: server/src/$f only in target (embedded data, not source)"
        data_drift=1
      elif [ ! -f "$ts/$f" ]; then
        echo "DATA-DRIFT: server/src/$f only in panel (embedded data, not source)"
        data_drift=1
      elif ! cmp -s "$ps/$f" "$ts/$f"; then
        echo "DATA-DRIFT: server/src/$f differs (embedded data, not source)"
        data_drift=1
      fi
    else
      if [ "$MODE" = deploy ]; then src="$ps/$f"; dst="$ts/$f"
      else src="$ts/$f"; dst="$ps/$f"; fi
      if [ ! -f "$src" ]; then
        echo "embedded: $f missing in source, keeping destination copy"
      elif [ ! -f "$dst" ]; then
        cp -p "$src" "$dst"; echo "embedded: copied $f (was missing)"
      elif cmp -s "$src" "$dst"; then
        : # identical
      elif [ "$FORCE_DATA" = 1 ] || [ "$src" -nt "$dst" ]; then
        cp -p "$src" "$dst"; echo "embedded: copied $f (source newer or --force-data)"
      else
        echo "embedded: kept newer destination $f (source copy is older; use --force-data to overwrite)"
      fi
    fi
  done
}
case "$MODE" in check|deploy|sync-back) run "$PANEL" "$TARGET" ;;
  *) echo "usage: $0 [check|deploy|sync-back] [--force-data]" >&2; exit 2;; esac
if [ "$MODE" = check ]; then
  if [ "$drift" = 0 ] && [ "$data_drift" = 0 ]; then
    echo "panel in sync with $TARGET"
  else
    [ "$drift" = 1 ] && echo "DRIFT: run sync-back (builder edited) or deploy (repo edited)" >&2
    [ "$data_drift" = 1 ] && echo "DATA-DRIFT: embedded data differs (reseed via scripts/panel-reseed.py, then deploy; deploy/sync-back copy embedded data newer-wins only)" >&2
    exit 1
  fi
else echo "$MODE done: panel <-> $TARGET"; fi
