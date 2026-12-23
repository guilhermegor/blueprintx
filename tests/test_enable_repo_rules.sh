#!/bin/bash

set -uo pipefail
while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e GIT_)

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/templates/python-common/bin/enable_repo_rules.sh"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

cat >"$WORK_DIR/gh" <<'STUB'
#!/bin/bash
case "$1 $2" in
"auth status") exit 0 ;;
"repo view") echo "o/r"; exit 0 ;;
"pr list")
    [ "${STUB_PRLIST_FAIL:-}" = 1 ] && { echo "boom" >&2; exit 1; }
    echo "7 aaa111"; echo "8 bbb222"; echo "9 ccc333"; echo "10 ddd444"; exit 0 ;;
esac
case "$*" in
*"/rulesets"*) [ "${STUB_RULESET:-}" = present ] && echo 42 ;;
*"git/ref/pull/8/merge"*) echo mmm888 ;;
*"pull/9/"*) exit 1 ;;
*"tool_name=CodeQL&ref=refs/pull/7/head"*) echo aaa111 ;;
*"tool_name=CodeQL&ref=refs/pull/8/merge"*) echo mmm888 ;;
*"&ref=refs/pull/10/"*) echo ddd444 ;;
esac
exit 0
STUB
chmod +x "$WORK_DIR/gh"

run_mode() {
    PATH="$WORK_DIR:$PATH" STUB_RULESET="${2:-}" bash "$SCRIPT" "$1" 2>&1
    echo "rc=$?"
}

assert_has() {
    if grep -q -- "$2" <<<"$3"; then
        echo "ok: $1"
    else
        echo "FAIL ($1): $(tr '\n' '|' <<<"$3")"
        int_failures=$((int_failures + 1))
    fi
}

assert_lacks() {
    if grep -q -- "$2" <<<"$3"; then
        echo "FAIL ($1): $(tr '\n' '|' <<<"$3")"
        int_failures=$((int_failures + 1))
    else
        echo "ok: $1"
    fi
}

test_check_ruleset_flags_missing() {
    local str_out
    str_out="$(run_mode check_ruleset)"
    assert_has "check_ruleset flags an absent ruleset" "NOT present" "$str_out"
    assert_has "check_ruleset exits 1 when absent" "rc=1" "$str_out"
}

test_check_ruleset_passes_when_present() {
    assert_has "check_ruleset exits 0 when present" "rc=0" "$(run_mode check_ruleset present)"
}

test_check_ruleset_unresolved_repo_is_unknown() {
    local str_out
    mkdir -p "$WORK_DIR/norepo"
    str_out="$(cd "$WORK_DIR/norepo" && PATH="$WORK_DIR:$PATH" GITHUB_REPOSITORY="" STUB_NO_REPO=1 bash -c '
        gh() { [ "$1 $2" = "repo view" ] && return 0; command gh "$@"; }
        export -f gh
        bash "$0" check_ruleset' "$SCRIPT" 2>&1)"
    assert_has "unresolved repo is reported UNKNOWN" "UNKNOWN" "$str_out"
}

test_main_resolves_slug_from_origin_when_graphql_fails() {
    local str_out
    mkdir -p "$WORK_DIR/withremote" "$WORK_DIR/f"
    git -C "$WORK_DIR/withremote" init -q
    git -C "$WORK_DIR/withremote" remote add origin https://github.com/acme/widget.git
    sed 's#^"repo view") echo "o/r"; exit 0 ;;#"repo view") echo "graphql down" >\&2; exit 1 ;;#' "$WORK_DIR/gh" >"$WORK_DIR/f/gh"
    chmod +x "$WORK_DIR/f/gh"
    str_out="$(cd "$WORK_DIR/withremote" && PATH="$WORK_DIR/f:$PATH" bash "$SCRIPT" 2>&1)"
    assert_lacks "origin slug survives a GraphQL outage" "No GitHub remote resolved" "$str_out"
}

test_main_without_any_remote_says_no_remote() {
    local str_out
    mkdir -p "$WORK_DIR/noremote" "$WORK_DIR/f"
    git -C "$WORK_DIR/noremote" init -q
    str_out="$(cd "$WORK_DIR/noremote" && PATH="$WORK_DIR/f:$PATH" bash "$SCRIPT" 2>&1)"
    assert_has "no remote at all still says so" "No GitHub remote resolved" "$str_out"
}

