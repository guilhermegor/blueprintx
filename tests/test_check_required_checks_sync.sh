#!/bin/bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GATE="$REPO_ROOT/bin/ci/check_required_checks_sync.py"
str_tmp="$(mktemp -d)"
trap 'rm -rf "$str_tmp"' EXIT
int_failures=0

fixture() {
	rm -rf "${str_tmp:?}/wf" && mkdir -p "$str_tmp/wf"
	cat >"$str_tmp/wf/a.yml" <<'EOF'
name: a
on: pull_request
jobs:
  lint:
    name: Lint gate
    runs-on: ubuntu-latest
    steps: [{run: "true"}]
  draft-only:
    name: Draft only
    if: github.event.pull_request.draft == false
    runs-on: ubuntu-latest
    steps: [{run: "true"}]
  dependent:
    name: Dependent gate
    needs: draft-only
    runs-on: ubuntu-latest
    steps: [{run: "true"}]
EOF
	cat >"$str_tmp/wf/b.yml" <<'EOF'
name: b
on:
  pull_request:
    branches: [develop]
jobs:
  filtered:
    name: Filtered gate
    runs-on: ubuntu-latest
    steps: [{run: "true"}]
EOF
	printf 'external|App check|emitted by an app\n' >"$str_tmp/policy.txt"
	expected '"Lint gate", "App check"' ''
}

expected() {
	printf '{"classic": [%s], "ruleset": [%s]}' "$1" "$2" >"$str_tmp/exp.json"
}

run_gate() {
	python3 -I "$GATE" --workflows "$str_tmp/wf" --policy "$str_tmp/policy.txt" \
		--expected "$str_tmp/exp.json" "$@" 2>&1
}

expect() {
	local str_out int_rc=0
	str_out="$(run_gate)" || int_rc=$?
	check "$1" "$int_rc" "$2" "$3" "$str_out"
}

check() {
	if [ "$2" -ne "$3" ] || ! grep -qF -- "$4" <<<"$5"; then
		echo "FAIL: $1 (exit $2, wanted $3, needle '$4')"
		echo "$5"
		int_failures=$((int_failures + 1))
	else
		echo "ok: $1"
	fi
}

fixture
expect "in sync passes" 0 "findings=0"

expected '"Lint gate", "App check", "Ghost job"' ''
expect "required name no job emits fails" 1 "Ghost job"

expected '"Lint gate", "App check"' '"Filtered gate"'
expect "ruleset name behind a branch filter fails" 1 "Filtered gate"

expected '"Lint gate", "App check", "Draft only"' ''
expect "required name behind a job if: fails" 1 "Draft only"

expected '"Lint gate", "App check", "Dependent gate"' ''
expect "required name that needs a conditional job fails" 1 "Dependent gate"

expected '"App check"' ''
expect "unconditional job neither required nor allowlisted fails" 1 "Lint gate"

printf 'optional|Lint gate|measured flaky\n' >>"$str_tmp/policy.txt"
expect "allowlisted optional job passes" 0 "findings=0"

printf 'optional|Gone job|stale\n' >>"$str_tmp/policy.txt"
expect "stale optional entry fails" 1 "Gone job"

fixture
printf 'optional|Lint gate|\n' >>"$str_tmp/policy.txt"
expect "policy line without a reason is rejected" 1 "need"

fixture
printf '{"classic": []}' >"$str_tmp/exp.json"
expect "malformed expected file is rejected" 1 "classic and ruleset"

mkdir -p "$str_tmp/bin"
printf '#!/bin/sh\nexit 1\n' >"$str_tmp/bin/gh"
chmod +x "$str_tmp/bin/gh"
fixture
int_rc=0
str_out="$(PATH="$str_tmp/bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
check "live read error fails closed in CI" "$int_rc" 1 "failing closed" "$str_out"
int_rc=0
str_out="$(PATH="$str_tmp/bin:$PATH" run_gate --live)" || int_rc=$?
check "live read error skips loudly locally" "$int_rc" 0 "SKIPPED" "$str_out"

