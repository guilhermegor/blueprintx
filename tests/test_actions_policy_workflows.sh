#!/bin/bash

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/templates/python-common/bin/enable_repo_rules.sh"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e GIT_)
int_failures=0

str_names="$(sed -n '/^POLICY_WORKFLOWS=(/,/)/p' "$SCRIPT" | sed 's/.*=(//; s/)//' | tr -s ' \t' '\n' | grep .)"
str_allowed="$(sed -n 's/^POLICY_EVENTS=(\(.*\))$/\1/p' "$SCRIPT" | tr ' ' '\n')"
source <(sed -n '/^workflow_events() {$/,/^}$/p' "$SCRIPT")

expect() {
	local str_label="$1" int_want="$2" int_got=0
	shift 2
	"$@" >"$WORK_DIR/out" 2>&1 || int_got=1
	if [ "$int_got" = "$int_want" ]; then
		echo "ok: $str_label"
	else
		echo "FAIL ($str_label): $(tr '\n' '|' <"$WORK_DIR/out")"
		int_failures=$((int_failures + 1))
	fi
}

check_events() {
	local str_events
	str_events="$(workflow_events "$1")"
	[ -n "$str_events" ] || { echo "no events read from $1"; return 1; }
	! grep -vxF -e "$str_allowed" <<<"$str_events"
}

check_checkout_refs() {
	awk '
		function close_step() { if (open && !safe) { print "checkout without a safe ref"; bad = 1 } open = 0 }
		substr($1, 1, 1) == "\043" || NF == 0 { next }
		{ match($0, /^[ -]*/); col = RLENGTH; match($0, /^ */) }
		open && RLENGTH < key { close_step() }
		/uses:[[:space:]]*actions\/checkout@/ { close_step(); open = 1; safe = 0; key = col; next }
		open && /^ *repository:/ { print "checkout of another repository"; bad = 1 }
		open && /^ *ref:/ { safe = /^ *ref: \$\{\{ github\.event\.(pull_request\.base\.sha|repository\.default_branch) \}\} *$/ }
		END { close_step(); exit bad }' "$1"
}

check_no_head_checkout() {
	check_checkout_refs "$1" || return 1
	! grep -E '^[^#]*uses:' "$1" |
		grep -vE 'uses:[[:space:]]*(actions/checkout|actions/setup-python|actions/create-github-app-token|dependabot/fetch-metadata)@' || return 1
	! grep -vE '^[[:space:]]*#' "$1" |
		grep -E '\bgit( +-[^ ]+( +[^- ][^ ]*)?)* +(fetch|checkout|switch|pull|merge|reset|worktree|clone)\b|gh (pr checkout|repo clone)|refs/pull'
}

check_script_shipped() {
	local str_name
	for str_name in $str_names; do
		grep -qx ".github/workflows/$str_name.yml" <<<"$1" || continue
		grep -qx 'bin/enable_repo_rules.sh' <<<"$1" || { echo "ships $str_name without the script"; return 1; }
	done
}

delivered_files() {
	local str_kind str_src str_dest
	grep -oE '\.github/workflows/[a-z-]+\.yml"' "$REPO_ROOT/$1" | tr -d '"'
	bash "$REPO_ROOT/$1" --list-copies </dev/null | while IFS=$'\t' read -r _ str_kind str_src str_dest; do
		case "$str_kind" in
		file) echo "$str_dest" ;;
		dir) (cd "$REPO_ROOT/$str_src" && find . -type f) | sed "s#^\./#${str_dest:+${str_dest%/}/}#" ;;
		esac
	done
}

check_late_assets_call() {
	! grep -q '^finalize_github_or_offline()' "$1" ||
		grep -A1 '^ *copy_github_assets "\$project_path"' "$1" | grep -q scaffold_allow_pull_request_target
}

mutant() {
	sed "$2" "$1" >"$WORK_DIR/mutant"
	echo "$WORK_DIR/mutant"
}

str_sample="$REPO_ROOT/templates/python-common/.github/workflows/review-threads.yml"
for str_name in $str_names; do
	int_found=0
	for str_file in "$REPO_ROOT"/templates/*/.github/workflows/"$str_name".yml; do
		[ -f "$str_file" ] || continue
		int_found=1
		str_rel="${str_file#"$REPO_ROOT/"}"
		expect "events allowed: $str_rel" 0 check_events "$str_file"
		expect "no PR head checkout: $str_rel" 0 check_no_head_checkout "$str_file"
	done
	expect "a template ships $str_name" 0 test "$int_found" = 1
done

expect "an undeclared event is caught" 1 check_events "$(mutant "$str_sample" 's/^  issue_comment:/  workflow_dispatch:/')"
expect "an inline on: is caught" 1 check_events "$(mutant "$str_sample" 's/^on:/on: [push]/')"
write_step() {
	printf '    steps:\n      - uses: actions/checkout@v7\n        with:\n          %s\n' "$1" >"$WORK_DIR/bad.yml"
}

write_step 'ref: ${{ github.event.pull_request.base.sha }}'
expect "a base checkout passes" 0 check_no_head_checkout "$WORK_DIR/bad.yml"
for str_bad in 'ref: ${{ github.head_ref }}' 'ref: ${{ github.event.pull_request.head.sha }}' \
	'ref: ${{ github.event.pull_request.merge_commit_sha }}' 'ref: refs/pull/1/head' \
	'ref: ${{ env.HEAD_SHA }}' 'persist-credentials: false' 'repository: someone/fork'; do
	write_step "$str_bad"
	expect "caught: $str_bad" 1 check_no_head_checkout "$WORK_DIR/bad.yml"
done
for str_bad in '- run: git checkout "$HEAD_SHA"' '- run: git -C repo fetch origin "$GITHUB_HEAD_REF"' \
	'- run: gh pr checkout 1' '- uses: ./.github/actions/checkout-head'; do
	printf '      %s\n' "$str_bad" >"$WORK_DIR/bad.yml"
	expect "caught: $str_bad" 1 check_no_head_checkout "$WORK_DIR/bad.yml"
done

for str_meta in "$REPO_ROOT"/templates/*/skeleton.meta; do
	str_scaffold="$(grep '^scaffold=' "$str_meta" | cut -d= -f2-)"
	str_files="$(delivered_files "$str_scaffold")"
	expect "$str_scaffold lists workflows" 0 grep -q '^\.github/workflows/' <<<"$str_files"
	expect "$str_scaffold ships the script" 0 check_script_shipped "$str_files"
	expect "$str_scaffold calls the policy after late assets" 0 check_late_assets_call "$REPO_ROOT/$str_scaffold"
done
expect "a skeleton without the script is caught" 1 check_script_shipped .github/workflows/review-threads.yml
expect "a late-assets scaffold without the call is caught" 1 check_late_assets_call \
	"$(mutant "$REPO_ROOT/bin/scaffold/python_api_service.sh" '/scaffold_allow_pull_request_target/d')"

((int_failures == 0)) || { echo "$int_failures failure(s)"; exit 1; }
