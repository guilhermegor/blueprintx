# Required status checks per scaffolded tier

Answers blueprintx#164: *`REQUIRED_CHECKS` seeds one entry — does a generated
project deserve more?*

`templates/python-common/bin/enable_repo_rules.sh` seeds

```bash
REQUIRED_CHECKS=("Review threads answered")
```

and provisions the `pr-quality-gate` ruleset from it. A name in that array that
no job ever emits is worse than an empty array: branch protection then blocks
every PR forever, waiting for a status that never arrives. So the question is
not "which checks matter?" but "which check names are *emitted on every open
PR* in every tier the script ships to?"

## The qualification rule

A name belongs in `REQUIRED_CHECKS` only if all four hold:

1. It is the literal `jobs.<id>.name:` (or, absent a `name:`, the job id) of a
   workflow **this template ships**. Not a guess, not a reviewer's own status.
   For a job under `strategy: matrix:`, the check-run name GitHub reports is the
   **interpolated per-leg name** (`${{ matrix.* }}` expanded), never the raw
   `name:` string — a matrix job qualifies only if every leg's interpolated name
   is enumerable and stable from a real check-run inventory; absent that
   inventory, treat it as disqualified rather than assume the raw template
   string is what gets reported.
2. Its workflow triggers on `pull_request` with **no `types:` filter**, or with
   a `types:` list that includes `opened`, `reopened`, and `synchronize`, and
   with **no `branches-ignore:`/`paths:`/`paths-ignore:` filter and no `branches:`
   filter that omits `main`** (a `branches:` list containing the literal `main`, with no
   `!` entry, always matches a PR into the protected base; globs such as `**` are not
   interpreted and stay conditional, and `main` is assumed to be the only protected base) —
   otherwise the check is simply absent on some PRs, which reads as permanently
   pending.
3. No job-level `if:` can skip it on an otherwise ordinary PR.
4. It is copied **unconditionally** by every scaffold script that also ships
   `enable_repo_rules.sh` — a shared script cannot require a name that only one
   tier has.

Rule 2 is the one that bites: GitHub cannot distinguish "this check has not
reported yet" from "this check will never report."

## Measured inventory

Measured 2026-09-26 by reading `jobs.*.name` and `on:` in every
`templates/*/.github/workflows/*.y*ml`. Re-measure before trusting it.

### Python tiers — `ddd-service-native-db`, `ddd-service-orm-db`, `mvc-service-native-db`, `mvc-service-orm-db`, `lib-minimal`, `api-service`

| Emitted check name | Workflow | Trigger | Qualifies? |
|---|---|---|---|
| `Review threads answered` | `review-threads.yml` | `pull_request` (+ `_review`, `_review_comment`), no filter | **yes** — seeded today |
| `Classify and gate this PR` | `pr-gate.yml` | `pull_request: types: [opened, synchronize, reopened, labeled, unlabeled]` | **yes** — not seeded |
| `Run Automated Tests (<os>, py<version>)` ×15 | `tests.yml` | `pull_request:` with a `branches:` filter | no — rule 1, the names embed matrix values that drift (`branches: [main]` no longer disqualifies it under rule 2) |
| `Ask CodeRabbit for a review` | `coderabbit-trigger.yml` | `pull_request_target`, job `if: draft == false` | no — rule 3, never reports on a draft PR |
| `Close linked issues of merged PRs` | `pr-reconcile.yml` | `pull_request: types: [closed]` | no — rule 2, *never* reports on an open PR |
| `GitGuardian — secret scan` | `secret-scan.yml` | `pull_request` | no — rule 4, copied only when `GITGUARDIAN_API_KEY` was exported at scaffold time |
| `Re-ask a rate-limited reviewer` | `review-retry.yml` | `schedule`, `workflow_dispatch` | no — rule 2, not a PR event |
| `Contract drift check` | `contract-drift.yml` | `schedule`, `workflow_dispatch` | no — rule 2, not a PR event |
| `build` | `docs.yml` (`lib-minimal` only) | `push`, `pull_request` | no — rule 4, one tier out of six |

### TypeScript tiers — `react-spa-webpack`, `ts-lib`