printf '%s\n' '#!/bin/sh' 'case "$2" in' \
	'"repos/{owner}/{repo}") echo "{\"full_name\":\"o/self\"}" ;;' \
	'*rules/branches/main) echo "[{\"type\":\"required_status_checks\",\"parameters\":{\"required_status_checks\":[{\"context\":\"Rule live\"}]}}]" ;;' \
	'*branches/main) echo "{\"protection\":{\"enabled\":true,\"required_status_checks\":{\"contexts\":[\"Lint gate\",\"Extra live\"]}}}" ;;' \
	'*actions/workflows*page=1) echo "{\"workflows\":[{\"path\":\".github/workflows/other.yml\",\"state\":\"active\"}]}" ;;' \
	'*actions/workflows*page=2) echo "{\"workflows\":[{\"path\":\".github/workflows/a.yml\",\"state\":\"${FAKE_STATE:-active}\"}]}" ;;' \
	'*actions/workflows*) echo "{\"workflows\":[]}" ;;' \
	'*) exit 1 ;;' 'esac' >"$str_tmp/bin/gh"
fixture
int_rc=0
str_out="$(PATH="$str_tmp/bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
check "live drift fails and names both sides" "$int_rc" 1 "not in required-checks.json: Extra live" "$str_out"
check "live ruleset layer comes from the rules in effect on main" "$int_rc" 1 "ruleset: live, not in required-checks.json: Rule live" "$str_out"
check "live drift names the missing live context" "$int_rc" 1 "not live: App check" "$str_out"

fixture
int_rc=0
str_out="$(FAKE_STATE=disabled_manually PATH="$str_tmp/bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
check "live disabled workflow emitting a required context fails" "$int_rc" 1 "emitted by a.yml, state disabled_manually" "$str_out"

fixture
expected '"Review threads answered"' ''
printf '  poster:\n    runs-on: ubuntu-latest\n    steps:\n      - run: gh api repos/o/r/check-runs -f name="Review threads answered"\n' >>"$str_tmp/wf/a.yml"
int_rc=0
str_out="$(FAKE_STATE=disabled_manually PATH="$str_tmp/bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
check "live disabled workflow posting a required check-run fails" "$int_rc" 1 "'Review threads answered' is emitted by a.yml, state disabled_manually" "$str_out"

mkdir -p "$str_tmp/repo_bin"
printf '%s\n' '#!/bin/sh' 'case "$2" in repos/o/r/*) ;; *) exit 1 ;; esac' \
	"exec \"$str_tmp/bin/gh\" \"\$@\"" >"$str_tmp/repo_bin/gh"
chmod +x "$str_tmp/repo_bin/gh"
fixture
int_rc=0
str_out="$(GITHUB_REPOSITORY=o/r PATH="$str_tmp/repo_bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
check "live mode reads the repository it runs in, not a fixed one" "$int_rc" 1 "not in required-checks.json: Extra live" "$str_out"

fixture
printf 'name: c\non: pull_request\njobs:\n  t:\n    name: Wrapped true\n    if: ${{ github.event_name == '"'"'pull_request'"'"' }}\n    runs-on: x\n    steps: []\n  c:\n    name: Wrapped cond\n    if: ${{ github.event.pull_request.draft == false }}\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/c.yml"
expected '"Lint gate", "App check", "Wrapped true"' ''
expect "wrapped always-true if counts as unconditional, wrapped conditional does not" 0 "findings=0"

fixture
printf 'name: k\non:\n  pull_request:\n    branches: [main]\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "a branches filter that includes the base is unconditional" 0 "findings=0"

fixture
printf 'name: k\non:\n  pull_request:\n    branches: [main]\n    paths: [src/**]\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "a base branches filter plus paths stays conditional" 1 "Base gate"

fixture
printf 'name: k\non:\n  pull_request:\n    branches: [main]\n    branches-ignore: [main]\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "a base branches filter plus branches-ignore stays conditional" 1 "Base gate"

fixture
printf 'name: k\non:\n  pull_request:\n    branches: main\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "a scalar branches value naming the base is unconditional" 0 "findings=0"

fixture
printf 'name: k\non:\n  pull_request_target:\n    branches: [main]\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "pull_request_target is never counted, whatever its branches filter" 1 "Base gate"

fixture
printf 'name: k\non:\n  pull_request:\n    branches: [main, "!main"]\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "a negated base entry keeps the branches filter conditional" 1 "Base gate"