test_stranded_names_pr_without_analysis() {
    local str_out
    str_out="$(run_mode stranded)"
    assert_has "stranded names the PR with no analysis" "stranded\|no CodeQL analysis on their head: #" "$str_out"
    assert_lacks "stranded leaves the head-analysed PR #7 out" "head:.*#7" "$str_out"
    assert_lacks "stranded leaves the merge-analysed PR #8 out" "head:.*#8" "$str_out"
}

test_stranded_lookup_failure_is_unknown_not_stranded() {
    local str_out
    str_out="$(run_mode stranded)"
    assert_has "failed lookup names #9 as UNKNOWN" "open PRs #9 (UNKNOWN" "$str_out"
    assert_lacks "failed lookup is not labelled stranded" "head:.*#9" "$str_out"
}

test_stranded_pr_list_failure_is_unknown() {
    assert_has "pr list failure is UNKNOWN, not none" "UNKNOWN, not none" "$(STUB_PRLIST_FAIL=1 run_mode stranded)"
}

mkdir -p "$WORK_DIR/v"
cat >"$WORK_DIR/v/gh" <<'STUB'
#!/bin/bash
[ "$1 $2" = "auth status" ] && exit 0
[ "$1 $2" = "repo view" ] && { echo "o/r"; exit 0; }
str_rule='{"type":"required_status_checks","ruleset_id":42,"parameters":{"strict_required_status_checks_policy":false,"required_status_checks":[{"context":"Review threads answered"}]}}'
case "$2" in
repos/o/r) str_json='{"default_branch":"main"}' ;;
repos/o/r/rulesets|repos/o/r/rulesets\?*)
	[ "${STUB_RULESETS:-}" = forbidden ] && { echo "gh: Forbidden (HTTP 403)" >&2; exit 1; }
	[ "${STUB_RULESETS:-}" = missing ] && { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
	if [ -n "${STUB_TWO:-}" ]; then
		str_json="[{\"id\":41,\"name\":\"pr-quality-gate\",\"enforcement\":\"disabled\"},{\"id\":42,\"name\":\"pr-quality-gate\",\"enforcement\":\"active\"}]"
	elif [ "${STUB_RULESETS:-}" = empty ]; then
		str_json='[]'
	else
		str_json="[{\"id\":42,\"name\":\"pr-quality-gate\",\"enforcement\":\"$STUB_ENFORCEMENT\"}]"
	fi ;;
repos/o/r/rulesets/42) str_json="{\"rules\":[$str_rule]}" ;;
repos/o/r/rules/branches/main*)
	[ "${STUB_EFFECTIVE:-}" = forbidden ] && { echo "gh: Forbidden (HTTP 403)" >&2; exit 1; }
	[ "${STUB_EFFECTIVE:-}" = strict-true ] && STUB_APPLIES=4 && str_other='{"type":"required_status_checks","ruleset_id":99,"parameters":{"strict_required_status_checks_policy":true,"required_status_checks":[{"context":"x"}]}}'
	case "$STUB_APPLIES" in
	4) str_json="[$str_rule,$str_other]" ;;
	1) str_json="[$str_rule]" ;;
	2) [[ " $* " == *" --paginate "* ]] && str_json="[] [$str_rule]" || str_json='[]' ;;
	*) str_json='[]' ;;
	esac
	;;
