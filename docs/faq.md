# **FAQ**

Common questions about using and extending BlueprintX.

> **See also:** [Get Started](get-started.md) · [CLI Reference](cli-reference.md) ·
> [Contributing](contributing.md).

---

## What is BlueprintX?

A Make + bash scaffolding tool that generates opinionated Python and TypeScript project
skeletons (DDD service, MVC service, minimal library, React SPA) with CI, pre-commit, tests,
and docs wired in. It is not a Python application — the Python code lives in `templates/` and is
copied into scaffolded projects.

## How do I scaffold a project?

`make new`, then answer the prompts (language → skeleton → project name). See
[Get Started](get-started.md).

## How do I add a new skeleton?

Create `templates/<name>/` with a `skeleton.meta` descriptor, add a scaffold script under
`bin/scaffold/`, and the menu discovers it automatically. See [Contributing](contributing.md).

## Do I need a global git identity to scaffold?

No. The scaffold's commits use your `user.name` / `user.email` (or the `GIT_AUTHOR_EMAIL` /
`GIT_COMMITTER_EMAIL` environment variables) when set. When none of these is configured it
commits as `BlueprintX Scaffold <scaffold@blueprintx.invalid>` for those commits only, prints a
one-line notice, and never writes the fallback to any git config. Set your own identity later
with `git config --global user.name "Your Name"` and
`git config --global user.email "you@example.com"`.

## Online vs offline scaffolds — what's the difference?

If you connect a GitHub remote, the scaffold ships GitHub-only assets (Actions workflows,
CODEOWNERS, PR template). Without one, it ships an offline git-diff workflow instead. Library
projects also switch versioning: online = tag-driven, offline = a local `poe bump_version`
(`cz bump`, run inside the generated project — not a BlueprintX `make` target).

## I don't use a PR review bot — will the generated project's required check ever pass?

The scaffolder asks *"Will one of these automated reviewers (CodeRabbit, Greptile, Graphite, Copilot,
reviewer-ladder App) review PRs here? Answering no opts the review-thread check out: only human reviews will count."*. The gate
only recognizes the bot logins in the roster, so a project reviewed only by humans answers no.
Answer **no** and it ships `.review-bots.yaml` containing `adopted: false`
(`templates/common/review-bots-optout.yaml`) instead of the real roster. The gate fails closed
on a missing file, and a bare `reviewers: []` is read as "switched off from inside the very PR
it polices", so the explicit `adopted: false` is the only opt-out: the required check still runs
on every PR (nothing else changes in `.github/`), it just reports success instead of demanding a
reviewer that will never exist. The opt-out only counts when the PR's base branch roster declares it too (read over the REST contents API from the project root first, then from `.github/`, so a TypeScript project's roster is found; an unreadable base fails closed, and `--json` reports it as `opt_out_refused`), so a PR cannot opt itself out through the roster alone (a PR that also rewrites the gate script or workflow is a change to the gate itself, caught in review, not by this check) and the first `adopted: false` on an existing project must land by an admin bypass or direct push. Answer **yes** later and replacing that file with the real roster
turns the gate back on — at the path the gate reads, which differs by language: for Python copy
`templates/python-common/.review-bots.yaml` to the project root; for TypeScript copy
`templates/ts-common/.github/.review-bots.yaml` to `.github/.review-bots.yaml`. Replace the file
rather than adding reviewers to it: while `adopted: false` is present the gate stays opted out.
See blueprintx#374 (why this needed a fix), blueprintx#262 (why an empty roster is not the
opt-out) and blueprintx#956 (why the file ships instead of being omitted).

### How does a fallback (ladder) review satisfy the gate?

