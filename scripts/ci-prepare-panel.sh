#!/usr/bin/env bash
# CI-only panel preparation (also usable to simulate CI locally in a
# throwaway checkout): point @hatch/space-sdk at the committed CI stub
# (real dep is file:/opt/hatch/... and does not exist on GitHub runners)
# and write labelled stub embedded-data JSONs (no market data in git).
# Mutates panel/package.json and panel/server/src/*.json - NEVER run
# this in a checkout whose panel state you intend to deploy.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python3 - <<'PY'
import json, pathlib
p = pathlib.Path("panel/package.json")
d = json.loads(p.read_text())
d["dependencies"]["@hatch/space-sdk"] = "file:../scripts/ci/space-sdk-stub"
p.write_text(json.dumps(d, indent=2) + "\n")
print("panel/package.json: @hatch/space-sdk -> CI stub")
PY
python3 scripts/panel-reseed.py --stub