repos/o/r/branches/main/protection)
	if [[ "${STUB_PROTECTION:-}" == classic-strict-* ]]; then
		str_json="{\"required_status_checks\":{\"strict\":${STUB_PROTECTION#classic-strict-}}}"
	else
	[ "${STUB_PROTECTION:-}" = unprotected-500 ] && { echo "gh: Branch not protected (HTTP 500)" >&2; exit 1; }
	[ "${STUB_PROTECTION:-}" = not-found ] && { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
	[ "${STUB_PROTECTION:-}" = unprotected ] || { echo "gh: Server Error (HTTP 500)" >&2; exit 1; }
	echo '{"message":"Branch not protected","documentation_url":"https://docs.github.com","status":"404"}'
	echo "gh: Branch not protected (HTTP 404)" >&2
	exit 1
	fi
	;;
*) echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;;
esac
str_jq=""
while [ $# -gt 0 ]; do [ "$1" = "--jq" ] && str_jq="$2"; shift; done
jq -r "${str_jq:-.}" <<<"$str_json"
STUB
chmod +x "$WORK_DIR/v/gh"

run_verify() {
    mkdir -p "$WORK_DIR/norepo"
    (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/v:$PATH" GITHUB_REPOSITORY=o/r STUB_ENFORCEMENT="$1" STUB_APPLIES="$2" STUB_PROTECTION="${STUB_PROTECTION-unprotected}" bash "$SCRIPT" "$3" 2>&1)
    echo "rc=$?"
}

test_verify_refuses_a_disabled_ruleset() {
    assert_has "a disabled ruleset is not proof of strict" "rc=1" "$(run_verify disabled 1 verify)"
}

test_verify_refuses_a_ruleset_that_skips_the_default_branch() {
    assert_has "a ruleset not applying to main is not proof" "rc=1" "$(run_verify active 0 verify)"
}

test_verify_accepts_an_active_ruleset_on_the_default_branch() {
    assert_has "an active, applicable ruleset verifies" "rc=0" "$(run_verify active 1 verify)"
}

test_verify_reads_a_rule_on_a_later_page() {
    assert_has "a rule on page 2 still verifies" "rc=0" "$(run_verify active 2 verify)"
}

test_check_ruleset_flags_a_disabled_ruleset() {
    assert_has "a disabled ruleset is not present" "rc=1" "$(run_verify disabled 1 check_ruleset)"
}

test_verify_picks_the_active_ruleset_not_the_first() {
    assert_has "a disabled twin listed first must not decide" "rc=0" "$(STUB_TWO=1 run_verify active 1 verify)"
}

test_confirm_ruleset_applied_only_when_confirmed() {
    assert_has "an active ruleset on the default branch is confirmed" "rc=0" "$(run_verify active 1 confirm_ruleset)"
    assert_has "a ruleset not applying to the default branch is not confirmed" "rc=1" "$(run_verify active 0 confirm_ruleset)"
    assert_has "a disabled ruleset is not confirmed" "rc=1" "$(run_verify disabled 1 confirm_ruleset)"
    assert_has "unreadable rulesets are not confirmed" "rc=1" "$(STUB_RULESETS=forbidden run_verify active 1 confirm_ruleset)"
    assert_has "a 404 on rulesets is not confirmed" "rc=1" "$(STUB_RULESETS=missing run_verify active 1 confirm_ruleset)"
    assert_has "unreadable rules on the default branch are not confirmed" "rc=1" "$(STUB_EFFECTIVE=forbidden run_verify active 1 confirm_ruleset)"
    assert_has "unreadable rulesets stay fail-open for check_ruleset" "rc=0" "$(STUB_RULESETS=forbidden run_verify active 1 check_ruleset)"
}

test_unknown_argument_is_rejected() {
    assert_has "an unknown argument exits 2" "rc=2" "$(run_verify active 1 confirm_rulesets)"
}

test_ruleset_only_repo_has_no_unreadable_protection_warning() {
    local str_out
    str_out="$(STUB_PROTECTION=unprotected run_verify active 1 verify)"
    assert_has "ruleset-only repo still verifies" "rc=0" "$str_out"
    assert_lacks "a 404 Branch not protected is not a read failure" "Could not READ classic" "$str_out"
    assert_has "the absence is reported as info" "No classic branch protection" "$str_out"
}

test_genuine_protection_read_failure_stays_unknown() {
    local str_out
    str_out="$(STUB_PROTECTION='' run_verify active 1 verify)"
    assert_has "a 5xx stays UNKNOWN" "Could not READ classic" "$str_out"
    assert_lacks "the unreadable path is not reported as absent" "No classic branch protection" "$str_out"
    assert_has "an UNKNOWN classic read fails verification even with a verified ruleset" "rc=1" "$str_out"
}

test_not_protected_text_on_a_5xx_stays_unknown() {
    local str_out
    str_out="$(STUB_PROTECTION=unprotected-500 run_verify active 1 verify)"
    assert_has "the 404 status, not the message alone, marks ruleset-only" "Could not READ classic" "$str_out"
    assert_lacks "the unreadable path is not reported as absent" "No classic branch protection" "$str_out"
    assert_has "the 5xx path fails verification (unknown is not proof)" "rc=1" "$str_out"
}

test_plain_404_without_the_message_stays_unknown() {
    local str_out
    str_out="$(STUB_PROTECTION=not-found run_verify active 1 verify)"
    assert_has "a 404 without 'Branch not protected' is a read failure" "Could not READ classic" "$str_out"
    assert_lacks "the unreadable path is not reported as absent" "No classic branch protection" "$str_out"
    assert_has "the plain-404 path fails verification (unknown is not proof)" "rc=1" "$str_out"
}

test_create_sends_strict_false() {
    mkdir -p "$WORK_DIR/c" "$WORK_DIR/norepo"
    cat >"$WORK_DIR/c/gh" <<'STUB'
#!/bin/bash
[ "$1 $2" = "auth status" ] && exit 0
[ "$1 $2" = "repo view" ] && { echo "o/r"; exit 0; }
[[ " $* " == *" -X POST "* && "$*" == *"/rulesets"* ]] && cat >"$STUB_CAPTURE"
exit 0
STUB
    chmod +x "$WORK_DIR/c/gh"
    rm -f "$WORK_DIR/payload.json"
    (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/c:$PATH" GITHUB_REPOSITORY=o/r STUB_CAPTURE="$WORK_DIR/payload.json" bash "$SCRIPT" >/dev/null 2>&1)
    assert_has "the created ruleset sends strict false" '"strict_required_status_checks_policy":false' "$(cat "$WORK_DIR/payload.json" 2>/dev/null)"
}

test_apply_updates_the_active_twin() {
    mkdir -p "$WORK_DIR/tw" "$WORK_DIR/norepo"
    cat >"$WORK_DIR/tw/gh" <<'STUB'
#!/bin/bash
[ "$1 $2" = "auth status" ] && exit 0
[ "$1 $2" = "repo view" ] && { echo "o/r"; exit 0; }
[[ " $* " == *" -X PUT "* ]] && { cat >/dev/null; echo "$4" >"$STUB_CAPTURE"; exit 0; }
[[ "$2" == repos/o/r/rulesets* ]] && { printf '41 disabled\n42 active\n'; exit 0; }
exit 0
STUB
    chmod +x "$WORK_DIR/tw/gh"
    rm -f "$WORK_DIR/put_tw.txt"
    (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/tw:$PATH" GITHUB_REPOSITORY=o/r STUB_CAPTURE="$WORK_DIR/put_tw.txt" bash "$SCRIPT" >/dev/null 2>&1)
    assert_has "the active twin is the one updated" "repos/o/r/rulesets/42" "$(cat "$WORK_DIR/put_tw.txt" 2>/dev/null)"
}

test_update_puts_strict_false_on_an_existing_ruleset() {
    mkdir -p "$WORK_DIR/u" "$WORK_DIR/norepo"
    cat >"$WORK_DIR/u/gh" <<'STUB'
#!/bin/bash
[ "$1 $2" = "auth status" ] && exit 0
[ "$1 $2" = "repo view" ] && { echo "o/r"; exit 0; }
[[ " $* " == *" -X PUT "* && "$*" == *"/rulesets/42"* ]] && { cat >"$STUB_CAPTURE"; exit 0; }
[[ "$2" == repos/o/r/rulesets || "$2" == repos/o/r/rulesets\?* ]] && { echo 42; exit 0; }
exit 0
STUB
    chmod +x "$WORK_DIR/u/gh"
    rm -f "$WORK_DIR/put.json"
    (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/u:$PATH" GITHUB_REPOSITORY=o/r STUB_CAPTURE="$WORK_DIR/put.json" bash "$SCRIPT" >/dev/null 2>&1)
    assert_has "an existing ruleset is PUT with strict false" '"strict_required_status_checks_policy":false' "$(cat "$WORK_DIR/put.json" 2>/dev/null)"
}

test_verify_refuses_a_strict_true_ruleset() {
    mkdir -p "$WORK_DIR/vt" "$WORK_DIR/norepo"
    sed 's/"strict_required_status_checks_policy":false/"strict_required_status_checks_policy":true/' "$WORK_DIR/v/gh" >"$WORK_DIR/vt/gh"
    chmod +x "$WORK_DIR/vt/gh"
    assert_has "the sed made the stub strict true" '"strict_required_status_checks_policy":true' "$(cat "$WORK_DIR/vt/gh")"
    assert_has "strict true is refused by name" "NOT false" "$( (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/vt:$PATH" GITHUB_REPOSITORY=o/r STUB_ENFORCEMENT=active STUB_APPLIES=1 bash "$SCRIPT" verify 2>&1) )"
    assert_has "strict true is no longer accepted" "rc=1" "$( (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/vt:$PATH" GITHUB_REPOSITORY=o/r STUB_ENFORCEMENT=active STUB_APPLIES=1 bash "$SCRIPT" verify 2>&1; echo "rc=$?") )"
}

test_classic_strict_true_refused_false_accepted() {
    local str_out
    str_out="$(STUB_PROTECTION=classic-strict-true run_verify active 1 verify)"
    assert_has "classic strict true is refused" "rc=1" "$str_out"
    assert_has "classic strict true is named" "NOT false" "$str_out"
    str_out="$(STUB_PROTECTION=classic-strict-false run_verify active 1 verify)"
    assert_has "classic strict false is accepted" "rc=0" "$str_out"
    assert_has "classic strict false reads as off, not absent" "is off on o/r:main (classic" "$str_out"
}

test_verify_passes_on_definite_absence_of_both_mechanisms() {
    local str_out
    str_out="$(STUB_RULESETS=empty STUB_PROTECTION=unprotected run_verify active 1 verify)"
    assert_has "no ruleset and no classic protection passes" "rc=0" "$str_out"
    assert_has "definite absence is named as such" "definite absence" "$str_out"
    str_out="$(STUB_RULESETS=missing STUB_PROTECTION=unprotected run_verify active 1 verify)"
    assert_has "a 404 on rulesets is unknown, not absence" "rc=1" "$str_out"
}

test_verify_fails_when_a_mechanism_is_unreadable() {
    local str_out
    str_out="$(STUB_RULESETS=forbidden STUB_PROTECTION=unprotected run_verify active 1 verify)"
    assert_has "a 403 on rulesets fails" "rc=1" "$str_out"
    assert_lacks "a 403 is never reported as absence" "definite absence" "$str_out"
    str_out="$(STUB_RULESETS=empty STUB_PROTECTION='' run_verify active 1 verify)"
    assert_has "absent ruleset with unreadable classic fails" "rc=1" "$str_out"
    assert_lacks "unreadable classic is never reported as absence" "definite absence" "$str_out"
    str_out="$(STUB_RULESETS=forbidden STUB_PROTECTION='' run_verify active 1 verify)"
    assert_has "both unreadable fails" "rc=1" "$str_out"
}

test_absence_fails_when_another_ruleset_enforces_strict() {
    local str_out
    str_out="$(STUB_RULESETS=empty STUB_PROTECTION=unprotected STUB_EFFECTIVE=strict-true run_verify active 1 verify)"
    assert_has "a strict ruleset under another name fails" "rc=1" "$str_out"
    assert_has "the other ruleset is named as the cause" "Another ruleset" "$str_out"
    str_out="$(STUB_RULESETS=empty STUB_PROTECTION=unprotected STUB_EFFECTIVE=forbidden run_verify active 1 verify)"
    assert_has "unreadable effective rules fail" "rc=1" "$str_out"
    str_out="$(STUB_PROTECTION=classic-strict-false STUB_EFFECTIVE=strict-true run_verify active 1 verify)"
    assert_has "a verified classic false still fails on another strict ruleset" "rc=1" "$str_out"
    assert_has "the gate ruleset is present, so the other ruleset is the named cause" "Another ruleset" "$str_out"
    str_out="$(STUB_RULESETS=empty STUB_PROTECTION=classic-strict-false run_verify active 1 verify)"
    assert_has "absent ruleset with classic false passes" "rc=0" "$str_out"
}

test_classic_strict_true_names_the_remedy() {
    assert_has "classic strict true names the PATCH remedy" "required_status_checks -F strict=false" "$(STUB_PROTECTION=classic-strict-true run_verify active 1 verify)"
}

test_rerun_flips_an_existing_strict_true_ruleset_to_false() {
    mkdir -p "$WORK_DIR/f" "$WORK_DIR/norepo"
    cat >"$WORK_DIR/f/gh" <<'STUB'
#!/bin/bash
[ "$1 $2" = "auth status" ] && exit 0
[ "$1 $2" = "repo view" ] && { echo "o/r"; exit 0; }
[[ " $* " == *" -X PUT "* && "$*" == *"/rulesets/42"* ]] && { cat >"$STUB_CAPTURE"; exit 0; }
[[ "$2" == repos/o/r/rulesets || "$2" == repos/o/r/rulesets\?* ]] && { echo 42; exit 0; }
[ "$2" = "repos/o/r/rulesets/42" ] && { echo '{"rules":[{"type":"required_status_checks","parameters":{"strict_required_status_checks_policy":true}}]}'; exit 0; }
exit 0
STUB
    chmod +x "$WORK_DIR/f/gh"
    rm -f "$WORK_DIR/flip.json"
    (cd "$WORK_DIR/norepo" && PATH="$WORK_DIR/f:$PATH" GITHUB_REPOSITORY=o/r STUB_CAPTURE="$WORK_DIR/flip.json" bash "$SCRIPT" >/dev/null 2>&1)
    assert_has "the PUT body carries strict false" '"strict_required_status_checks_policy":false' "$(cat "$WORK_DIR/flip.json" 2>/dev/null)"
    assert_lacks "the PUT body never carries strict true" '"strict_required_status_checks_policy":true' "$(cat "$WORK_DIR/flip.json" 2>/dev/null)"
}

run_policy() {
    local str_dir="$WORK_DIR/pol"
    rm -rf "$str_dir"
    mkdir -p "$str_dir/proj/bin/lib" "$str_dir/proj/.github/workflows"
    cp "$SCRIPT" "$str_dir/proj/bin/"
    cp "$REPO_ROOT/templates/common/bin/lib/common.sh" "$REPO_ROOT/templates/python-common/bin/lib/repo_slug.sh" "$str_dir/proj/bin/lib/"
    cp "$REPO_ROOT/templates/common/.github/workflows/branch-has-issue.yml" \
        "$REPO_ROOT/templates/python-common/.github/workflows/review-threads.yml" \
        "$REPO_ROOT/templates/python-common/.github/workflows/pr-gate-late-rerun.yml" "$str_dir/proj/.github/workflows/"
    cat >"$str_dir/gh" <<'STUB'
#!/bin/bash
[ "$1 $2" = "auth status" ] && exit 0
case "$*" in
*"-X POST"*"/actions/policies"*)
    cat >"$STUB_CAPTURE"
    [ -z "${STUB_POST_FAIL:-}" ] || { echo "gh: Forbidden (HTTP 403)" >&2; exit 1; } ;;
*"/actions/policies/7"*)
    echo "hint: a notice on stderr" >&2
    str_all="$*"
    str_jq="${str_all##*--jq }"
    jq -r "$str_jq" <<<"{\"enforcement\":\"${STUB_ENFORCEMENT:-active}\",
        \"conditions\":{\"workflow_path\":{\"include\":$(jq -nc '$ARGS.positional' --args $STUB_EXISTS),
        \"exclude\":$(jq -nc '$ARGS.positional' --args ${STUB_EXCLUDE:-})}},
        \"rules\":[{\"type\":\"restrict_action_events\",\"parameters\":{\"allowed_events\":
        $(jq -nc '$ARGS.positional' --args ${STUB_EVENTS:-pull_request_target pull_request_review pull_request_review_comment issue_comment})}}]}" ;;