A roster row with `kind: comment-marker` and a `marker:` string (here `Fallback review — runtime:`)
lets a plain issue comment count as a review. The comment must start with the marker, name the head SHA on its
second line (`Reviewed head: <sha>`), be posted
after the head commit, and be authored by a login listed in the row's `posters:` (the ladder
App, e.g. `guilhermegor-review-ladder[bot]`; `[bot]` is normalised like roster logins, and the
author must also be a GitHub `Bot` actor, so a user registering the bare name does not match). GitHub's
`authorAssociation` is deliberately NOT consulted: the PR author is usually the repo `OWNER`, so
trusting the association let the author self-approve by typing the marker (blueprintx#761). An
empty or missing `posters:` accepts no marker. The row has no `login:` and is
ignored when absent. The comment must also contain the line `0 finding(s) across N reviewed file(s).`; a count above zero, or no such line, fails closed, so a ladder review with findings never satisfies the gate on its own (blueprintx#630). Like a clean-review notice, it proves a review ran, never that a thread was
answered. The workflow needs the `issue_comment` trigger to re-run on that comment (created, edited or deleted). A run triggered by a comment reports on the default branch's head, not the PR's, so a red "Review threads answered" on `main`'s tip after such a comment is that run's own verdict, not a broken `main`; the PR's check is refreshed by the stale-run step. The Python roster
(`templates/python-common/.review-bots.yaml`) and the TypeScript one
(`templates/ts-common/.github/.review-bots.yaml`, workflow `review-threads.yml`) both ship the row and the trigger. See
blueprintx#593.

## How does a scaffolded repo close the issue a merged PR delivered?

Every generated project with a GitHub remote receives `close-linked-issues.yml` and its
`bin/close_linked_issues.sh` (blueprintx#604). Offline scaffolds get neither: their only consumers
are the removed workflows.

GitHub's own `Closes #N` linking can come back empty (a `Closes: #N` with a colon, or a merge
that did not link), which leaves the issue open and keeps a Projects "Item closed" -> Done
automation from firing. On a merged same-repo PR **into the default branch** the workflow closes,
matching strictly (a wrong closure is worse than a missed one). A PR merged into another branch (a
stacked PR) closes nothing, because the work has not reached the default branch. Merges made with
the default `GITHUB_TOKEN` (an auto-merge or merge-queue action) never trigger
`pull_request: closed`, so only merges by a person, an App token or a PAT are covered:

- the issue number in a branch named `<type>/<N>-<slug>`, where the type is `feat`, `feature`,
  `fix`, `bugfix`, `hotfix`, `docs`, `refactor`, `chore` or `test` and `N` is not a year-month
  date (`feat/12-add-thing` closes issue 12; `feat/1999-x` closes 1999; `chore/2026-10-cleanup`
  and `fix/python-3-12` close nothing, and a trailing `-N` is never read). A real issue number
  that looks like a year-month, such as `feat/2010-12-factor-app`, is skipped too: a miss, never a
  wrong closure;
- each `Closes #N`, `Fixes #N` or `Resolves #N` pair in the PR body (GitHub's closing keywords
  `close`, `fix` and `resolve` in their `-s`/`-d`/`-es` forms; colon allowed), at a word
  boundary. `Closes #1, #2` closes only `#1`. Like GitHub's own linker, it ignores fenced code
  blocks, inline code, `>` quotes and `<!-- -->` comments. A negated use is ignored, also across
  a line break: `not`, `never`, `cannot`, `n't`, `no longer`, `revert(s|ed|ing)` or `without`,
  followed by up to three words and the keyword ("does not fully fix #12", "this reverts the
  change that fixes #8"). Any other wording, such as "I doubt this fixes #8", still closes.

It skips the whole PR, branch and body alike, for `dependabot/*`, `renovate/*` and `release/*`
branches (their bodies quote upstream `Fixes #N` text, and a trailing `-4` is a version). It also
skips the PR's own number, any number that is a PR, and `owner/repo#N` references, which point at
another repository. A fork PR is skipped too: its token is read-only. A missing issue (HTTP 404, or 410 for a deleted issue or a repo with Issues
disabled) is skipped; any other API error fails the job, and one failed close does not stop the others. The
branch name and PR body are untrusted text and reach the script only through `env:`. It
complements, and does not replace, the Projects "Item closed -> Done" workflow. It is dropped with
the rest of `.github/` in offline mode.

## The scaffolder offered me a kanban board and labels — what does it do?

After it creates the GitHub repo, the scaffolder creates the house labels (`type:task`,
`type:research`, `type:grilling`, `hitl`, `afk`, `oracle:strong`, `oracle:weak`,
`do-not-merge`) and asks whether to create a `<repo> kanban` GitHub Project. Answer yes and it
creates the board, links it to the repo, sets `Status` to Backlog / Ready / In progress / In
review / Done, and adds `Priority`, `Size`, `Estimate`, `Start date`, `Target date` and
`Points`. Visibility defaults to the repo's own.

It is safe to re-run: labels use `--force`, an existing `<repo> kanban` board is skipped, and two
boards with that title are reported, never guessed between. A token without the `project` scope
prints `gh auth refresh -s project` and scaffolding carries on. Views and the built-in workflows
have no public API, so set them at the URL the scaffolder prints (`.../projects/<n>/workflows`):

- **Auto-add to project:** ON, filter `is:issue is:open`. The default `label:bug` adds almost
  nothing; adding `is:pr` duplicates every issue with its PR card.
- **Item closed** and **Pull request merged** to Done: ON.
- **Pull request linked to issue** to In review: ON. It moves cards for PRs opened outside the
  agent and agrees with the `kanban_lifecycle` hook.
- **Item added to project:** leave OFF. It races the scripted item-add plus status-set flow and
  can overwrite a just-set Ready or Blocked.

A red icon on an OFF workflow only means no value is configured; it is harmless.

## How is BlueprintX itself versioned?

The version is the git tag. Cut a release from the **Release** GitHub Action (enter the version
once); `blueprintx --version` resolves it via `git describe` from a checkout, or a stamped
literal for a packaged install. See the [Changelog](changelog.md).

## Does a review that only has a body need an answer?

Yes. A roster reviewer that posts findings as the review **body**, with no inline thread, used
to satisfy `Review threads answered` unread, because the gate only counted threads (16 PRs
merged that way on 2026-10-05, blueprintx#630). The gate does not parse prose to guess; it
classifies a comment by the structure the comment declares for itself, and when that is
ambiguous it counts the comment as a review, so a valid review is never dropped.

### How the gate classifies a review

A roster author's review (on any commit, as threads are; a `DISMISSED` one is skipped) or issue
comment is a review when it has one of these shapes. A roster issue comment counts only with the
ladder attribution line or a CodeRabbit header, so a status notice such as `Review ladder: all
rungs failed` is not a review. A printed count wins over everything else:

- CodeRabbit's body sections `Outside diff range comments (N)` and `Duplicate comments (N)`
  with `N > 0`: these live only in the body, so they need a reply even when `Actionable comments
  posted: 0`;
- `Actionable comments posted: N` alone: the N findings are inline threads, which the thread
  check already holds (reply and resolve), so the body needs no extra reply for them;
- `N finding(s) across M reviewed file(s)` at the start of a line (the ladder posts no
  threads): `0` is clean, `N > 0` needs a reply;
- the ladder attribution line `Fallback review — runtime: <x>, model: <y> (selected by: <z>)`
  without a count (the claude rung writes prose): a review, unless the prose is only
  `No findings.`;
- a `Review` or `Findings` heading, bullet, bold label or `Review:` line, and numbered
  `Finding 1:` items;
- a severity emoji, `Major`/`Critical`/`Minor`/`Blocker` opening a line as bold, in brackets or
  before `:`/a dash, `Severity: <word>`, or a count that opens a line (`2 finding(s)`).

A line that is only `No findings.`, `Review: no findings`, `Minor: none` or `None.` (and a
heading directly followed by one) is clean. Nitpick and Trivial lines never need a reply.
CodeRabbit's walkthrough, rate-limit and command-reply comments are not reviews because of their
SHAPE: they carry no ladder attribution line, `Actionable` header or body section, and a roster
issue comment counts as a review only with one of those.

Count authority binds to the author, not the body: the `Actionable` header only speaks for
CodeRabbit, and the `N finding(s) across` count only for the ladder app and only with its
attribution line. Any other author's counts are ignored and its body is read by structure, so
quoting a header never clears findings. Quoted lines and fenced blocks are ignored too.

Missing or unrecognised input fails closed: a body section with no parsable count, a ladder
attribution with nothing after it, and a review comment with no timestamp all count as findings;
only an explicit clean statement or a stated `0` clears a review. Issue comments, reviews and
threads are all paginated, so a PR with 140 comments is read in full; a page that fails to load
fails the check instead of shortening the list.

### When the gate runs, and which marker wins

A clean review and a ladder fallback review arrive only as issue comments, so the workflow also
listens to `issue_comment`, and `deleted` re-runs the gate when such a comment is removed. Those
runs report on the default branch's head; the pull request's own required check is refreshed by
the stale-run step. `issue_comment` also fires for plain issues, where there is no pull request to
audit.

When several trusted review markers exist, the latest one decides before the `Reviewed head:` line
is checked. A later marker with a missing or garbled head line fails closed instead of falling back
to an earlier marker.

### How the gate classifies an answer

An answer comes from outside the reviewer roster, is a user account (not a bot, app, organization or deleted ghost),
and is posted **after** the review. It counts when it is either 100 characters or longer, or
has an answer shape at any length: a line that opens with `Reply to review <id>`,
`Answer(s) to ... review`, `Re: review`, `Verdicts`/`Judgment on the ... review`, or a
`review <id>` citation,
`Addressed in <sha>`/`Fixed in <sha>`, a `Finding N:` heading, or a `> quoted finding`
followed by a response. A review request (`@coderabbitai re-review`, `Ready for re-review`) or a status line (`Not
answered yet`) is neither. One reply after the latest
review answers the earlier ones; a body has no thread, so nothing needs resolving. When threads
are also open, the failure lists both. Re-run the check after replying. The tests in
`test_review_threads_gate.py` list every shape with a witness that fails without its marker.
The rule is weaker than a thread: a long comment answers without being tied to a finding.

### When does a review still count after the branch moves?

A review is pinned to the commit it was written against. When no review names the head, the
gate asks whether the PR's **own patch** changed between the reviewed commit `R` and the head
`H`. If it did not, the review covers `H` and the gate prints
`review at R still covers H: the head only merges the base, the PR's own patch is unchanged`.
That is the case of `update-branch`, which the former strict-serial ruleset (off since 2026-11-21, #1285) forced: main is merged in, no code
is written, and a second review of the same diff would only spend a reviewer rung.

The patch is the diff from the merge base with the base branch to the commit. It is
fingerprinted from what the PR authored: the file name, status and previous name, and the
ordered `+`/`-` lines with all whitespace. Hunk headers (coordinates and function context) and
unchanged context lines are dropped, because they describe the base: a merge of main that adds
a function next to the PR's lines splits one hunk into two with different headers, and the PR's
own lines did not change. This is stricter than `git patch-id --stable`, which also
normalises whitespace. The CI checkout is shallow
(`actions/checkout` defaults to `fetch-depth: 1`), so there is no local history for
`git merge-base`; the gate reads the same diff from the GitHub compare API
(`compare/<base>...<commit>`), which computes the merge base server side.

Both compares name the base by the commit SHA read once with the PR, never by branch name, so a
retarget or a push to the base between the two reads cannot make them measure different bases.
The head is fingerprinted once, by the caller, and handed to each comparison, so the guarantee
does not rest on the compare function caching anything: if the head cannot be read the
comparison stops there. Reviewed commits are tried newest first and at most five of them
(`_INT_MAX_REVIEWED_COMMITS`: a PR reviewed at more commits than that is simply re-reviewed),
so a PR makes at most six compare calls. The retarget check below reads the same GraphQL
response as the reviews, so it adds no call of its own; a test pins the worst case, six calls
at the timeout below, to half of the shortest job timeout (10 minutes). A pass that rests on a
carried-forward review is shown in the verdict: one line in the
normal output, and a `carried_forward_from` field (the reviewed commit) under `--json`, where
stdout stays one document. The check runs
after the completion-notice check, so a PR that already passes makes no compare call. Each call
has a 20 second timeout, and a timeout, a missing `gh` or an API error all read as "not
covered", with one line on stderr per failing commit giving the reason (stdout stays the
`--json` document). A
`DISMISSED` review is never carried forward. Every review's findings, threads or body, are
audited afterwards whatever the carry-forward decided.

What carries forward is therefore narrower than "any update-branch". A conflict-free base
edit anywhere, including next to or inside a hunk's three context lines, leaves the fingerprint
alone, since only the PR's own `+`/`-` lines count. The tests pin this against real
`git diff` output. Known ceilings: an identical edit moved to another function matches, because
hunk headers are not hashed (the trade-off of blueprintx#848; `git patch-id` ignores headers
too); and a conflict-free base change can still break the
unchanged patch semantically (main renames a function the PR calls), which a patch comparison
cannot see. That is accepted: a review is repeated only when a conflict or new code changes
the PR's own patch, and CI covers the integration. A PR from a fork whose commits cannot be
compared fails closed like any other error.

A review submitted before the PR's latest base change gets no carry-forward. The compare
measures the patch against today's base, which need not be the base such a review was written
against, so the same fingerprint proves nothing. A review submitted after that change was
written against the current base lineage, so it carries through a merge-only update like on
any other PR (blueprintx#809). The gate looks for a `BASE_REF_CHANGED_EVENT` or
`AUTOMATIC_BASE_CHANGE_SUCCEEDED_EVENT` timeline item (the second is what GitHub records when
it retargets a PR itself after its base branch is merged and deleted) in the same GraphQL
query as the reviews, reads each event's `createdAt`, and refuses a review whose `submittedAt`
is not strictly later than the newest one. When one commit has several live reviews from the
roster, the newest decides, so a post-change review supersedes an earlier one on the same
commit. An event is never removed, so a review older than it stays refused permanently. The gate prints the reason on stderr, and every unreadable answer
fails closed: a missing event list ("retarget state is unknown"), an event or review without a
parseable time, and a review that is not later than the event are all refused, never read as
"never retargeted". The gate reads the filtered `nodes`, never `totalCount`, which ignores the
type filter and counts the whole timeline. A stacked PR whose lower PR merged was retargeted
automatically, so a review from before that retarget needs a fresh one.

Still superseded, so a new review is needed: a merge that resolves a conflict, any new commit,
and a force-push that rewrites the code, because each changes the fingerprint. The gate fails
closed: a missing commit, an API error, a malformed response (`files` not a list, an entry
that is not an object, a non-JSON body), a binary or oversized file with no patch text, or a
full 300-file list is read as "not covered". Two patchless entries are fingerprinted by their
names and blob `sha`, so they carry forward:
an added empty file such as a `py.typed` or `.gitkeep` (status `added`, zero changes, exactly
the empty-blob `sha` `e69de29bb2d1d6434b8b29ae775ad8c2e48c5391`) and a pure rename (status
`renamed`, zero changes, any `sha`, which pins the content at the reviewed head; the
source blob at the merge base is hashed too, so a rename whose source changed in the base is
not carried). A binary file also
reports zero changes, so an `added` entry needs the empty blob. Any other patchless entry, one
without a `sha`, with changes above zero, or a `modified` or `removed` one, counts as "not
covered".

The compare payload and the patch text carry no file mode, so the gate also reads the real
modes from the git tree API (the merge base and the reviewed commit) and hashes them for every
entry, which makes an exec-bit flip, with or without an edit or a rename, break the
carry-forward. If a tree read fails, is truncated, or lacks a path, the gate fails closed and
the review is not carried. A repository so large that GitHub truncates its recursive tree
therefore never carries a review forward.

The compare API returns at most 300 files whatever `per_page` says (it pages commits, not
files), so a list that long may be cut off. The gate asks for `per_page=1` to keep the commit list,
which it does not use, small.

## Why does every scaffold have to ship the hosted-reviewer config?

Every generated project must ship the configuration for the hosted reviewers (CodeRabbit,
Greptile and Graphite); today only Graphite's is listed. Left as a copy list maintained by hand in nine scaffold scripts, that
drifts: MVC once silently lacked shared files (`poetry.toml`, `.coveragerc`). The required
paths are listed once, one bare path per line (blank and `#` lines are ignored), in `templates/common/review-config.manifest`, and
`bin/ci/check_review_config_shipped.sh` checks them in three modes:

- `--static` (pre-commit hook `review-config-shipped`): every manifest path exists under
  `templates/common/`, and every skeleton script discovered from `templates/*/skeleton.meta`
  has a `cp` that copies it (a loop or an unusual copy is a documented limit; `--generated`
  covers it).
- `--generated` (CI job `review-config-shipped`): scaffolds each discovered skeleton with its
  default answers and asserts every manifest path is in the generated tree. This is the real
  oracle: a `cp` line that sits behind a branch the default answers never take passes
  `--static` and fails here. `--skeleton <name>` narrows it to one.
- `--project <dir>` (called by `scaffold_lint_test.sh` for each Python tier): the same
  assertion over one already-generated project.

`templates/common/review-config.manifest` is the list of guarded paths; the PR that ships a
reviewer config file adds its path there, so read the file rather than this page. These are
repo-root files, not GitHub-only assets, so the offline scaffold keeps them:
`apply_offline_mode` drops only `.github/`.

`--static` is a fast heuristic over direct `cp` commands. It reads the scaffold script plus the
`bin/lib/*.sh` helpers it sources, resolves the `*_TEMPLATE_ROOT` variables, and accepts a
path only when a `cp` takes exactly `templates/common/<path>` into a destination ending in
`<path>`, or a recursive copy (`-r`, `-R`, `-a`, `--recursive`) of `templates/common` or one of
its parent directories. Comments, backup files, another template root and unrelated parent
directories do not count. It cannot follow a copy whose source is built at run time (a `for`
loop over a variable, say), so such a script fails `--static` even when it ships the file.
That is the safe direction: write the copy out directly, or rely on `--generated`.

Every project ships the config, offline ones included, because an offline project can later be
promoted to GitHub. `scaffold_lint_test.sh` only forbids four GitHub-only workflow files in an
offline project, none of which is reviewer config.

The manifest only grows: the change that ships a reviewer config file adds that file's path
to the manifest in the same pull request. `check_content` in the script is the hook point for
content checks, such as keeping Greptile queue-only. `tests/test_check_review_config_shipped.sh`
removes a `cp` line, a manifest file and an unshipped entry from a copy of the tree and shows
the gate going red in both modes.

## Why does CI scaffold every skeleton and look for dangling references?

`templates/lib-minimal/mkdocs.yml` once listed `incidents.md` in its nav while the scaffold
script never copied that page, so `mkdocs build --strict` failed in every generated project and
no gate noticed. Each scaffold keeps its own copy list, and the lists drift apart.
`bin/ci/check_generated_references.sh --generated` scaffolds every skeleton found through
`templates/*/skeleton.meta` and fails when a `mkdocs.yml` nav page is missing under its `docs_dir`, or
a `bin/*.sh` / `bin/*.py` path named in `poe_tasks.toml`, `.pre-commit-config.yaml`,
`package.json`, `.vscode/tasks.json`, `Makefile`, `make/*.mk`, a workflow or a composite action is missing from the
tree. A project from which no reference can be extracted fails, so a broken extractor is red.
Only the default-answer scaffold is checked, so online-only and locale variants are not.
`--project <dir>` checks one tree.
`tests/test_check_generated_references.sh` plants a missing reference per kind (a deleted file or a
reference to `bin/nope.sh`) and shows the
gate naming it. The scaffold takes about 95 seconds, so the pre-commit hook runs on the
`manual` stage (`pre-commit run generated-references --hook-stage manual`); CI runs it on
every pull request.

## Why must a test clear the GIT_* environment before running git?

Git exports `GIT_DIR`, `GIT_INDEX_FILE` and `GIT_WORK_TREE` to hooks. A test that runs
`git init`, `git commit` or a real scaffold from a pre-commit hook then acts on the calling
repository, not on its temporary directory. `git -C <dir>` does not help, because `GIT_DIR`
wins over it. This left junk commits on a developer's branch three times (blueprintx#901).

`bin/ci/check_test_git_env.sh` (pre-commit hook `test-git-env` and the `test-git-env` CI job)
fails when a `tests/*.sh` runs `git init`, `git commit` or a `bin/scaffold/` script before it
clears the variables. Put this near the top of the test:

```bash
while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')
```

`tests/test_check_test_git_env.sh` feeds the gate fixtures from `tests/fixtures/test_git_env/`,
including the uncleared and clear-too-late cases that must fail. Generated Python projects get
the same protection from the autouse `isolate_git_environment` fixture in
`tests/conftest.py`, which removes the repository pointers for every test.

## Which install methods are supported?

Homebrew, Chocolatey, apt, and `make install` from a clone — see the project README.

## Why does `blueprintx new` warn that my install is older than the latest release?

A scaffold copies the templates of the installed package, so a lagging install reintroduces defects `main` already fixed. `warn_if_outdated` in `bin/lib/common.sh` runs at the start of the create flow, asks the public `https://api.github.com/repos/guilhermegor/blueprintx/releases/latest` with `curl -m 3` (no `gh`, login or GNU `timeout` needed, so it also works on stock macOS), and prints one warning when the installed version sorts below the latest tag.

The check never blocks or fails a scaffold. It stays silent when `curl` is absent, the network is offline, the request times out or fails, the install is a development checkout (the `0.0.0` stub) or a prerelease, or `BLUEPRINTX_NO_UPDATE_CHECK` is set to any non-empty value. Upgrade through the package manager you installed with. The should-fail witness is `tests/test_warn_if_outdated.sh`, which stubs `curl`.

## Why does the coverage badge 404 before the first push to main?

The coverage badge is published by `publish-badge.yml` to an orphan `badges` branch on every push to `main`, so the committed repo never carries a stale `coverage.svg`. Until the first `main` push completes, the README badge URL returns 404.

Publishing lives in its own `workflow_run` workflow rather than a job in `tests.yml` because `release-pypi.yaml` and `release-test-pypi.yaml` call `tests.yml` as a reusable workflow: a nested job requesting `contents: write` under a read-only caller makes GitHub reject the whole run, which would break releases. `tests.yml` therefore declares `contents: read` at workflow level. The publisher runs in a `concurrency` group without cancellation and skips itself when the tested commit is no longer the tip of `main`, so an older run cannot overwrite a newer badge. It resets the working tree to the fetched `badges` tip with `git reset --hard`, because `--soft` leaves the index empty and the next commit would delete every other file on that branch.