fixture
printf 'name: k\non:\n  pull_request:\n    branches: {main: x}\njobs:\n  t:\n    name: Base gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/k.yml"
expected '"Lint gate", "App check", "Base gate"' ''
expect "a malformed branches value is a clean finding, not a traceback" 1 "Base gate"

fixture
printf 'name: d\non: pull_request\njobs:\n  call:\n    uses: ./.github/workflows/x.yml\n' >"$str_tmp/wf/d.yml"
expect "reusable-workflow job fails loudly" 1 "cannot be told here"

fixture
printf 'name: e\non: pull_request_target\njobs:\n  t:\n    name: Target gate\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/e.yml"
expect "pull_request_target alone is judged but conditional, so not flagged" 0 "findings=0"

expected '"Lint gate", "App check", "Target gate"' ''
expect "a required name emitted only via pull_request_target fails" 1 "required but no unconditional PR job emits it: Target gate"

fixture
printf 'name: f\non: pull_request\njobs:\n  m:\n    name: Plain\n    runs-on: x\n    strategy:\n      matrix:\n        os: [a, b]\n    steps: []\n' >"$str_tmp/wf/f.yml"
expected '"Lint gate", "App check", "Plain (a)", "Plain (b)"' ''
expect "matrix name without an expression expands to one GitHub-style name (v1, v2) per combination" 0 "findings=0"

fixture
printf 'name: j\non: pull_request\njobs:\n  m:\n    name: Plain\n    runs-on: x\n    strategy:\n      matrix:\n        os: ${{ fromJSON(needs.x.outputs.m) }}\n    steps: []\n' >"$str_tmp/wf/j.yml"
expect "a dynamic-only matrix dimension fails" 1 "non-list matrix dimension"

fixture
printf 'name: j\non: pull_request\njobs:\n  m:\n    name: Plain\n    runs-on: x\n    strategy:\n      matrix:\n        os: ${{ fromJSON(needs.x.outputs.m) }}\n        v: [1, 2]\n    steps: []\n' >"$str_tmp/wf/j.yml"
expect "a dynamic axis next to a list axis fails" 1 "non-list matrix dimension"

fixture
printf 'name: j\non: pull_request\njobs:\n  m:\n    name: Flag\n    runs-on: x\n    strategy:\n      matrix:\n        on: [true, false]\n    steps: []\n' >"$str_tmp/wf/j.yml"
expected '"Lint gate", "App check", "Flag (true)", "Flag (false)"' ''
expect "boolean matrix values render lowercase" 0 "findings=0"

fixture
printf 'name: g\non: pull_request\njobs:\n  m:\n    name: Dyn\n    runs-on: x\n    strategy:\n      matrix: ${{ fromJSON(needs.x.outputs.m) }}\n    steps: []\n' >"$str_tmp/wf/g.yml"
expect "dynamic fromJSON matrix fails with a clear message" 1 "dynamic matrix"

fixture
printf 'name: h\non:\n  pull_request:\n    types: opened\njobs:\n  s:\n    name: Scalar types\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/h.yml"
expected '"Lint gate", "App check", "Scalar types"' ''
expect "scalar types: is a list, and an incomplete one is conditional" 1 "required but no unconditional PR job emits it: Scalar types"

fixture
printf 'name: h\non:\n  pull_request:\n    types: [opened, reopened, synchronize]\njobs:\n  s:\n    name: Full types\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/h.yml"
expected '"Lint gate", "App check", "Full types"' ''
expect "a complete types: list stays unconditional" 0 "findings=0"

fixture
printf 'optional|Lint gate|one\noptional|Lint gate|two\n' >>"$str_tmp/policy.txt"
expect "duplicate policy line is rejected" 1 "duplicate or conflicting"

fixture
printf 'optional|App check|clash\n' >>"$str_tmp/policy.txt"
expect "optional/external conflict is rejected" 1 "duplicate or conflicting"

fixture
printf 'name: i\non: push\njobs:\n  m:\n    name: Other\n    runs-on: x\n    strategy:\n      matrix:\n        include: [{a: 1}]\n    steps: []\n' >"$str_tmp/wf/i.yml"
int_rc=0
str_out="$(PATH="$str_tmp/bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
check "live reports an unrelated include matrix per workflow" "$int_rc" 1 "i.yml: job 'Other'" "$str_out"
check "live keeps checking everything else" "$int_rc" 1 "not live: App check" "$str_out"

