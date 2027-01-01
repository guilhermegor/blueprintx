# Promoting an offline scaffold to online

blueprintx#382. `bin/promote_offline_to_online.sh` turns an offline-scaffolded project into an
online one — a GitHub remote, the GitHub-only CI assets, the branch ruleset — without
re-scaffolding and without hand-copying files out of BlueprintX.

## Why offline mode needs an inverse

`apply_offline_mode` (in every `bin/scaffold/python_*.sh` and `ts_react_app.sh`) runs once, at
scaffold time, when the developer declines a GitHub remote: GitHub-only assets are skipped, and
the offline git-diff workflow is copied in instead. Until this script, the only route back to
the online workflow was scaffolding a second project and moving the code across by hand.

## Why this is a standalone script, not a scaffold change

The 5 Python `bin/scaffold/python_*.sh` scripts and `ts_react_app.sh` are left untouched on purpose:
this script does not source or edit any of them — it transcribes their
`copy_github_assets` / `apply_offline_mode` manifests instead (see the table below) and runs
independently. The one thing it does delegate is the branch ruleset: it runs the project's own
`bin/enable_repo_rules.sh`, shipped at scaffold time, rather than carrying a second copy.

## Branch protection: the `pr-quality-gate` ruleset

Generated projects are protected by the `pr-quality-gate` repository **ruleset** on the default
branch, never by classic `branches/<b>/protection`. Every scaffold (and this script, on
promotion) runs the project's own `bin/enable_repo_rules.sh` once the remote exists, so the
rules are in place from the first push instead of after someone remembers `poe enable_repo_rules`.
Classic protection with `required_pull_request_reviews: null` used to be applied here, which left
a direct push to `main` open.

The ruleset requires a pull request, blocks force-push and deletion, and requires the contexts
listed in `bin/required-checks.txt`. GitHub forbids self-approval, so the default is 0 required
approvals; answering yes to "Will human reviewers gate merges?" at scaffold time sets
`RULESET_APPROVALS=1`. The script is idempotent (it updates the ruleset found by name) and, when
rulesets are unavailable (a private repo on a free plan returns 403), it warns loudly and the
scaffold continues.

## Usage

```bash
bin/promote_offline_to_online.sh <project_path> --tier <tier> [options]
```

| Flag | Required | Meaning |
|---|---|---|
| `<project_path>` | yes | Path to the offline-scaffolded project. |
| `--tier` | yes | One of the tiers below. No inference — a wrong guess silently promotes the wrong inventory, so the caller must say which one. |
| `--github-user` | no | GitHub owner for the new repo. Default: `gh api user`. |
| `--visibility public\|private` | no | Default `private`. |
| `--deploy-target none\|pages\|vercel` | no | `react-spa-webpack` only. Default `none` (see caveat below). |
| `--publish none\|pypi\|test-pypi\|both` | no | `lib-minimal` only. Default `none` (see caveat below). |
| `--skip-branch-protection` | no | Skip running `bin/enable_repo_rules.sh` (the branch ruleset). |

## What gets added, per tier

The 5 service tiers (`ddd-service-native-db`, `ddd-service-orm-db`, `mvc-service-native-db`,
`mvc-service-orm-db`, `api-service-native-db`) share one manifest — transcribed from
`copy_github_assets()`, identical across all five:

- `.github/workflows/{tests,review-threads,coderabbit-trigger,review-retry,pr-gate,pr-reconcile,contract-drift,release,docs}.yml`
- `.github/workflows/secret-scan.yml` only when `GITGUARDIAN_API_KEY` is exported (opt-in, as at scaffold time); the key is set as a repo secret after `gh repo create` and before the first push, so the first scan has its key. Setting it is best-effort like the ruleset: if it fails the repo is already created and pushed, so the script warns with the exact `gh secret set` command rather than aborting, and a re-run does nothing
- `.github/CODEOWNERS` (envsubst `GITHUB_USERNAME`, on every tier), `.github/CLAUDE.md`, `.github/PULL_REQUEST_TEMPLATE.md`, `.github/dependabot.yml`
- `SECURITY.md` (envsubst `PROJECT_DISPLAY_NAME`, `REPOSITORY`)

`lib-minimal` (from `lib_minimal_copy_github_assets()`) is the same shape minus
`contract-drift`/`release`, plus `docs.yml` from its own `templates/lib-minimal/.github/workflows/`,
plus `release-pypi.yaml` / `release-test-pypi.yaml` gated by `--publish`.

