# Repo policy workflows

Scaffolded GitHub repos carry five server-side PR/issue policies in `.github/workflows/`
(blueprintx#604). Local hooks only guard one machine; these run for every contributor.
Offline scaffolds (no GitHub remote) do not receive them.

| Workflow | Rule |
|----------|------|
| `close-linked-issues.yml` | On a merged same-repo PR into the default branch, closes the issues named by the branch (`<type>/<N>-<slug>`) or by `Closes/Fixes/Resolves #N`. |
| `delete-closed-pr-branch.yml` | On a same-repo PR closed **without merge**, deletes its head branch (`delete_branch_on_merge` never fires there). Deletes only a short-lived `<type>/<N>-<slug>` branch (never `release/*`), and skips forks, the default and base branches, a branch that another open PR uses as its base or head (an unreadable answer counts as in use), a protected branch or one whose protection cannot be read, an already-deleted ref and a branch whose tip is not the PR head; the job summary records the ref and sha for a restore, or the reason for a skip. The logic is `bin/delete_closed_pr_branch.sh` (the workflow passes it `DEFAULT_BRANCH` and `BASE_REF`, so the default and base guards hold in the tested script as well as in the workflow `if:`; the concurrency group is keyed on repository, head repository and head ref), which reuses the branch pattern of `check_pr_policy.sh`. |
| `branch-has-issue.yml` | Assigns the author when a same-repo PR is opened (job `assign`), then fails a PR whose head branch carries no issue number (`<type>/<N>-<slug>`), that has no assignee, or that is linked to no real issue. `release/`, `dependabot/` and `renovate/` branches are exempt from the branch rule. |
| `pr-title-conventional.yml` | Fails a PR title that is not a Conventional Commit; squash merges use it as the commit subject. |
| `pr-body-template.yml` | Fails a PR body missing a `## ` section of `.github/PULL_REQUEST_TEMPLATE.md`. |
| `dependabot-auto-merge.yml` | Arms auto-merge for Dependabot patch/minor bumps; majors wait for a review. See [Dependabot auto-merge](dependabot-auto-merge.md). |

The checks run `bin/check_pr_policy.sh`, copied into the project (never fetched at run time).
Untrusted branch, title and body text reaches the scripts through `env:` only.

Moving cards to In progress / In review is out of scope: `GITHUB_TOKEN` cannot write a
user-owned Projects v2 board, so that stays in a local hook or behind a PAT secret.

## Design notes

- The three check workflows run on `pull_request_target`, so the workflow definition, the script and the
  template all come from the base branch and a PR cannot rewrite the check that judges it. They never
  check out PR code: branch, title and body arrive through `env:` from the event only. Bot authors (`user.type == 'Bot'`) are skipped.
- `check_pr_policy.sh` takes `BRANCH`, `TITLE` or `BODY` (plus `TEMPLATE`, default
  `.github/PULL_REQUEST_TEMPLATE.md`) from the environment and exits 0 (pass), 1 (violation) or 2
  (bad usage). Sourcing it defines the functions without running them, which the tests use.
- A trailing `-<N>` in a branch name is not an issue number (`chore/bump-node-20` is a version).
- The `assign` job skips fork PRs and holds `pull-requests: write`; the `check` job, which `needs: assign`, stays read-only.
- `assign` is idempotent: it runs on any event except `assigned`/`unassigned` while the PR has no assignee, so a cancelled `opened` run cannot leave the author unassigned.
- `check` checks out `base.sha` with `persist-credentials: false`, so the token never reaches PR code. `Branch has issue / check` is not in any shipped `required-checks` list; a repo that required it by hand gets the new rules at once.
- A fork PR is not auto-assigned, so the assignee rule fails it until a maintainer assigns someone; the `assigned` trigger re-runs the check. This is intended.
- The new check names are deliberately absent from each tier's `bin/required-checks.txt`, which
  allows a name only after a real PR has emitted it. Add them once they have reported.
- Offline scaffolds drop `.github/` but keep `close_linked_issues.sh` and `check_pr_policy.sh` in `bin/`, and drop `dependabot_auto_merge.sh` (tracked in #727).

## Allowing `pull_request_target` on public repos (blueprintx#1417)

GitHub blocks `pull_request_target` on public repositories by default: the run ends in
`startup_failure` before any job starts. `bin/enable_repo_rules.sh` creates a repository
[Actions policy](https://docs.github.com/en/rest/actions/policies) that allows it for exact files,
those of this list that the project ships with that trigger: `branch-has-issue`,
`pr-body-template`, `pr-title-conventional`, `dependabot-auto-merge`, `coderabbit-trigger` and
`review-threads`. The scaffolder runs this right after `gh repo create`; the Python service tiers,
which add `.github/` after the first push, run it then. It also runs when you connect a public
repository that already exists, once the first push is accepted: the policy lifts GitHub's default
block there too, for the same files only. Private repos are skipped.

A listed workflow must never check out or run PR code: it runs with a write token and secrets.
A new `pull_request_target` workflow stays blocked until it is added to `POLICY_WORKFLOWS`.

**Backfill an existing public repo** (needs repo-admin): copy the current
`templates/python-common/bin/enable_repo_rules.sh` into the project's `bin/`, with the two
libraries it sources, `templates/common/bin/lib/common.sh` and
`templates/python-common/bin/lib/repo_slug.sh`, into `bin/lib/`, then run

```bash
bash bin/enable_repo_rules.sh actions_policy
```

The command exits non-zero when an API call fails, when it is run from a folder that is not its
repository root, when `GITHUB_REPOSITORY` names another repository than the checkout's GitHub
`origin`, and when a listed workflow declares an event outside the four the policy allows
(`pull_request_target`, `pull_request_review`, `pull_request_review_comment`, `issue_comment`):
the policy would block that trigger. `poe enable_repo_rules` includes the same step, but there a
failure only warns. Run it on an up-to-date default branch: it reads the local workflow files.

An existing policy of the same name is never changed. A wildcard include counts as a difference on purpose. The script names how it differs
(enforcement, files, exclusions, events) and exits non-zero when the difference blocks a listed
workflow; delete the policy (Settings, then Actions, then Policies) and rerun.

`tests/test_actions_policy_workflows.sh` accepts in the shipped listed workflows only a checkout
of the base commit or the default branch, four known actions, and none of a fixed list of commands
that bring in a ref (such as `git fetch`, `git checkout`, `gh pr checkout`). It reads the workflow text only: it does not see code inside the scripts those workflows
call, or inside the actions, and it does not check a project's own edited copies.

## Arming auto-merge from `pr-gate.yml` (blueprintx#1148)

`bin/pr_gate.py` arms native auto-merge with the `enablePullRequestAutoMerge` GraphQL mutation. The
workflow grants `contents: write` beside `pull-requests: write`, because the mutation needs both
([mutation reference](https://docs.github.com/en/graphql/reference/mutations#enablepullrequestautomerge),
[`GITHUB_TOKEN` permissions](https://docs.github.com/en/actions/security-for-github-actions/security-guides/automatic-token-authentication)).

A `pull_request` run triggered by Dependabot gets a read-only token by default
([Dependabot on Actions](https://docs.github.com/en/code-security/dependabot/working-with-dependabot/automating-dependabot-with-github-actions)),
as does a run in a repository whose default workflow permissions are read-only; a `permissions:` block can raise either. GitHub then answers "Resource not accessible by
integration". The gate logs `::notice::auto-merge not armed, step skipped: <reason>` and exits on its own verdict;
labels and the comment still apply, and a refused arming never turns the gate red. `pr_gate.py` never arms a
Dependabot-authored PR whatever its token can do: `dependabot-auto-merge.yml` owns that path, including the
review wait on major bumps. The mutation carries `expectedHeadOid`, so a push during the poll is refused rather
than armed on stale checks. A merge made by auto-merge armed with `GITHUB_TOKEN` does not start `push`
workflows (release, deploy) on the base branch.

The roughly 13 minutes seen on a refused run were the check poll (`GATE_MAX_POLLS` 26 x `GATE_POLL_SECONDS` 30),
which runs before arming on purpose. No retry loop wraps the mutation, so an authorization error is never retried.

## Assignee and linked issue (blueprintx#937)

`check_pr_policy.sh assignee` fails when `ASSIGNEES` is blank. `check_pr_policy.sh linked-issue` reads
`BRANCH`, `TITLE`, `TRACKER` and `CLOSING_COUNT`; `dependabot/`, `renovate/` and `release/` branches skip it
(the same `EXEMPT_BRANCHES` as the branch rule). A dependency bump has no issue behind it, and a release-prep
PR must say `Refs #N`, not `Closes #N`, so the release issue stays open until the install is verified.

| `TRACKER` | Passes when |
|-----------|-------------|
| `github` (default) | `CLOSING_COUNT` (GraphQL `closingIssuesReferences`) is above 0, or the branch number resolves to an `OPEN` issue via `gh issue view`. |
| `linear` | A team key such as `ABC-123` appears in the branch or title (case-insensitive; a leading `<user>/` is ignored; acronyms such as `UTF-8`, `SHA-256` and `node-20` are not keys); Linear's GitHub integration links on that key. Set the repository variable `PR_LINEAR_TEAM_KEYS` (comma-separated, e.g. `ENG,OPS`) to accept only your team keys; without it any `word-N` token outside the acronym list passes, so set it. |
| `regex` | `TRACKER_REGEX` matches the branch or title. |

In `github` mode the branch number must resolve to an issue, never a PR, and `closingIssuesReferences` is empty for stacked PRs (base is not the default branch), which then rely on the branch number. An API read failure (workflow step or `gh issue view`) fails with its own error message and exit 2, never as a policy violation; only gh's "Could not resolve to an issue" counts as not found, so a 404 from a token without access is an API error. A malformed `PR_LINEAR_TEAM_KEYS` or `PR_TRACKER_REGEX` is also exit 2. `release/` PRs need a linked issue in `github` mode. The script needs bash 4 (`${var,,}`). `PR_LINEAR_TEAM_KEYS` is trimmed and must be comma-separated alphanumeric keys. A push re-assigns the author if everyone was unassigned.

The workflow reads the tracker from the repository variables `PR_TRACKER` and `PR_TRACKER_REGEX`. The
script takes forge and tracker only from the environment, so a GitLab caller (out of scope here) is a new
wrapper, not a rewrite.

Self-assignment lives in the same workflow as the check, as a job the check `needs:`, because a separate `pr-self-assign.yml` raced the check on `opened` and its `GITHUB_TOKEN` assignment never re-triggers workflows. The check reads assignees live from the API and also runs on `assigned`/`unassigned`, so a manual change re-evaluates it.

Bot PRs are skipped by the workflow job (`user.type == 'Bot'`) and so never hit the assignee rule here.
Giving each tier's `dependabot.yml` an `assignees:` entry set to the repo owner at scaffold time is
tracked as a follow-up: it needs the scaffold scripts, which this change does not touch.