| Emitted check name | Workflow | Trigger | Qualifies? |
|---|---|---|---|
| `Review threads answered` | `review-threads.yml` | `pull_request` (+ `_review`, `_review_comment`), no filter | **yes** |
| `webpack` | `build.yml` | `push`, `pull_request: branches: [main]` | rule 2 passes (`branches: [main]`); rules 1 and 3 not re-measured; required by nothing, see finding 1 |
| `eslint`, `stylelint` | `lint.yml` | `push`, `pull_request: branches: [main]` | rule 2 passes (`branches: [main]`); rules 1 and 3 not re-measured; required by nothing, see finding 1 |
| `jest` | `test.yml` | `push`, `pull_request: branches: [main]` | rule 2 passes (`branches: [main]`); rules 1 and 3 not re-measured; required by nothing, see finding 1 |
| `type-check` | `type-check.yml` | `push`, `pull_request: branches: [main]` | rule 2 passes (`branches: [main]`); rules 1 and 3 not re-measured; required by nothing, see finding 1 |
| `build` | `docs.yml` (`ts-lib` only) | `push`, `pull_request: branches: [main]` | rule 2 passes (`branches: [main]`); rules 1 and 3 not re-measured; `ts-lib` only; required by nothing, see finding 1 |
| `pack-smoke`, `verdaccio-rehearsal` | `pack-smoke.yml` (`ts-lib` only) | `push`, `pull_request: branches: [main]` | rule 2 passes (`branches: [main]`); rules 1 and 3 not re-measured; `ts-lib` only; required by nothing, see finding 1 |