gh_stub() {
	printf '%s\n' '#!/bin/sh' 'case "$2" in' \
	'"repos/{owner}/{repo}") echo "{\"full_name\":\"o/self\"}" ;;' \
		'*rules/branches/main) echo "[]" ;;' \
		"*branches/main) $1 ;;" \
		'*actions/workflows*page=1) echo "{\"workflows\":[{\"path\":\".github/workflows/a.yml\",\"state\":\"active\"}]}" ;;' \
		'*actions/workflows*) echo "{\"workflows\":[]}" ;;' \
		'*) exit 1 ;;' 'esac' >"$str_tmp/bin/gh"
	fixture
	int_rc=0
	str_out="$(PATH="$str_tmp/bin:$PATH" REQUIRED_CHECKS_SYNC_REQUIRED=1 run_gate --live)" || int_rc=$?
}

gh_stub 'echo "{\"protection\":{\"enabled\":false}}"'
check "live treats disabled classic protection as an empty classic set" "$int_rc" 1 "classic: in required-checks.json, not live: Lint gate" "$str_out"
gh_stub 'echo "{\"protection\":{\"enabled\":true,\"required_status_checks\":{\"contexts\":[\"Lint gate\",\"App check\"]}}}"'
check "live enabled classic protection with matching contexts passes" "$int_rc" 0 "findings=0" "$str_out"
gh_stub 'echo "gh: HTTP 403" >&2; exit 1'
check "live unreadable classic endpoint fails closed" "$int_rc" 1 "failing closed" "$str_out"
gh_stub 'echo "{}"'
check "live branch view without a protection key fails closed" "$int_rc" 1 "failing closed" "$str_out"

list_mode() {
	printf '%s\n' "$1" >"$str_tmp/req.txt"
	int_rc=0
	str_out="$(python3 "$GATE" --workflows "$str_tmp/wf" --required-list "$str_tmp/req.txt" 2>&1)" || int_rc=$?
}

fixture
list_mode "Lint gate"
check "list mode: an unconditional job may be required" "$int_rc" 0 "findings=0" "$str_out"
list_mode "Draft only"
check "list mode: a job with an if: cannot be required" "$int_rc" 1 "no unconditional PR job emits it: Draft only" "$str_out"
list_mode "Dependent gate"
check "list mode: a job needing a conditional job cannot be required" "$int_rc" 1 "Dependent gate" "$str_out"
list_mode "Filtered gate"
check "list mode: a branch-filtered job cannot be required" "$int_rc" 1 "Filtered gate" "$str_out"
list_mode "Review threads answered"
check "list mode: a required check-run no workflow posts is refused" "$int_rc" 1 "is posted by no workflow" "$str_out"
cat >"$str_tmp/wf/poster.yml" <<'EOF'
name: Poster
on:
  issue_comment:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: gh api repos/o/r/check-runs -f name="Review threads answered"
EOF
list_mode "Review threads answered"
check "list mode: a workflow that never runs on a PR does not satisfy it" "$int_rc" 1 "is posted by no workflow" "$str_out"
cat >"$str_tmp/wf/poster.yml" <<'EOF'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      # post name="Review threads answered"
      - run: "true"
EOF
list_mode "Review threads answered"
check "list mode: a commented-out post does not satisfy it" "$int_rc" 1 "is posted by no workflow" "$str_out"
cat >"$str_tmp/wf/poster.yml" <<'EOF'
name: Poster
on:
  pull_request_target:
  issue_comment:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: gh api repos/o/r/check-runs -f name="Review threads answered"
EOF
list_mode "Review threads answered"
check "list mode: a PR-triggered workflow that posts the check-run satisfies it" "$int_rc" 0 "findings=0" "$str_out"
cat >"$str_tmp/wf/poster.yml" <<'EOF'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: echo name="Review threads answered"
EOF
list_mode "Review threads answered"
check "list mode: the name in an echo without check-runs does not satisfy it" "$int_rc" 1 "is posted by no workflow" "$str_out"
cat >"$str_tmp/wf/poster.yml" <<'EOF'
name: Poster
on:
  workflow_run:
    workflows: ["a"]
    types: [completed]
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: gh api repos/o/r/check-runs -f name="Review threads answered"
EOF
list_mode "Review threads answered"
check "list mode: a workflow_run relay that posts the check-run satisfies it" "$int_rc" 0 "findings=0" "$str_out"
fixture
expected '"App check","Review threads answered"' ''
printf 'external|Review threads answered|posted by a workflow\noptional|Lint gate|x\n' >>"$str_tmp/policy.txt"

