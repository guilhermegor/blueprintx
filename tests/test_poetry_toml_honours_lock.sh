#!/usr/bin/env bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3 - "$REPO_ROOT/templates/python-common/poetry.toml" <<'PY'
import sys
import tomllib

with open(sys.argv[1], "rb") as cls_file:
    dict_config = tomllib.load(cls_file)

if dict_config.get("installer", {}).get("re-resolve") is not False:
    sys.exit("FAIL: poetry.toml must set [installer] re-resolve = false (blueprintx#1486)")
print("ok: local installs take the versions poetry.lock gives")
PY
