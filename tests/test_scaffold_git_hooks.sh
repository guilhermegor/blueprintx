#!/usr/bin/env bash

set -uo pipefail
while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')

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

hooks_path() {
	git config core.hooksPath || echo unset
}

command -v node >/dev/null || { echo "FAIL node is required: the prepare script runs under it" >&2; exit 1; }
str_prepare="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["scripts"]["prepare"])' "$REPO_ROOT/templates/ts-lib/package.json")"
str_proj="$(mktemp -d)"
trap 'rm -rf "$str_proj"' EXIT
cp -R "$REPO_ROOT/templates/ts-common/.husky" "$str_proj/.husky"
if ! (
	export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
	unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
	export GIT_CEILING_DIRECTORIES="${str_proj%/*}"
	cd "$str_proj" || exit 1
	sh -c "$str_prepare"
	expect "prepare outside a git checkout writes nothing" unset "$(hooks_path)"
	git init -q .
	sh -c "$str_prepare"
	expect "prepare in a checkout points hooksPath at .husky" .husky "$(git config core.hooksPath)"
	expect "husky pre-commit is executable" yes "$([ -x .husky/pre-commit ] && echo yes || echo no)"
	rm -rf .git && git init -q .
	mkdir nested && cp -R .husky nested/.husky
	sh -c "cd nested && $str_prepare"
	expect "prepare in a subfolder leaves the enclosing repo alone" unset "$(hooks_path)"
	rm -rf .git .husky && git init -q .
	sh -c "$str_prepare"
	expect "prepare without a .husky directory writes nothing" unset "$(hooks_path)"
	arr_hooks=("$REPO_ROOT"/templates/ts-common/.husky/*)
	expect "husky hooks start with a shebang" "${#arr_hooks[@]}" "$(head -qn1 "${arr_hooks[@]}" | grep -c "usr/bin/env sh$")"
	[ "$int_failures" -eq 0 ]
); then
	int_failures=$((int_failures + 1))
fi

str_common_prepare="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["scripts"]["prepare"])' "$REPO_ROOT/templates/ts-common/package.json")"
expect "ts-common and ts-lib prepare scripts are identical" "$str_prepare" "$str_common_prepare"

for str_pkg in ts-common ts-lib; do
	expect "$str_pkg wires prepare" yes "$(grep -q '"prepare": ".*core.hooksPath .husky' "$REPO_ROOT/templates/$str_pkg/package.json" && echo yes || echo no)"
done

[ "$int_failures" -eq 0 ]
