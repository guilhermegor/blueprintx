#!/bin/bash

set -uo pipefail

while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RULES="$REPO_ROOT/templates/python-common/bin/enable_repo_rules.sh"
WORKFLOWS=(
	"$REPO_ROOT/.github/workflows/review_threads.yml"
	"$REPO_ROOT/templates/python-common/.github/workflows/review-threads.yml"
)
int_failures=0

check() {
	if "${@:2}"; then
		echo "ok: $1"
	else
		echo "FAIL: $1"
		int_failures=$((int_failures + 1))
	fi
}

wf() {
	python3 -I -c 'import sys,yaml
def one(items):
    assert len(items) == 1, f"{len(items)} steps match"
    return items[0]
d = yaml.safe_load(open(sys.argv[1]))
sys.exit(0 if eval(sys.argv[2]) else 1)' "$1" "$2"
}
app_step() { echo "one([s for s in d['jobs']['publish-app-check']['steps'] if s.get('id') == 'app'])"; }

each_workflow() {
	local str_wf
	for str_wf in "${WORKFLOWS[@]}"; do
		"$@" "$str_wf" || return 1
	done
}

st() { echo "one([s for s in d['jobs']['$1']['steps'] if s.get('id') == '$2' or s.get('name', '').startswith('$2')])"; }

mint_is_gated() { wf "$1" "$(app_step)['if'] == \"env.REVIEW_APP_CONFIGURED == 'true' && needs.review-gate-runner.outputs.head_sha != ''\""; }
mint_is_sha_pinned() { wf "$1" "__import__('re').fullmatch(r'actions/create-github-app-token@[0-9a-f]{40}', $(app_step)['uses'])"; }
mint_scopes_are_minimal() {
	wf "$1" "[k for k in $(app_step)['with'] if k.startswith('permission-')] == ['permission-checks'] and $(app_step)['with']['permission-checks'] == 'write'"
}
skip_notice_logged() { grep -q '::notice::REVIEW_APP_CLIENT_ID' "$1"; }
gate_keeps_github_token() {
	wf "$1" "'secrets.GITHUB_TOKEN' in $(st review-gate-runner gate)['env']['GH_TOKEN']"
}
publish_is_gated() {
	wf "$1" "\"env.REVIEW_APP_CONFIGURED == 'true'\" in $(st publish-app-check 'Publish the check run')['if']"
}
publish_needs_mint() {
	wf "$1" "\"steps.app.outcome == 'success'\" in $(st publish-app-check 'Publish the check run')['if']"
}
reordered_workflow_still_probes_true() {
	local str_copy int_rc
	str_copy="$(mktemp)"
	python3 -I -c 'import sys,yaml;yaml.safe_dump(yaml.safe_load(open(sys.argv[1])),open(sys.argv[2],"w"),sort_keys=True)' "$1" "$str_copy"
	mint_is_gated "$str_copy" && mint_is_sha_pinned "$str_copy" && mint_scopes_are_minimal "$str_copy" &&
		gate_keeps_github_token "$str_copy" && publish_is_gated "$str_copy" && publish_needs_mint "$str_copy" &&
		publish_uses_resolved_head "$str_copy" && gate_job_holds_no_app_token "$str_copy" &&
		publish_job_runs_no_pr_code "$str_copy" && publish_runs_after_a_failed_gate_job "$str_copy" &&
		client_id_accepts_a_variable "$str_copy" && publish_follows_the_job_result "$str_copy"
	int_rc=$?
	rm -f "$str_copy"
	return "$int_rc"
}
publish_uses_resolved_head() {
	wf "$1" "$(st publish-app-check 'Publish the check run')['env']['STR_HEAD'] == '\${{ needs.review-gate-runner.outputs.head_sha }}'" &&
		wf "$1" "$(st review-gate-runner 'Post the required')['env']['EVALUATED_HEAD'] == '\${{ steps.head.outputs.sha }}'"
}
gate_never_reruns_its_own_group() { ! grep -q 'rerun_stale_gate_runs' "$1"; }
post_needs_a_head() {
	wf "$1" "\"steps.head.outputs.sha != ''\" in $(st review-gate-runner 'Post the required')['if']"
}
runs_are_serialized_per_pr() {
	wf "$1" "d['jobs']['publish-app-check']['concurrency']['group'] == 'review-app-check-\${{ github.event.pull_request.number || github.event.issue.number }}-\${{ needs.review-gate-runner.outputs.head_sha }}' and d['jobs']['publish-app-check']['concurrency']['cancel-in-progress'] is False"
}
gate_job_holds_no_app_token() {
	wf "$1" "not __import__('re').search('create-github-app-token|REVIEW_APP_', str({k: v for k, v in d['jobs'].items() if k != 'publish-app-check'}))"
}
only_a_passing_gate_publishes_success() {
	grep -qF 'if [ "$GATE_OUTCOME" = success ] && [ "$HEAD_STABLE" = true ] && [ "$JOB_RESULT" = success ]; then str_conclusion=success; fi' "$1" &&
		! grep -qF 'cancelled) str_conclusion' "$1"
}
head_resolved_before_the_guard() {
	grep -q 'name: Gate files unchanged' "$1" || return 0
	[ "$(grep -n 'id: head$' "$1" | cut -d: -f1)" -lt "$(grep -n 'name: Gate files unchanged' "$1" | cut -d: -f1)" ]
}
publish_checks_the_head_did_not_move() {
	grep -qF 'head_stable: ${{ steps.stable.outputs.stable }}' "$1" &&
		awk '/id: stable$/{f=1} /name: Post the required/{f=0} f' "$1" | grep -qF "[ \"\$str_now\" = \"\$STR_HEAD\" ]"
}
publish_job_runs_no_pr_code() {
	wf "$1" "not __import__('re').search('actions/checkout|setup-python|python3? |bin/', str(d['jobs']['publish-app-check'])) and d['jobs']['publish-app-check']['needs'] == 'review-gate-runner'"
}
publish_runs_after_a_failed_gate_job() {
	wf "$1" "d['jobs']['publish-app-check']['if'] == \"!cancelled() && needs.review-gate-runner.result != 'skipped'\""
}
client_id_accepts_a_variable() {
	wf "$1" "'vars.REVIEW_APP_CLIENT_ID' in d['jobs']['publish-app-check']['env']['REVIEW_APP_CONFIGURED']" &&
		wf "$1" "$(app_step)['with']['client-id'] == '\${{ vars.REVIEW_APP_CLIENT_ID || secrets.REVIEW_APP_CLIENT_ID }}'"
}
publish_follows_the_job_result() {
	local str_step="one([s for s in d['jobs']['publish-app-check']['steps'] if s.get('name') == 'Publish the check run from the review-gate App'])"
	wf "$1" "${str_step}['env']['JOB_RESULT'] == '\${{ needs.review-gate-runner.result }}'" &&
		wf "$1" "'\"\$JOB_RESULT\" = success' in ${str_step}['run']"
}
publish_uses_app_token() { grep -qF 'GH_TOKEN: ${{ steps.app.outputs.token }}' "$1"; }

