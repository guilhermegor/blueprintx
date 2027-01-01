#!/usr/bin/env bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

honours_lock() {
	awk '
		function flush() { if (installs && !off) bad = 1; installs = 0; off = 0 }
		/^[[:space:]]*#/ { next }
		/^[[:space:]]*- [a-z-]+:([[:space:]]|$)/ { flush() }
		/poetry install/ && !/echo / { installs = 1 }
		/POETRY_INSTALLER_RE_RESOLVE: "false"/ { off = 1 }
		/poetry lock([[:space:];&|)]|$)/ { bad = 1 }
		/(>[[:space:]]*|sed -i.*|tee .*)pyproject\.toml/ { bad = 1 }
		/^[[:space:]]*(path: )?poetry\.lock[[:space:]]*$/ { bad = 1 }
		END { flush(); exit bad }
	' "$1"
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

while IFS= read -r str_wf; do
	int_checked=$((int_checked + 1))
	honours_lock "$str_wf" || {
		echo "FAIL: ${str_wf#"$REPO_ROOT"/} can install versions poetry.lock does not give, or edits pyproject.toml" >&2
		int_failures=$((int_failures + 1))
	}
done < <(grep -rl 'poetry install' --include='*.yml' --include='*.yaml' "$REPO_ROOT"/templates)

if [ "$int_checked" -eq 0 ]; then
	echo "FAIL: no workflow with 'poetry install' found to check" >&2
	exit 1
fi

str_off='        env:
          POETRY_INSTALLER_RE_RESOLVE: "false"'
expect_witness "re-resolve off" "      - name: a
$str_off
        run: poetry install" accept
expect_witness "default install" "      - name: a
        run: poetry install" reject
expect_witness "env on another step" "      - name: a
$str_off
        run: true
      - name: b
        run: poetry install" reject
expect_witness "lock regenerated" "            poetry lock --no-cache" reject
for str_key in shell with working-directory continue-on-error timeout-minutes; do
	expect_witness "step starting with $str_key" "      - name: a
$str_off
        run: true
      - $str_key: x
        run: poetry install" reject
done
expect_witness "lock on a list item" "      - run: poetry lock" reject
expect_witness "lock after &&" "          true && poetry lock" reject
expect_witness "lock in a condition" "          if ! poetry lock; then" reject
expect_witness "lock check only" "          if ! poetry check --lock; then" accept
expect_witness "lock named in a message" "          echo \"run 'poetry lock' locally\"" accept
expect_witness "manifest redirected" "          print(content)
          ' > pyproject.toml" reject
expect_witness "manifest edited in place" "          sed -i '/pywin32/d' pyproject.toml" reject
expect_witness "lock file cached" "          path: |
            .venv
            poetry.lock" reject

echo "checked $int_checked workflow(s), $int_failures failure(s)"
exit $((int_failures > 0))