cat >"$str_tmp/wf/poster.yml" <<'EOF'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: echo name="Review threads answered"
EOF
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: a required check-run with no real poster is refused" "$int_rc" 1 "is posted by no workflow" "$str_out"

cat >"$str_tmp/wf/poster.yml" <<'EOF2'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: |
          gh api repos/o/r/check-runs -X POST \
            -f name="Review threads answered"
EOF2
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: a real poster satisfies it" "$int_rc" 0 "findings=0" "$str_out"
check "default mode: the app-posted context is never reported" "$(grep -c 'App check' <<<"$str_out" || true)" 0 "findings=0" "$str_out"

cat >"$str_tmp/wf/poster.yml" <<'EOF2'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo name="Review threads answered"
          gh api repos/o/r/check-runs/1/annotations
EOF2
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: the name and check-runs on separate commands is refused" "$int_rc" 1 "is posted by no workflow" "$str_out"

cat >"$str_tmp/wf/poster.yml" <<'EOF2'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: gh api repos/o/r/commits/abc/check-runs -f check_name="Review threads answered"
EOF2
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: a check_name filter on a read is not a producer" "$int_rc" 1 "is posted by no workflow" "$str_out"

cat >"$str_tmp/wf/poster.yml" <<'EOF2'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: |
          gh api repos/o/r/check-runs -X POST -f "name=Review threads answered"
EOF2
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: a quoted name=value pair is a producer" "$int_rc" 0 "findings=0" "$str_out"

cat >"$str_tmp/wf/poster.yml" <<'EOF2'
name: Poster
on:
  pull_request_target:
jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - run: |
          gh api repos/o/r/check-runs -X POST -f name='Review threads answered'
EOF2
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: a single-quoted name is a producer" "$int_rc" 0 "findings=0" "$str_out"

printf 'name: Poster\non:\n  pull_request_target:\njobs:\n  post:\n    runs-on: ubuntu-latest\n    steps:\n      - run: |\n          gh api repos/o/r/check-runs -X POST \\ \n            -f name="Review threads answered"\n' >"$str_tmp/wf/poster.yml"
int_rc=0
str_out="$(run_gate)" || int_rc=$?
check "default mode: a continuation with trailing space is joined" "$int_rc" 0 "findings=0" "$str_out"

poster() {
	printf 'name: Poster\non:\n  %s\njobs:\n  post:\n    runs-on: ubuntu-latest\n    %s\n    steps:\n      - %s\n        run: gh api repos/o/r/check-runs -f name="Review threads answered"\n' \
		"$1" "$2" "$3" >"$str_tmp/wf/poster.yml"
	list_mode "Review threads answered"
}

str_pr='pull_request_target:'
fixture
while IFS=';' read -r str_desc str_on str_job str_step int_want; do
	poster "$str_on" "$str_job" "$str_step"
	str_needle="is posted by no workflow"
	[ "$int_want" -eq 1 ] || str_needle="findings=0"
	check "producer: $str_desc" "$int_rc" "$int_want" "$str_needle" "$str_out"