check "mint step runs only when the App secrets are set" each_workflow mint_is_gated
check "mint action is pinned to a full commit SHA" each_workflow mint_is_sha_pinned
check "minted token asks for checks write only" \
	each_workflow mint_scopes_are_minimal
check "one ::notice:: says the App path was skipped" each_workflow skip_notice_logged
check "the gate step still runs on GITHUB_TOKEN" each_workflow gate_keeps_github_token
check "check publishing runs only when the App is configured" each_workflow publish_is_gated
check "check publishing is skipped when minting failed" each_workflow publish_needs_mint
check "posting and publishing share the head resolved before the gate" \
	each_workflow publish_uses_resolved_head
check "no step re-runs this workflow, which would cancel the run in its own concurrency group" \
	each_workflow gate_never_reruns_its_own_group
check "the check-run POST is skipped when no head was resolved" each_workflow post_needs_a_head
check "the publisher has its own per-PR, per-head group with cancel-in-progress: false" each_workflow runs_are_serialized_per_pr
check "the job that runs PR code holds no App token" each_workflow gate_job_holds_no_app_token
check "the head SHA is resolved before the protected-file guard" each_workflow head_resolved_before_the_guard
check "success needs the head to be unchanged since the gate started" each_workflow publish_checks_the_head_did_not_move
check "only a passing gate publishes success" each_workflow only_a_passing_gate_publishes_success
publish_job_fails_on_empty_head() {
	wf "$1" "\"needs.review-gate-runner.outputs.head_sha == ''\" in $(st publish-app-check 'Fail when the gate job produced no head SHA')['if']"
}
check "the publish job fails loud when no head SHA came from the gate job" each_workflow publish_job_fails_on_empty_head
check "the publish job checks out and runs no PR code" each_workflow publish_job_runs_no_pr_code
check "the App client id may come from vars (it is not a secret)" each_workflow client_id_accepts_a_variable
check "the App conclusion follows the gate job result, not the gate step alone" each_workflow publish_follows_the_job_result
check "the publish job still runs after a failed gate job" each_workflow publish_runs_after_a_failed_gate_job
check "the probes still hold on a copy with every key reordered" each_workflow reordered_workflow_still_probes_true
check "check publishing uses the App token" each_workflow publish_uses_app_token

