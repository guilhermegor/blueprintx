#!/usr/bin/env bash

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
int_failures=0

expect() {
	if [ "$3" = "$2" ]; then
		printf 'ok   %s\n' "$1"
	else
		printf 'FAIL %s (got %s, want %s)\n' "$1" "$3" "$2"
		int_failures=$((int_failures + 1))
	fi
}

str_prepare="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["scripts"]["prepare"])' "$REPO_ROOT/templates/ts-lib/package.json")"
str_proj="$(mktemp -d)"
trap 'rm -rf "$str_proj"' EXIT
cp -r "$REPO_ROOT/templates/ts-common/.husky" "$str_proj/.husky"
(
	export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
	unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
	cd "$str_proj" || exit 1
	sh -c "$str_prepare"
	expect "prepare outside a git checkout exits 0" 0 "$?"
	git init -q .
	sh -c "$str_prepare"
	expect "prepare in a checkout points hooksPath at .husky" .husky "$(git config core.hooksPath)"
	expect "husky pre-commit is executable" yes "$([ -x .husky/pre-commit ] && echo yes || echo no)"
) || int_failures=$((int_failures + 1))

for str_pkg in ts-common ts-lib; do
	expect "$str_pkg wires prepare" yes "$(grep -q '"prepare": ".*core.hooksPath .husky' "$REPO_ROOT/templates/$str_pkg/package.json" && echo yes || echo no)"
done

[ "$int_failures" -eq 0 ]
