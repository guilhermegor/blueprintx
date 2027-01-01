#!/usr/bin/env bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

honours_lock() {
	awk '
		function flush() { if (installs && !off) bad = 1; installs = 0; off = 0 }
		/^[[:space:]]*#/ { next }
		/^  [A-Za-z0-9_-]+:[[:space:]]*(#.*)?$/ { flush(); checked = 0 }
		/^[[:space:]]*- [a-z-]+:([[:space:]]|$)/ { flush() }
		/^[[:space:]]*(- )?name:/ { next }
		/POETRY_INSTALLER_RE_RESOLVE: "false"/ { off = 1 }
		{
			gsub(/echo "[^"]*"/, "")
			gsub(/echo \047[^\047]*\047/, "")
			gsub(/hashFiles\([^)]*\)/, "")
			gsub(/grep -q \047[^\047]*\047 pyproject\.toml/, "")
			if ($0 ~ /pyproject\.toml|poetry\.lock/) bad = 1
			rest = $0
			while (match(rest, /(^|[^A-Za-z0-9_.\/-])poetry[[:space:]]+/)) {
				rest = substr(rest, RSTART + RLENGTH)
				if (rest ~ /^check --lock([[:space:];]|$)/) checked = 1
				else if (rest ~ /^install([[:space:];&|)]|$)/) { installs = 1; if (!checked) bad = 1 }
				else if (rest !~ /^(run|env)[[:space:]]/) bad = 1
			}
		}
		END { flush(); exit bad }
	' "$1"
}

workflows_using_poetry() {
	grep -rl 'poetry' --include='*.yml' --include='*.yaml' "$1"
}

expect_witness() {
	local str_name="$1" str_body="$2" str_want="$3" str_got="accept"
	honours_lock <(printf '%s\n' "$str_body") || str_got="reject"
	[ "$str_got" = "$str_want" ] || {
		echo "FAIL: witness '$str_name' got $str_got, want $str_want" >&2
		int_failures=$((int_failures + 1))
	}
}

int_failures=0
int_checked=0
int_installing=0

while IFS= read -r str_wf; do
	int_checked=$((int_checked + 1))
	if grep -q 'poetry install' "$str_wf"; then
		int_installing=$((int_installing + 1))
	fi
	honours_lock "$str_wf" || {
		echo "FAIL: ${str_wf#"$REPO_ROOT"/} installs without 'poetry check --lock' in the job or without re-resolve off in the step env, runs a poetry command outside check/install/run/env, or touches pyproject.toml or poetry.lock" >&2
		int_failures=$((int_failures + 1))
	}
done < <(workflows_using_poetry "$REPO_ROOT"/templates)

if [ "$int_installing" -eq 0 ]; then
	echo "FAIL: no workflow with 'poetry install' found to check" >&2
	exit 1
fi

str_checked="      - name: check
        run: poetry check --lock"
str_off='        env:
          POETRY_INSTALLER_RE_RESOLVE: "false"'
str_ok="$str_checked
      - name: a
$str_off
        run: poetry install"

expect_witness "checked install, re-resolve off" "$str_ok" accept
expect_witness "default install" "$str_checked
      - run: poetry install" reject
expect_witness "env on another step" "$str_checked
      - name: a
$str_off
        run: true
      - name: b
        run: poetry install" reject
for str_key in shell with working-directory continue-on-error timeout-minutes; do
	expect_witness "step starting with $str_key" "$str_checked
      - name: a
$str_off
        run: true
      - $str_key: x
        run: poetry install" reject
done
expect_witness "install with no lock check" "      - name: a
$str_off
        run: poetry install" reject
expect_witness "lock check in another job" "  first:
$str_checked
  second:
    steps:
      - name: a
$str_off
        run: poetry install" reject
expect_witness "echo chained to an install" "$str_checked
      - run: echo \"installing\" && poetry install" reject
for str_command in "lock --no-cache" "sync" "update" "add requests" \
	"--no-interaction install" "check"; do
	expect_witness "poetry $str_command" "          poetry $str_command" reject
done
expect_witness "lock on a list item" "      - run: poetry lock" reject
expect_witness "lock after &&" "          true && poetry lock" reject
expect_witness "lock in a condition" "          if ! poetry lock; then" reject
expect_witness "lock named in a message" "          echo \"run 'poetry lock' locally\"" accept
for str_line in \
	"' > pyproject.toml" \
	"' > ./pyproject.toml" \
	"' > \"pyproject.toml\"" \
	"sed -i '/pywin32/d' pyproject.toml" \
	"mv tmp pyproject.toml" \
	"cp tmp pyproject.toml" \
	"rm -f poetry.lock" \
	"poetry.lock"; do
	expect_witness "touches $str_line" "          $str_line" reject
done
expect_witness "lock hashed for a cache key" \
	"          key: v-\${{ hashFiles('poetry.lock', 'pyproject.toml') }}" accept

path_probe="$(mktemp -d)"
trap 'rm -rf "$path_probe"' EXIT
echo "      - run: poetry sync" >"$path_probe/sync.yml"
if [ -z "$(workflows_using_poetry "$path_probe")" ]; then
	echo "FAIL: a workflow with only 'poetry sync' is not discovered" >&2
	int_failures=$((int_failures + 1))
fi

echo "checked $int_checked file(s), $int_installing installing, $int_failures failure(s)"
exit $((int_failures > 0))