dry() { env -u REVIEW_APP_INTEGRATION_ID "$@" bash "$RULES" dry_run; }
unpinned_by_default() { dry | grep -qF '"context":"Review threads answered"}' && ! dry | grep -q integration_id; }
pinned_when_set() { dry REVIEW_APP_INTEGRATION_ID=12345 | grep -q '"context":"Review threads answered","integration_id":12345'; }
rejects_non_numeric() {
	local str_out int_rc
	str_out="$(REVIEW_APP_INTEGRATION_ID='1;x' bash "$RULES" dry_run 2>&1)"
	int_rc=$?
	[ "$int_rc" -eq 2 ] && grep -qF "must be the App's numeric id" <<<"$str_out"
}

pin_warning_only_when_pinned() {
	local str_dir str_out
	str_dir="$(mktemp -d)"
	cp -r "$(dirname "$RULES")"/. "$str_dir"/
	printf 'Classify and gate this PR\n' >"$str_dir/required-checks.txt"
	printf '#!/bin/sh\nexit 1\n' >"$str_dir/gh"
	chmod +x "$str_dir/gh"
	str_out="$(PATH="$str_dir:$PATH" REVIEW_APP_INTEGRATION_ID=12345 timeout 30 bash "$str_dir/enable_repo_rules.sh" 2>&1 </dev/null || true)"
	rm -rf "$str_dir"
	! grep -qF 'is pinned to App' <<<"$str_out"
}
warns_when_pinned() {
	local str_dir str_out
	str_dir="$(mktemp -d)"
	cp -r "$(dirname "$RULES")"/. "$str_dir"/
	printf 'Review threads answered\n' >"$str_dir/required-checks.txt"
	printf '#!/bin/sh\nexit 1\n' >"$str_dir/gh"
	chmod +x "$str_dir/gh"
	str_out="$(PATH="$str_dir:$PATH" REVIEW_APP_INTEGRATION_ID=12345 timeout 30 bash "$str_dir/enable_repo_rules.sh" 2>&1 </dev/null || true)"
	rm -rf "$str_dir"
	grep -qF 'is pinned to App' <<<"$str_out"
}

STR_PUT_DIR=""
INT_APPLY_RC=0
trap '[ -z "$STR_PUT_DIR" ] || rm -rf "$STR_PUT_DIR"' EXIT