`react-spa-webpack` (from `ts_react_app.sh`) ships the `templates/ts-common/.github/workflows/`
set (build, lint, test, type-check, secret-scan, review-threads) plus `.github/CLAUDE.md`, `.github/CODEOWNERS`
(envsubst `GITHUB_USERNAME`), `.github/PULL_REQUEST_TEMPLATE.md`, and — gated by `--deploy-target` —
either `deploy-spa.yml` or `deploy-vercel.yml` + `vercel.json`. No `SECURITY.md` or
`dependabot.yml`: `templates/ts-common/` ships neither.

`ts-lib` (from `ts_lib.sh`) ships the same ts-common workflows plus `.github/workflows/{docs,docs-deploy,pack-smoke,release-npm}.yml`
(`release-npm.yml` rendered with `PROJECT_NAME`) plus the shared `CLAUDE.md`, `CODEOWNERS` and PR
template. `bash-cli` (from `bash_cli.sh`) ships `ci.yml` and `release.yml` (rendered with
`PROJECT_NAME`) plus the same three shared files. Neither ships `SECURITY.md`, `dependabot.yml` or
`secret-scan.yml`. Offline removal is the react one: git-diff trio, `git_diffs/` and, where a
`package.json` exists, its `git:diff:*` scripts.

## The two "which one was it" gaps

Neither the original deploy target (react tier) nor the original publish target (lib-minimal)
survives into an offline project — `apply_offline_mode` removes `.github/` entirely for react,
and the workflow was simply never written for lib-minimal's unchosen options. This is the same
gap the issue names for tier itself ("no doctor artifact... no tier marker persisted"): nothing
records the choice, so the script defaults to `none` rather than guess, and documents the flag
instead. Pass `--deploy-target` / `--publish` explicitly if the original choice is known.

## What gets removed (or left, with a warning)