`verdaccio-rehearsal` publishes a throwaway
`<version>-rehearsal.<run id>.<attempt>` prerelease (`--tag rehearsal`) and
installs that exact version, rather than running a Verdaccio config without an
npmjs uplink (blueprintx#934). Reason: the stock `verdaccio/verdaccio:5` image
proxies npmjs, so publishing `package.json`'s own version 409s once it exists
upstream, and a bare-name install could resolve the upstream package. A
prerelease with a run-unique suffix works regardless of Verdaccio's config and
cannot collide with any version this project publishes. Build metadata (`+…`)
is stripped from the base first, since npm drops it and the suffix would vanish
with it, and `npm version --ignore-scripts` keeps the project's own
`version` lifecycle scripts out of the rehearsal. What the job no longer covers:
publishing the literal `package.json` version. Anything that depends on that
exact string (a tag-comparison `prepublishOnly`, dist-tag logic) is owned by
`release-npm.yml` and its version-already-published guard. Every step after the
bump sees the rewritten `package.json`/`package-lock.json`.
`tests/test_ts_lib_pack_smoke_shape.sh` pins the two halves of the fix.

### Bash tier — `bash-cli`

| Emitted check name | Workflow | Trigger | Qualifies? |
|---|---|---|---|
| `Lint — shellcheck + shfmt` | `ci.yml` | `push`, `pull_request` | yes |
| `Test — bats` | `ci.yml` | `push`, `pull_request` | yes |

`bash-cli` ships **no** review-threads workflow, so the one name every other
tier has in common does not exist there.

## The answer

Three findings, in descending order of cost:

1. **`enable_repo_rules.sh` exists only at `templates/python-common/bin/`.** The
   three non-Python tiers get no branch-protection provisioning at all — for
   them `REQUIRED_CHECKS` is not one entry, it is zero, and the one-to-two
   qualifying names above are required by nothing (`Review threads answered`
   alone for the TypeScript tiers, since the only name verified against every rule is
   `Review threads answered`; the build/lint/test/type-check/docs/pack-smoke
   workflows now pass rule 2 but their rules 1 and 3 have not been re-measured). `templates/ts-common/.github/.review-bots.yaml`
   already notes in passing that the script is "for the Python tiers"; the gap
   was documented as a property, never as a defect. Tracked as a follow-up.
2. **Python deserves exactly one more entry: `Classify and gate this PR`.** It
   passes all four rules — literal job name, `pull_request` with `opened` in
   `types:`, a job-level `if:` that is true for every `pull_request` event, and
   copied by all six Python scaffold scripts. Without it the gate that exists to
   block a PR cannot block it. Tracked as a follow-up, because adding the name
   turns an advisory classifier into a merge blocker — a policy change, not a
   wiring fix.
3. **Nothing else qualifies, and four candidates fail for a reason worth
   naming.** `Close linked issues of merged PRs` is the trap in its purest form:
   it is a real job, in a shipped workflow, on the `pull_request` event, and
   requiring it would deadlock every PR in every generated project, because it
   only runs on `types: [closed]`.

The earlier pass on blueprintx#164 (`.specs/backlog/repo-rules-self-audit-164_20260904_062813.md`)
reached "keep one entry" for the Python tiers by reasoning about
`tests.yml` alone. That conclusion survives for `tests.yml` — for the reason in rule 1 (matrix
names that drift); the `branches: [main]` filter no longer counts against it — but it did not look at `pr-gate.yml`, and it did not look outside
Python at all.

## Keeping BlueprintX's own required checks in sync (blueprintx#535)

The tiers above are about generated projects. For this repo, `main` is protected in two
layers (classic branch protection and the `pr-quality-gate` ruleset), and a required
check is matched by **name**. A renamed job, or a new job nobody required, is silently
not enforced.

The expected contexts per layer are committed in `.github/required-checks.json`.
`bin/ci/check_required_checks_sync.py` compares that file with the jobs that run on every
PR, with no token and no secret. "Every PR" means the workflow triggers on `pull_request`
with no `branches-ignore:`/`paths:`/`paths-ignore:` filter, a `branches:` filter only if it
is a string or list of strings containing literal `main` with no `!` entry, and either no
`types:` or a `types:` (a scalar counts as a one-item list) covering opened, reopened and
synchronize, and the job is unconditional: it has no `if:`, or its `if:` is known to be true on a
`pull_request`. The gate evaluates `true`/`false`, `||`, `&&`, `!`, parentheses, `==`/`!=` and
`startsWith()` on the event name, and the status functions. Strings are compared without case, as
GitHub does. A value that the workflow files do not
say keeps the job conditional, and so does any construct the gate does not read as GitHub documents
it, such as `!` before a comparison (`!` binds tighter) or `${{ }}` around only a part. A skipped job
skips the whole chain of jobs that need it, unless an `if:` calls a status function such as
`always()`. The names of a job that only `uses:` a reusable workflow
cannot be told: this repository's modes fail on it, and the `--required-list` mode of a generated
project reports it and fails only when a required name is missing. Only `.yml` and `.yaml` files are
read.

A required check-run, such as `Review threads answered`, needs a posting step that can run, in a
job that every new pull request reaches: by an unfiltered `pull_request` or `pull_request_target`
trigger, or by a chain of `workflow_run` relays, without a branch filter, that starts at a workflow
that has one. The chain is followed up to GitHub's limit of three relays. A posting job whose
`if:` cannot be evaluated is assumed to run, and the gate prints a notice when no other job posts
the check-run.

A local input that cannot be read fails the gate: the expected file, the workflows directory, or a
missing PyYAML. Only an unreadable API is skipped, and only outside CI.

A matrix job is
expanded to the names GitHub reports: `${{ matrix.k }}` is interpolated, and a `name:` without
one gets the ` (v1, v2)` suffix per combination. A matrix with `include`/`exclude` or a
dynamic `fromJSON` one is reported as unsupported for that job; the workflow's other jobs are
still read, except under `--live`, which drops the rest of that file. Duplicate or conflicting
policy lines are rejected. It fails when:

1. a required context is emitted by no such job; or
2. such a job is neither required nor listed as `optional` in
   `bin/ci/required_checks_policy.txt`, which also lists the `external` contexts (CodeQL,
   GitGuardian) that have no job here. Every line carries a reason.

A workflow triggered only by `pull_request_target` is still judged and listed, but its jobs
are always conditional and so never required: those runs execute against the base branch, and
there is no verified guarantee GitHub attaches their checks to the PR head.

Why the classification is conservative: only a workflow-level filter (`on.pull_request.paths`,
`branches`, `types`) leaves a required check absent, which branch protection reads as pending
forever. A job skipped by a job-level `if:` reports `skipped`, which counts as success. A
conditional job is still treated as not running on every PR, because a gate that may skip is
not one to require, and the allowlist keeps that choice visible.

The JSON itself is checked against the live settings by `--live`, which needs
only read access: it reads classic protection from the public `branches/main` view
(`protection.enabled`, `required_status_checks.contexts`), not the admin-only
`branches/main/protection` endpoint, so the default `GITHUB_TOKEN` suffices. That runs only in
`.github/workflows/verify_required_checks.yml`, on `push` to `main`, a daily schedule and
`workflow_dispatch`, never on `pull_request`, so no PR-controlled code ever runs with it. It fails closed (`REQUIRED_CHECKS_SYNC_REQUIRED=1`) when the API cannot be read,
and fails on `main` when protection drifted from the JSON. Changing protection therefore
means editing the JSON in the same change. `tests/test_check_required_checks_sync.sh`
holds the should-fail cases.

In `--live`, a workflow the gate cannot expand (an `include` matrix, `fromJSON`) is reported
under its own file name and the other checks still run. `--live` also reads `actions/workflows` and fails when a workflow file that emits a required
context is not `active` (disabled in the UI): the context would never report and every PR
would deadlock.

## Dependabot PRs and `Review threads answered`

A pure Dependabot patch/minor PR passes this check without a review; a major still needs one. The rules are in [Dependabot auto-merge](dependabot-auto-merge.md) (blueprintx#800).

In this repository every Dependabot-only PR, major or not, also waits for the four CodeQL
`Analyze (...)` checks, which do not run on Dependabot-only commits. The owner updates the branch,
which starts CodeQL and ends the review exemption, and then merges by hand. The steps are on the
same page (blueprintx#1438).