apply_with_live_ruleset() {
	local str_live="$1" str_env_id="$2" str_get_fails="$3" str_repo
	local -a list_env=(REVIEW_APP_INTEGRATION_ID="$str_env_id")
	[ "$str_env_id" != UNSET ] || list_env=(-u REVIEW_APP_INTEGRATION_ID)
	[ -z "$STR_PUT_DIR" ] || rm -rf "$STR_PUT_DIR"
	STR_PUT_DIR="$(mktemp -d)"
	str_repo="$(mktemp -d)"
	cp -r "$(dirname "$RULES")"/. "$STR_PUT_DIR"/
	printf 'Review threads answered\n' >"$STR_PUT_DIR/required-checks.txt"
	cat >"$STR_PUT_DIR/gh" <<'STUB'
#!/bin/bash
case "$*" in
"auth status") exit 0 ;;
*"-X PUT"*) cat >"$(dirname "$0")/put.json" ;;
*"rulesets?per_page"*) echo "7 active" ;;
*"rulesets/7"*)
	[ "$STUB_GET_FAILS" = 1 ] && exit 1
	str_pin=""
	[ -z "$STUB_LIVE" ] || str_pin=",\"integration_id\":$STUB_LIVE"
	str_filter=""
	while [ $# -gt 0 ]; do
		[ "$1" != --jq ] || str_filter="$2"
		shift
	done
	printf '{"id":7,"name":"pr-quality-gate","rules":[{"type":"pull_request","parameters":{}},{"type":"required_status_checks","parameters":{"strict_required_status_checks_policy":false,"required_status_checks":[{"context":"CodeQL","integration_id":57789},{"context":"Review threads answered"%s}]}}]}' "$str_pin" |
		jq -r "$str_filter"
	;;
esac
STUB
	chmod +x "$STR_PUT_DIR/gh"
	git -C "$str_repo" init -q
	git -C "$str_repo" remote add origin https://github.com/o/r.git
	(cd "$str_repo" && env "${list_env[@]}" \
		STUB_LIVE="$str_live" STUB_GET_FAILS="$str_get_fails" PATH="$STR_PUT_DIR:$PATH" \
		timeout 30 bash "$STR_PUT_DIR/enable_repo_rules.sh" >"$STR_PUT_DIR/out.log" 2>&1 </dev/null)
	INT_APPLY_RC=$?
	rm -rf "$str_repo"
}

applied_with_pin() { [ "$INT_APPLY_RC" -eq 0 ] && [ -e "$STR_PUT_DIR/put.json" ] && [ "$(put_pin)" = "$1" ]; }

put_pin() {
	python3 -I -c 'import json,sys
rules = json.load(open(sys.argv[1]))["rules"]
checks = [c for r in rules if r["type"] == "required_status_checks" for c in r["parameters"]["required_status_checks"]]
print(*[c.get("integration_id", "") for c in checks if c["context"] == "Review threads answered"])' "$STR_PUT_DIR/put.json"
}

rerun_without_the_id_keeps_the_live_pin() {
	apply_with_live_ruleset 12345 "" 0
	applied_with_pin 12345
}
rerun_with_the_id_unset_keeps_the_live_pin() {
	apply_with_live_ruleset 12345 UNSET 0
	applied_with_pin 12345
}
rerun_with_no_live_pin_stays_unpinned() {
	apply_with_live_ruleset "" "" 0
	applied_with_pin ""
}
explicit_id_overrides_the_live_pin() {
	apply_with_live_ruleset 12345 99 0
	applied_with_pin 99
}
failed_live_read_aborts_without_writing() {
	apply_with_live_ruleset "" "" 1
	[ "$INT_APPLY_RC" -ne 0 ] && [ ! -e "$STR_PUT_DIR/put.json" ] &&
		grep -qF 'Could not READ ruleset 7 on o/r' "$STR_PUT_DIR/out.log"
}
check "re-applying without the id keeps the live ruleset pin" rerun_without_the_id_keeps_the_live_pin
check "re-applying with the id truly unset keeps the live ruleset pin" rerun_with_the_id_unset_keeps_the_live_pin
check "a live ruleset with no pin stays unpinned" rerun_with_no_live_pin_stays_unpinned
check "an explicit id overrides a different live pin" explicit_id_overrides_the_live_pin
check "a failed live-ruleset read aborts the apply and writes nothing" failed_live_read_aborts_without_writing
check "no pin warning when the review check is not in required-checks" pin_warning_only_when_pinned
check "the pin warning appears when the review check is pinned" warns_when_pinned
check "dry_run prints no integration_id when the flag is unset" unpinned_by_default
check "dry_run pins the review check when the id is set" pinned_when_set
leading_zero_refused() {
	local str_out int_rc
	str_out="$(REVIEW_APP_INTEGRATION_ID=0123 bash "$RULES" dry_run 2>&1)"
	int_rc=$?
	[ "$int_rc" -eq 2 ] && grep -qF "must be the App's numeric id" <<<"$str_out"
}
check "a leading-zero integration id is refused" leading_zero_refused
check "a non-numeric integration id is refused" rejects_non_numeric

gate_holds_no_actions_write() { ! grep -qE '^ +actions: write$' "$1"; }
check "no job holds actions: write now that nothing re-runs a workflow" each_workflow gate_holds_no_actions_write

[ "$int_failures" -eq 0 ] && echo "all passed" || {
	echo "$int_failures failure(s)"
	exit 1
}