Python tiers: `bin/{git_diff_export,git_diff_apply,git_diff_check,new_branch,git_merge_to_main,protect_branch}.sh`,
`poe_tasks.offline.toml` (and its entry in `poe_tasks.toml`'s `[tool.poe] include` list), and the
swapped `.pre-commit-config.yaml` hook — `protect-branch` (local) is replaced back with the stock
`no-commit-to-branch`. React tier: the git-diff trio and the `git:diff:*` `package.json` scripts;
react's `apply_offline_mode` never swapped a pre-commit hook or wired poe, so neither is touched.

`git_diffs/` is removed only when it holds nothing but the `.keep` placeholder `apply_offline_mode`
created — real exported diffs a user actually placed there are left in place with a warning, never
silently deleted. `bin/lib/common.sh` is left alone in every tier: it is not in the offline-only
list `apply_offline_mode` ships, and other tooling may still use it.

## Preconditions — refuse loudly, never half-promote

Checked before any file is touched, in this order: the `--tier` is one of the known tiers **and**
`templates/<tier>/skeleton.meta` still exists in this BlueprintX checkout (an unknown or
since-removed tier fails loudly rather than copying nothing and reporting success); the
tier-specific options are valid; the target is a git repository; not already fully online (an
`origin` remote **and** `.github/CODEOWNERS` or a populated `.github/workflows/` — that combination is a clean no-op, exit
0); not in the ambiguous state of an `origin` remote **without** GitHub assets (refuses — could be
mid-promotion or a manually-added remote, and guessing which is exactly what this script exists
not to do); the current branch is `main` (the push and the ruleset both target it); the
working tree is clean, unless a previous promotion was interrupted (see below); `gh` is installed
and authenticated. All of these run before any `gh` call that changes anything.

## Idempotency and resuming

Every mutation is independently safe to re-run: file copies overwrite identical content, removals
use `-f`/check-first, the poe-include and pre-commit-hook edits detect their own prior
application and no-op, and `package.json` script stripping only rewrites the file when a `git:diff:*` entry is present. The poe-include
and pre-commit-hook edits **fail loudly** when they find the entry in a shape they do not recognise,
rather than reporting success over a half-edited project.

A run interrupted **before the first push** (most likely: a pre-commit hook rejected the promotion
commit) leaves the copied assets in the working tree and no `origin`. The next run recognises that
state — GitHub assets present, no `origin` — and resumes: it overwrites the workflows from
the templates, repeats the removals and commits again. Only the paths this script itself writes or
removes may be dirty on a resume; any other uncommitted change is refused. The allowlist is by
path, so an uncommitted edit of your own to one of those files (for example `package.json`) is
indistinguishable from the promotion's and is committed with it — stash it first.

**After the first push the project reads as online and a re-run does nothing.** That includes the
ruleset step: it is best-effort, and `enable_repo_rules.sh` exits 0 even when GitHub refuses, so the
script then runs
`bash bin/enable_repo_rules.sh verify && bash bin/enable_repo_rules.sh confirm_ruleset`
and reports "NOT in place" unless both exit 0. `verify` confirms the strict policy is off, but on
its own it is not enough: it also passes when protection is definitely absent. `confirm_ruleset`
is the check that counts, because it requires an active `pr-quality-gate` ruleset that applies a
rule to the default branch. If the step reports "NOT in place", run `bash bin/enable_repo_rules.sh`
yourself with repo-admin rights, then run the same `verify && confirm_ruleset` line to confirm it
took effect, since the apply step exits 0 even when GitHub refuses. What it applies is the same
`pr-quality-gate` ruleset an online scaffold gets: a pull request is required, force-push,
deletion and merge commits on the default branch are blocked, and the always-running checks listed
in `bin/required-checks.txt` are required.

## Verification

`bash -n` and `shellcheck --severity=warning --exclude=SC1091` pass clean (mirrors CI's
`shellcheck` pre-commit hook). `tests/test_promote_offline_to_online.sh` exercises the refusal
paths (not a git repo, unknown tier, dirty tree, `gh` unauthenticated, an `origin` set
without GitHub assets), the already-online no-op (including react-spa-webpack with no
deploy workflow), and every tier's copy manifest against the real `templates/` tree, all against
throwaway local git repos with no network or `gh` auth required.

**Not verified here, and stated rather than glossed over:** a live round trip (scaffold offline →
promote → diff against an online scaffold of the same tier) needs a real `gh`-authenticated
environment with network access to create a repository — the should-fail witness the issue asks
for ("diff the two trees and report the count"). That is a manual verification step for whoever
runs this against a real project; CI cannot create repositories.

## Relationship to #109 and #129

blueprintx#109 (doctor / template-drift check, open) shares this script's shape — reconcile a
scaffolded tree against BlueprintX's current idea of it — but compares against the *template*
where this compares against the *online inventory*. If #109 lands, promotion could become a mode
of it rather than a second walker; until then, keeping this standalone avoids inventing a tier
marker or a data-file abstraction (`.review-bots.yaml`-shaped) for a single consumer. Branch
protection is the one piece that is not duplicated: `apply_branch_protection` delegates to the
project's own `bin/enable_repo_rules.sh` (blueprintx#750).

## Remote creation order at scaffold time

blueprintx#732. `scaffold_create_github_repo` (`bin/lib/scaffold_git_remote.sh`) must not push in
the same `gh repo create` call. The GitGuardian key has to exist before the first push, or the
first `secret_scan` run on `main` of every new repo goes red, so the order is create, set the key,
then push.

- `gh repo create` is called without `--push`, and without `--source`/`--remote` either: `origin`
  is already added, and `gh` fails on an existing remote.
- When create fails because the repo already exists, the function returns 0 so the caller's
  create-failed fallback does not run again. That fallback pushes itself, key first.
- On success the create step has already set the scan key before its push.
- A failed first push after a successful create stops the whole run with a non-zero exit
  (blueprintx#1415). Nothing offline is applied, so `.github` stays, and the message names the repo,
  the push command that finishes it and the steps still to do. Offline mode is only for a run where
  no repo was created. The function exits rather than returns, because every caller reads a non-zero
  return as "no remote" (`|| true` or `if`) and goes offline. `tests/test_scaffold_push_failure.sh`
  runs `new --spec` end to end against both caller shapes, with `GIT_SSH_COMMAND=false` so the push
  fails without touching the network.
- `tests/test_scaffold_git_remote.sh` makes the order observable with a logging `gh` stub and a
  local bare remote: the stub records whether `main` already exists on the remote when the secret
  is set. It covers the ok path, the existing-remote fallback and the failed-push path.

## Merged-branch cleanup (#923)

Right after a successful `gh repo create`, both the scaffold (every skeleton, via
`bin/lib/scaffold_git_remote.sh`) and `bin/promote_offline_to_online.sh` call
`scaffold_enable_delete_branch_on_merge` (`bin/lib/scaffold_repo_settings.sh`). It sends
`gh api -X PATCH repos/<slug> -F delete_branch_on_merge=true` and reads the setting back. A
failure prints a warning and carries on, like branch protection: a repo that already exists is
never aborted over a cosmetic setting.

Every `git init` a scaffold runs, including offline ones, also sets `fetch.prune=true`, so
branches deleted on GitHub disappear from `git branch -r` on the next fetch. `make init` (and
`./tasks.sh init`) sets the same in the BlueprintX clone. Squash-merged local branches are not
deleted; that is a non-goal.
