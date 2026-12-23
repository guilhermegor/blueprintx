#!/usr/bin/env bash
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

fresh_tree() {
	local str_tier
	rm -rf "$WORK_DIR/repo"
	mkdir -p "$WORK_DIR/repo/bin/ci" "$WORK_DIR/repo/templates"/{common,python-common,ts-common}/bin
	cp "$REPO_ROOT/bin/ci/check_shell.sh" "$WORK_DIR/repo/bin/ci/"
	cp "$REPO_ROOT/templates/common/.editorconfig" "$WORK_DIR/repo/templates/common/"
	for str_tier in common python-common ts-common; do
		printf '#!/usr/bin/env bash\n\nif true; then\n\techo ok\nfi\n' >"$WORK_DIR/repo/templates/$str_tier/bin/ok.sh"
	done
}

expect() {
	local str_label="$1" int_want="$2" str_text="$3" str_out int_rc=0
	str_out="$(LINT_SHELL_REQUIRED=1 bash "$WORK_DIR/repo/bin/ci/check_shell.sh" 2>&1)" || int_rc=1
	if [ "$int_rc" = "$int_want" ] && grep -qF -- "$str_text" <<<"$str_out"; then
		echo "ok: $str_label"
		return
	fi
	echo "FAIL: $str_label (rc=$int_rc, wanted $int_want with '$str_text')"
	echo "$str_out"
	int_failures=$((int_failures + 1))
}

fresh_tree
expect "clean template scripts pass" 0 ""

for str_name in common python-common ts-common; do
	str_bin="$WORK_DIR/repo/templates/$str_name/bin"

	fresh_tree
	# shellcheck disable=SC2016
	printf '#!/usr/bin/env bash\n\n[[ "$1" == $2 ]]\n' >"$str_bin/bad.sh"
	expect "an unquoted glob match in $str_name fails" 1 SC2053

	fresh_tree
	printf '#!/usr/bin/env bash\n\nif true; then { echo a; exit; }; fi\n' >"$str_bin/bad.sh"
	expect "a badly formatted block in $str_name fails" 1 "templates/$str_name/bin/bad.sh"

	fresh_tree
	rm "$str_bin/ok.sh"
	expect "no script in $str_name fails" 1 "no shell script found under templates/$str_name/bin"
done

((int_failures == 0)) || { echo "$int_failures failure(s)"; exit 1; }