done <<CASES
a closed-only trigger is refused;pull_request_target: {types: [closed]};if: always();id: p;1
a path filter is refused;pull_request: {paths: [src/**]};if: always();id: p;1
a review-only job is refused;$str_pr;if: startsWith(github.event_name, 'pull_request_review');id: p;1
a step that never runs is refused;$str_pr;if: true;if: false;1
a step that may run counts;$str_pr;if: true;if: x.y;0
a relay of an unknown workflow is refused;workflow_run: {workflows: [nightly]};if: true;id: p;1
a relay with a branch filter is refused;workflow_run: {workflows: [a], branches: [main]};if: true;id: p;1
a relay of a PR workflow counts;workflow_run: {workflows: [a]};if: true;id: p;0
a job that needs an unreachable job is refused;$str_pr;needs: gone;id: p;1
CASES

poster "$str_pr" "if: vars.unknown" "id: p"
check "producer: an unevaluable job alone is noticed" "$int_rc" 0 "::notice::required check-run 'Review threads answered' is posted only by jobs" "$str_out"
poster "$str_pr" "if: true" "id: p"
check "producer: a job that surely runs passes" "$int_rc" 0 "findings=0" "$str_out"
if grep -qF "is posted only by jobs" <<<"$str_out"; then
	echo "FAIL: producer: a job that surely runs was noticed"
	int_failures=$((int_failures + 1))
fi

fixture
printf '  skipped:\n    if: false\n    runs-on: x\n    steps: []\n  woken:\n    name: Woken\n    needs: skipped\n    if: always()\n    runs-on: x\n    steps: []\n  literal:\n    name: Literal true\n    if: true\n    runs-on: x\n    steps: []\n' >>"$str_tmp/wf/a.yml"
list_mode "Woken"
check "list mode: always() runs after a skipped dependency" "$int_rc" 0 "findings=0" "$str_out"
list_mode "Literal true"
check "list mode: if: true is unconditional" "$int_rc" 0 "findings=0" "$str_out"
check "list mode: says the live ruleset was not read" "$int_rc" 0 "not with the live ruleset" "$str_out"

fixture
printf 'name: d\non: pull_request\njobs:\n  call:\n    uses: ./x.yml\n' >"$str_tmp/wf/d.yml"
list_mode "Lint gate"
check "list mode: an unrelated reusable workflow does not fail" "$int_rc" 0 "::notice::not checked" "$str_out"

fixture
printf 'name: z\non: pull_request\njobs:\n  t:\n    name: Not a workflow\n    runs-on: x\n    steps: []\n' >"$str_tmp/wf/x.yml.toml"
expect "a file GitHub does not read is ignored" 0 "findings=0"

fixture
printf '{"classic": [' >"$str_tmp/exp.json"
expect "invalid JSON in the expected file fails" 1 "failing closed"
rm "$str_tmp/exp.json"
expect "a missing expected file fails" 1 "failing closed"
fixture
printf '{"classic": 1, "ruleset": []}' >"$str_tmp/exp.json"
expect "a non-list layer fails" 1 "failing closed"
fixture
printf 'external|App check|x\n' >"$str_tmp/policy.txt"
expected '"App check"' ''
rm -rf "$str_tmp/wf"
expect "a missing workflows directory fails" 1 "no workflows directory"

str_case="if: github.event_name != 'Pull_Request'"
str_prefix="if: \${{ !startsWith(github.event_name, 'PULL') }}"
fixture
printf '  cased:\n    name: Cased\n    %s\n    runs-on: x\n    steps: []\n  prefixed:\n    name: Prefixed\n    %s\n    runs-on: x\n    steps: []\n' \
	"$str_case" "$str_prefix" >>"$str_tmp/wf/a.yml"
printf '  skipped:\n    if: false\n    runs-on: x\n    steps: []\n  quoted:\n    name: Quoted\n    needs: skipped\n    %s\n    runs-on: x\n    steps: []\n' \
	"if: github.event_name != 'success()'" >>"$str_tmp/wf/a.yml"
list_mode "Cased"
check "list mode: == and != ignore case, as on GitHub" "$int_rc" 1 "no unconditional PR job emits it: Cased" "$str_out"
list_mode "Prefixed"
check "list mode: startsWith ignores case, as on GitHub" "$int_rc" 1 "no unconditional PR job emits it: Prefixed" "$str_out"
list_mode "Quoted"
check "list mode: a status function inside a string is no call" "$int_rc" 1 "no unconditional PR job emits it: Quoted" "$str_out"

relay() {
	printf 'name: %s\non:\n  workflow_run: {workflows: [%s]}\njobs: {}\n' "$1" "$2" >"$str_tmp/wf/$1.yml"
}

str_from_relay="if: github.event.workflow_run.event == 'workflow_run'"
str_from_pr="if: github.event.workflow_run.event == 'pull_request'"
fixture
relay r1 a
relay r2 r1
relay r3 r2
while IFS=';' read -r str_desc str_source str_job int_want; do
	poster "workflow_run: {workflows: [$str_source]}" "$str_job" "id: p"
	str_needle="is posted by no workflow"
	[ "$int_want" -eq 1 ] || str_needle="findings=0"
	check "relay chain: $str_desc" "$int_rc" "$int_want" "$str_needle" "$str_out"
done <<CASES
a second relay counts;r1;$str_from_relay;0
a second relay does not see the first event;r1;$str_from_pr;1
the third level counts;r2;$str_from_relay;0
a fourth level is past GitHub's limit;r3;id: j;1
CASES
fixture
relay r1 r2
relay r2 r1
poster "workflow_run: {workflows: [r1]}" "id: j" "id: p"
check "relay chain: a cycle ends and is refused" "$int_rc" 1 "is posted by no workflow" "$str_out"

fixture
printf 'name: CI\non: pull_request\njobs: {}\n' >"$str_tmp/wf/c.yml"
printf 'name: CI\non: push\njobs: {}\n' >"$str_tmp/wf/z.yml"
poster "workflow_run: {workflows: [CI]}" "id: j" "id: p"
check "relay: a namesake does not hide the PR source" "$int_rc" 0 "findings=0" "$str_out"

fixture
printf 'on: pull_request\njobs: {}\n' >"$str_tmp/wf/u.yml"
poster "workflow_run: {workflows: [.github/workflows/u.yml]}" "id: j" "id: p"
check "relay: an unnamed source is named by its path" "$int_rc" 0 "findings=0" "$str_out"
poster "workflow_run: {workflows: [u.yml]}" "id: j" "id: p"
check "relay: the bare file name is no workflow name" "$int_rc" 1 "is posted by no workflow" "$str_out"

fixture
printf '  skipped:\n    if: false\n    runs-on: x\n    steps: []\n  woken:\n    needs: skipped\n    if: always()\n    runs-on: x\n    steps: []\n  after:\n    name: After woken\n    needs: woken\n    runs-on: x\n    steps: []\n' >>"$str_tmp/wf/a.yml"
list_mode "After woken"
check "list mode: success() looks at every ancestor, not only direct needs" "$int_rc" 1 "no unconditional PR job emits it: After woken" "$str_out"

conditional() {
	fixture
	printf '  probe:\n    name: Probe\n    if: >-\n      %s\n    runs-on: x\n    steps: []\n' "$1" >>"$str_tmp/wf/a.yml"
	list_mode "Probe"
}
while IFS= read -r str_if; do
	conditional "$str_if"
	check "list mode: never unconditional: $str_if" "$int_rc" 1 "no unconditional PR job emits it: Probe" "$str_out"
done <<'CASES'
${{ !github.event_name == 'push' }}
${{ !(false) == 'b' }}
!startsWith(github.event_name, 'issue') == false
(true || github.ref) == (true || github.ref)
${{ true || false }} || ${{ false }}
true || ${{ false }}
TRUE
CASES
while IFS= read -r str_if; do
	conditional "$str_if"
	check "list mode: still unconditional: $str_if" "$int_rc" 0 "findings=0" "$str_out"
done <<'CASES'
${{ !false }}
${{ !!true }}
!(github.event_name == 'push' || github.event_name == 'schedule')
!startsWith(github.event_name, 'issue') && (github.event_name != 'push' || github.x)
CASES

fixture
printf '  skipped:\n    if: false\n    runs-on: x\n    steps: []\n  probe:\n    name: Probe\n    needs: skipped\n    if: "!success()"\n    runs-on: x\n    steps: []\n' >>"$str_tmp/wf/a.yml"
list_mode "Probe"
check "list mode: !success() after a skipped job is not known" "$int_rc" 1 "no unconditional PR job emits it: Probe" "$str_out"

fixture
list_mode ""
int_rc=0
str_out="$(python3 "$GATE" --workflows "$str_tmp/nowhere" --required-list "$str_tmp/req.txt" 2>&1)" || int_rc=$?
check "list mode: a missing workflows directory fails, with an empty list too" "$int_rc" 1 "no workflows directory" "$str_out"

for str_tier in python-common ts-common bash-cli; do
	int_rc=0
	str_out="$(python3 "$GATE" --workflows "$REPO_ROOT/templates/$str_tier/.github/workflows" \
		--required-list "$REPO_ROOT/templates/$str_tier/bin/required-checks.txt" 2>&1)" || int_rc=$?
	check "list mode: shipped $str_tier list is all unconditional" "$int_rc" 0 "findings=0" "$str_out"
done

[ "$int_failures" -eq 0 ] || {
	echo "$int_failures case(s) failed"
	exit 1
}