*"/actions/policies"*)
    [ -z "${STUB_LIST_FAIL:-}" ] || { echo "gh: Forbidden (HTTP 403)" >&2; exit 1; }
    echo "hint: a notice on stderr" >&2
    [ -z "${STUB_EXISTS:-}" ] || echo "7 allow pull_request_target for base-only workflows" ;;
"api repos/o/r --jq .private")
    [ -z "${STUB_VIS_FAIL:-}" ] || exit 1
    echo "${STUB_PRIVATE:-false}" ;;
esac
exit 0
STUB
    chmod +x "$str_dir/gh"
    [ -z "${STUB_NO_WORKFLOWS:-}" ] || rm "$str_dir"/proj/.github/workflows/*
    [ -z "${STUB_NESTED:-}" ] || git init -q "$str_dir"
    [ -z "${STUB_ORIGIN:-}" ] || { git init -q "$str_dir/proj" && git -C "$str_dir/proj" remote add origin "$STUB_ORIGIN"; }
    [ -z "${STUB_ONE_WORKFLOW:-}" ] || rm "$str_dir/proj/.github/workflows/review-threads.yml"
    [ -z "${STUB_ON:-}" ] || printf "on:\n${STUB_ON}\n" >"$str_dir/proj/.github/workflows/branch-has-issue.yml"
    [ -z "${STUB_ON_LINE:-}" ] || echo "$STUB_ON_LINE" >"$str_dir/proj/.github/workflows/branch-has-issue.yml"
    PATH="$str_dir:$PATH" GITHUB_REPOSITORY=o/r STUB_CAPTURE="$str_dir/payload.json" \
        bash "$str_dir/proj/bin/enable_repo_rules.sh" actions_policy 2>&1
    echo "rc=$?"
    cat "$str_dir/payload.json" 2>/dev/null
}

test_actions_policy_public_lists_only_shipped_target_workflows() {
    local str_out
    str_out="$(run_policy)"
    assert_has "public repo gets the policy with exact files" \
        '"include":\[".github/workflows/branch-has-issue.yml",".github/workflows/review-threads.yml"\]' "$str_out"
    assert_has "review events stay allowed" '"pull_request_review_comment","issue_comment"' "$str_out"
    assert_lacks "a workflow without the trigger is not listed" "late-rerun" "$str_out"
}

test_actions_policy_skips_say_why() {
    local str_out str_live=".github/workflows/branch-has-issue.yml .github/workflows/review-threads.yml"
    str_out="$(STUB_PRIVATE=true run_policy)"
    assert_has "private repo says why" "is private" "$str_out"
    assert_has "private repo exits 0" "rc=0" "$str_out"
    assert_lacks "private repo writes no policy" "restrict_action_events" "$str_out"
    str_out="$(STUB_EXISTS="$str_live" run_policy)"
    assert_has "a matching policy says it is present" "already present" "$str_out"
    assert_has "a matching policy exits 0" "rc=0" "$str_out"
    assert_lacks "a matching policy is not recreated" "restrict_action_events" "$str_out"
    str_out="$(STUB_EXISTS=.github/workflows/branch-has-issue.yml run_policy)"
    assert_has "a stale policy names the missing file" "missing files: .github/workflows/review-threads.yml" "$str_out"
    assert_has "a stale policy exits 1" "rc=1" "$str_out"
    assert_has "a stale policy says to delete and rerun" "Delete it" "$str_out"
    assert_lacks "a stale policy is not rewritten" "restrict_action_events" "$str_out"
    str_out="$(STUB_NO_WORKFLOWS=1 run_policy)"
    assert_has "no matching workflow says why" "No listed workflow" "$str_out"
    assert_has "no matching workflow exits 0" "rc=0" "$str_out"
}

test_actions_policy_compares_the_whole_policy() {
    local str_out str_live=".github/workflows/branch-has-issue.yml .github/workflows/review-threads.yml"
    str_out="$(STUB_EXISTS="$str_live" STUB_ENFORCEMENT=disabled run_policy)"
    assert_has "a disabled policy is named" "enforcement is 'disabled'" "$str_out"
    assert_has "a disabled policy exits 1" "rc=1" "$str_out"
    str_out="$(STUB_EXISTS="$str_live" STUB_EXCLUDE=.github/workflows/review-threads.yml run_policy)"
    assert_has "an exclusion is named" "excluded files: .github/workflows/review-threads.yml" "$str_out"
    assert_has "an exclusion exits 1" "rc=1" "$str_out"
    str_out="$(STUB_EXISTS="$str_live" STUB_EVENTS=issue_comment run_policy)"
    assert_has "missing events are named" "missing events: .*pull_request_target" "$str_out"
    assert_has "missing events exit 1" "rc=1" "$str_out"
    str_out="$(STUB_EXISTS="$str_live .github/workflows/old.yml" run_policy)"
    assert_has "an extra file is named" "not shipped here: .github/workflows/old.yml" "$str_out"
    assert_has "an extra file blocks nothing" "rc=0" "$str_out"
}

test_actions_policy_ignores_what_blocks_nothing() {
    local str_out str_live=".github/workflows/branch-has-issue.yml .github/workflows/review-threads.yml"
    str_out="$(STUB_EXISTS="$str_live" STUB_EXCLUDE=.github/workflows/old.yml run_policy)"
    assert_has "an unrelated exclusion is named" "unrelated exclusions: .github/workflows/old.yml" "$str_out"
    assert_has "an unrelated exclusion exits 0" "rc=0" "$str_out"
    str_out="$(STUB_EXISTS="$str_live" STUB_EXCLUDE='.github/workflows/review-*' run_policy)"
    assert_has "a wildcard exclusion of a listed file exits 1" "rc=1" "$str_out"
    str_out="$(STUB_ONE_WORKFLOW=1 STUB_EXISTS=.github/workflows/branch-has-issue.yml STUB_EVENTS=pull_request_target run_policy)"
    assert_has "only declared events are required" "already present\|differs" "$str_out"
    assert_lacks "an undeclared event is not missing" "missing events" "$str_out"
    assert_has "an undeclared event exits 0" "rc=0" "$str_out"
}

test_actions_policy_refuses_another_target() {
    local str_out
    str_out="$(STUB_ORIGIN=git@github.com:o/other.git run_policy)"
    assert_has "another origin is refused with both names" "target is o/r but origin of .* is o/other" "$str_out"
    assert_has "another origin exits 1" "rc=1" "$str_out"
    assert_lacks "another origin writes nothing" "restrict_action_events" "$str_out"
    str_out="$(STUB_ORIGIN=https://github.com/O/R.git run_policy)"
    assert_has "the same origin in another case is written" "restrict_action_events" "$str_out"
    assert_has "the success message names the repository" "created on o/r" "$str_out"
}

test_actions_policy_refuses_an_unlisted_event() {
    local str_out str_on
    for str_on in '  workflow_dispatch:\n  pull_request_target:' '    "schedule":\n    pull_request_target:' '  - push\n  - pull_request_target' '- push\n- pull_request_target'; do
        str_out="$(STUB_ON="$str_on" run_policy)"
        assert_has "an unlisted event is refused by file" "branch-has-issue.yml declares '[a-z_]*'" "$str_out"
        assert_has "an unlisted event exits 1" "rc=1" "$str_out"
        assert_lacks "an unlisted event writes nothing" "restrict_action_events" "$str_out"
    done
    str_out="$(STUB_ON_LINE='on: [push, pull_request_target]' run_policy)"
    assert_has "an inline on: is refused" "unreadable-on-line" "$str_out"
    assert_lacks "an inline on: writes nothing" "restrict_action_events" "$str_out"
}

test_actions_policy_failures_exit_non_zero() {
    local str_out
    str_out="$(STUB_POST_FAIL=1 run_policy)"
    assert_has "a failed create warns with the retry command" "bin/enable_repo_rules.sh actions_policy)" "$str_out"
    assert_has "a failed create exits 1" "rc=1" "$str_out"
    str_out="$(STUB_VIS_FAIL=1 run_policy)"
    assert_has "a failed visibility read says so" "Could not read the visibility" "$str_out"
    assert_has "a failed visibility read exits 1" "rc=1" "$str_out"
    str_out="$(STUB_LIST_FAIL=1 run_policy)"
    assert_has "a failed listing says so" "Could not list Actions policies" "$str_out"
    assert_has "a failed listing exits 1" "rc=1" "$str_out"
    assert_lacks "a failed listing writes nothing" "restrict_action_events" "$str_out"
}

test_actions_policy_refuses_a_nested_copy() {
    local str_out
    str_out="$(STUB_NESTED=1 run_policy)"
    assert_has "a copy below the repo root is refused" "not the root of its repository" "$str_out"
    assert_lacks "a copy below the repo root writes nothing" "restrict_action_events" "$str_out"
}

test_actions_policy_public_lists_only_shipped_target_workflows
test_actions_policy_skips_say_why
test_actions_policy_compares_the_whole_policy
test_actions_policy_ignores_what_blocks_nothing
test_actions_policy_refuses_another_target
test_actions_policy_refuses_an_unlisted_event
test_actions_policy_failures_exit_non_zero
test_actions_policy_refuses_a_nested_copy
test_create_sends_strict_false
test_apply_updates_the_active_twin
test_verify_picks_the_active_ruleset_not_the_first
test_verify_passes_on_definite_absence_of_both_mechanisms
test_verify_fails_when_a_mechanism_is_unreadable
test_absence_fails_when_another_ruleset_enforces_strict
test_classic_strict_true_names_the_remedy
test_rerun_flips_an_existing_strict_true_ruleset_to_false
test_update_puts_strict_false_on_an_existing_ruleset
test_classic_strict_true_refused_false_accepted
test_verify_refuses_a_strict_true_ruleset
test_ruleset_only_repo_has_no_unreadable_protection_warning
test_genuine_protection_read_failure_stays_unknown
test_not_protected_text_on_a_5xx_stays_unknown
test_plain_404_without_the_message_stays_unknown
test_verify_refuses_a_disabled_ruleset
test_verify_refuses_a_ruleset_that_skips_the_default_branch
test_verify_accepts_an_active_ruleset_on_the_default_branch
test_check_ruleset_flags_a_disabled_ruleset
test_confirm_ruleset_applied_only_when_confirmed
test_unknown_argument_is_rejected
test_check_ruleset_flags_missing
test_check_ruleset_passes_when_present
test_verify_reads_a_rule_on_a_later_page
test_check_ruleset_unresolved_repo_is_unknown
test_stranded_names_pr_without_analysis
test_stranded_lookup_failure_is_unknown_not_stranded
test_stranded_pr_list_failure_is_unknown
test_main_resolves_slug_from_origin_when_graphql_fails
test_main_without_any_remote_says_no_remote
exit "$int_failures"
