# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

BlueprintX is a **Make + bash scaffolding tool** — not a Python application. The root `pyproject.toml` exists only to drive the MkDocs documentation site. All Python code lives inside `templates/` and is copied verbatim into scaffolded projects.

## Commands

### Scaffolding (primary usage)
```bash
make new           # interactive scaffolder — prompts for language, skeleton, project name
make preview       # show all skeleton structures without creating anything
make dev           # scaffold into a temp dir (preserved)
make dev_clean     # scaffold into temp dir, auto-deleted on exit
make dry_run       # print chosen skeleton structure; no files written
```

### Docs site (MkDocs)
```bash
make mkdocs_serve   # installs docs deps then serves at http://0.0.0.0:8000
```

### Dev environment (root project)
```bash
make init          # bootstrap venv + install pre-commit hooks (venv + precommit)
make venv          # run bin/venv.sh to bootstrap poetry venv
make precommit     # install pre-commit + commit-msg hooks
make lint          # run all pre-commit hooks across the repo (mirrors CI)
make update_venv   # poetry update
```

The root repo has its **own** pre-commit (`/.pre-commit-config.yaml`) that mirrors
`.github/workflows/scaffold_checks.yml`: the shared checks live in `bin/ci/*.sh`
(`check_spelling.sh`, `check_shell.sh`, `check_docs_build.sh`, `validate_meta.sh`,
`check_version_sync.sh`, `check_codespell_sync.sh`, `check_actions.sh`) and **both** the
workflow and the hook call them — one home per check, zero drift. This is distinct from the
scaffolded-project pre-commit shipped in `templates/python-common/`.

Two of those exist because a defect can only be seen from *this* side of the copy:

- `check_codespell_sync.sh` — the root `.codespellrc` and `templates/python-common/.codespellrc`
  must carry the same `ignore-words-list`. They drifted in **both** directions (30 words one
  way, 25 the other) and the stale copy was the **template**, so the cost landed only on
  generated projects, which re-learned each word one rejected commit at a time. ⚠️ Write every
  entry **lowercase**: codespell lowercases the found word before lookup, so a lowercase entry
  covers every casing while a capitalised one matches only itself.
- `check_actions.sh` — actionlint over this repo's workflows **and** the ones inside
  `templates/`. Template workflows never execute here, so nothing exercised them: the gate's
  first run found 8 real defects, including `actions/cache@v3` (a version GitHub no longer
  runs) in three tiers. Resolves gracefully when actionlint is absent; CI sets
  `LINT_ACTIONS_REQUIRED=1`, because a skip in CI is a gate reporting its own blindness as OK.
  It also runs `check_job_timeouts` over the same discovered set — every job with `runs-on:`
  must carry `timeout-minutes:`. That check needs no external tool, so it deliberately runs
  **before** the actionlint resolve and never inherits its graceful skip. GitHub's default
  bound is 6 hours, and an unbounded job that hangs reports `cancelled` — indistinguishable
  from a human pressing cancel (measured twice in two days, #192).

The **cyclomatic-complexity gate** follows the same one-implementation rule:
`templates/python-common/bin/check_complexity.sh`, run over this repo via `--root .`
(pre-commit hook `check-complexity`, the `complexity` CI job) and over itself inside every
generated project. Its ceiling **differs by tree** — 1 for `tests/`, 2 for `src/`, 8 for
`bin/` — because the argument differs: a test with a branch tests two paths and the green
never says which ran, while the gates in `bin/` are parsing tools by nature (at 2 they were
74% violating, a number nobody pays and therefore a gate nobody keeps). It does **not**
reimplement mccabe; ruff already ships it as `C901`, and a hand-rolled counter that treats
`assert`/`with` as decision points reports 85% of `tests/` violating where the real figure is
8%. ⚠️ BlueprintX's own tree has no Python under `src/` or `tests/` (its `tests/` holds bash suites), so on this side it checks `bin/`
only — it travels with the template it polices rather than earning its keep from what it
finds here.

The **function-length gate** is wired on both sides but has only ONE implementation:
`templates/python-common/bin/check_function_length.py`, which BlueprintX runs over its own
tree via `--root .` (pre-commit hook `function-length`, the `function-length` CI job,
`make check_function_length` here; `poe check_function_length` in a generated project) and which every generated
project runs on itself. A second copy was the obvious shape and is exactly what
`check_codespell_sync.sh` exists to police, so there is not one.

The **direct-dependency gate** (`templates/python-common/bin/lint_deps.sh`, deptry) is the one
that deliberately does **not** run on this side. It needs an installed environment to map a
module back to its distribution, and BlueprintX has no `src/` and no runtime dependencies — so
here it would have nothing to read and would report success for having checked nothing, the
exact failure the gate family exists to prevent. Its verification is
`bin/ci/scaffold_lint_test.sh`, which runs it inside a real generated project. ⚠️ Its config is
per-tier in each `pyproject.toml` and **cannot** be single-sourced into a shared `deptry.toml`:
`--config <file>` re-points deptry at that file as the *manifest* as well, so it stops reading
the tier's dependency table. That is the one-implementation rule losing to a measured
constraint, which is why the reason is in `CONTRIBUTING.md` and `docs/decision-records.md` rather
than remembered. The manifests carry no comment about it: an explanation belongs in `docs/`,
`README.md` or `CONTRIBUTING.md`, and nothing is left at the code site, because the comment gate
(`check_comment_budget.py`) is zero-tolerance outside its allowlist (blueprintx#304).

The **review-thread gate** follows the same rule, reached from the other direction: it *did* have
two 543-line copies, and `.github/workflows/review_threads.yml` now runs the shared
`templates/common/bin/check_review_threads.py` directly. It needs no `--root` — unlike the
filesystem gates it takes its subject from `GITHUB_REPOSITORY`/`PR_NUMBER` and reads
`.review-bots.yaml` from `Path.cwd()`, so invoking the shared copy from the repo root already
audits *this* repo's roster. There is deliberately no third copy of the roster either: the one in
`templates/python-common/` is the shipped Python template, the one at the root is this repo's own
data. ⚠️ **The script lives in `templates/common/`, not `templates/python-common/`, on purpose
(blueprintx#175)** — it is the one surface both the Python and TypeScript template families
already copy from, and every `bin/scaffold/python_*.sh` / `ts_*.sh` script copies it into the
generated project's own `bin/` at scaffold time. An earlier `ts-*` revision fetched it over the
network from BlueprintX at CI run time instead; rejected on review as unpinned remote code
executed on a runner holding `GITHUB_TOKEN` — the same hazard the actionlint SHA-256 check below
exists to prevent, applied to a security-relevant gate whose silent corruption (always exit 0)
would be invisible.

`bin/ci/scaffold_lint_test.sh <tier>` is the real verification for template work — it scaffolds
a project and runs **that project's** `make lint`, `make unit_tests` and `make integration_tests`.
Checking at the template root is a false green: the generated project pins different linter
versions. The integration suite matters specifically because it is the only place a `bin/*.sh`
seam is actually executed.

**Run all six Python tiers with `make verify_tiers`** (`bin/ci/scaffold_lint_test_all.sh`; `JOBS=1` to
serialise while debugging). It fans the tiers out in parallel — measured 477s of work in 103s wall
clock — and CI needs none of it, because `tests.yml` already runs one job per tier.

⚠️ **Each worker gets its OWN COPY of `templates/` + `bin/`, and that is load-bearing rather than
tidy.** "The tiers are independent" is the obvious assumption and it is false: `scaffold_lint_test.sh`
seeds cache fixtures before scaffolding (#205) and deletes them in an EXIT trap, and **six of its
eight fixtures live in the shared `templates/python-common/` tree**. Sharing one working tree means
the first tier to finish deletes fixtures the others are still using — an intermittent failure
*misattributed to an innocent tier*, which is worse than the slow loop it replaces. The copy costs
~9 MB (the repo's bulk is `.venv`, not tracked content).

⚠️ **The runner disables Poetry's keyring** (`PYTHON_KEYRING_BACKEND=…null.Keyring`). Measured on
the first parallel run: 1 of 5 tiers died inside `poetry install` with *"Message recipient
disconnected from message bus without replying"* while the same five passed sequentially — several
Poetry keyring probes against one DBus session bus. The failure lands on whichever worker loses the
race, so it reads as a flaky tier rather than as a job-count artefact. It is set in the parallel
runner and **not** in `scaffold_lint_test.sh`, because that harness also runs as one job per tier in
CI where there is no contention.

The **Makefile ↔ tasks.sh ↔ help.sh pairing** is enforced by `bin/check_makefile_pairing.sh`
(pre-commit hook `makefile-pairing`, the `makefile-pairing` CI job), not by prose (#241).
Every user-facing `Makefile` target must have a matching `case` branch in `tasks.sh` — the
non-`make` entry point — **and** be listed in `bin/help.sh`'s usage text; a target satisfying
only two of the three legs is exactly the drift this rule exists to prevent (`update_licenses`
was a real, working `Makefile` target missing from `help.sh` until this gate found and fixed
it — undetected by prose, and found only by accident before). "Paired" means name-equality
(with `-`/`_` normalised, since `tasks.sh`'s deprecated `dev-clean`/`dry-run` aliases still
have to match their `dev_clean`/`dry_run` canonical spelling in its `case` pattern) — a target
preceded by a `# pairing:internal` comment line is exempt, for a `.PHONY` helper that composes
other targets but was never meant to be user-facing on its own (used by the `mkdocs_server`
deprecated alias below).

**Multi-word Makefile targets use underscore, never hyphen** (blueprintx#365, measured
2026-08-30: 4 underscore vs 2 hyphen among the 6 multi-word targets that existed then).
Underscore is the only spelling `tasks.sh` can mirror — a bash function name cannot contain
`-` — so hyphen was never a real second option, only an undecided default. `mkdocs_server` →
`mkdocs_serve` (also a noun→verb fix: every sibling target is a verb phrase), `dev-clean` →
`dev_clean`, `dry-run` → `dry_run`. Each old spelling stays as a deprecated `Makefile` alias
(a dependency-only target, no recipe of its own) for one tagged release rather than breaking
it silently; `dev-clean`/`dry-run` need no separate `tasks.sh`/`help.sh` entry since the gate's
`-`/`_` normalisation already treats them as their `_` twin, while `mkdocs_server` is a real
name change so it carries its own `# pairing:internal` marker instead and is no longer listed
in `make help`.

This pair is **root-repo-only**: unlike the rest of the gate family, `Makefile` and
`tasks.sh` exist only at BlueprintX's own root, never in `templates/` and never in a generated
project (`poe_tasks.toml` replaced them there since #236) — so the script lives at
`bin/check_makefile_pairing.sh`, not `templates/python-common/bin/`, and never ships as part
of a scaffold.

The **template workflow-name gate** (`bin/ci/check_workflow_names.sh`, pre-commit hook and CI job
`workflow-names`) fails a `templates/**/.github/workflows/` file that is not kebab-case `.yml`, bar
the two exempt PyPI files; rationale and counts in `CONTRIBUTING.md` (#947).

The **PR file-count ceiling** (`bin/ci/check_pr_file_count.py`, pre-commit hook
`pr-file-count`, the `pr-file-count` CI job) fails a branch above **90 cumulative changed
files** — 10 below the vendor cap where CodeRabbit hard-refuses to review at all
(`Review skipped: N files exceed the limit of 100`), a state a PR can never merge out of.
Calibrated over the 100 most recent PRs: **1 violation** (#424, 241 files), and the largest
legitimate PR in that set is #532 at 59 files — a ceiling with headroom on both sides, not a
number chosen to match a specific diff. Root-repo-only, like `check_makefile_pairing.sh`
above: it is BlueprintX's own reviewer-capacity limit, not something a generated project
inherits. No escape hatch — every real violation measured so far had an honest seam to split
at, so one has not yet been needed (blueprintx#551). While a merge is in progress
(`MERGE_HEAD` exists) the base is `git merge-base origin/<branch> HEAD MERGE_HEAD`, so the
incoming side's files are not charged to the branch (measured: 186 reported vs 69 real).

The **hosted-reviewer config guard** (`bin/ci/check_review_config_shipped.sh`, pre-commit hook
`review-config-shipped`, the `review-config-shipped` CI job) fails when any skeleton found by
`templates/*/skeleton.meta` does not ship a path listed in `templates/common/review-config.manifest`.
`--static` checks the copy lists, `--generated` scaffolds every skeleton and is the real oracle.
The manifest file itself is the list (per-skeleton `.greptile/rules.md` and `files.json` are not listable). `--static` is a text parser: a loop copy, or `cp -r dir` after `mkdir -p` of the same path, is a documented limit, as are `cp -t`, a prose line containing `cp`, a whole-root copy to anything but `project_path` (or one written without `/.`), and a single-source copy into a bare directory. Each change that ships a reviewer config file (#737, #739) adds its path to the manifest in the same PR; see
`docs/faq.md`. Root-repo-only, like `check_makefile_pairing.sh`. ⚠️ The manifest needs the
`!templates/common/review-config.manifest` line in `.gitignore`, because `*.manifest` is ignored.

The **generated-references gate** (`bin/ci/check_generated_references.sh --generated`, CI job `generated-references`) scaffolds every skeleton and fails when a `mkdocs.yml` nav page, or a `bin/` script named by `poe_tasks.toml`, the pre-commit config, `package.json`, `.vscode/tasks.json`, a `Makefile`, `make/*.mk`, a workflow or a composite action, is missing from the generated tree. A project with nothing to check fails rather than passing. It scaffolds with default answers only, so workflows and actions that exist only with a GitHub remote, and locale variants, are not scanned (blueprintx#1094).

The **review-bot prompt gate** (`bin/ci/check_review_bot_prompt_sync.sh`, hook and CI job `review-bot-prompt-sync`) reads both template rosters through `check_review_threads.py`'s own loaders and fails when a `posts: threads` login or a comment-marker poster has no display name in the scaffolder's review-bot prompt, when a name in its `dict_names` matches no roster login, or when `docs/faq.md` stops quoting the prompt; should-fail witness `tests/test_check_review_bot_prompt_sync.sh`. Root-repo-only.

The **dependabot guard** (`bin/ci/check_dependabot_shipped.sh --static`, hook and CI job `dependabot-shipped`) fails when a skeleton stops copying a `dependabot.yml` with a `cooldown`; there is no `--generated` mode because default answers scaffold offline. See `docs/dependabot-config.md`.

The **README structure gate** follows the one-implementation rule too:
`templates/common/bin/check_readme_structure.sh` (slug-marked sections, per-archetype extras,
plain-text headings, Authors with GitHub and LinkedIn links, and `--require-footer` for READMEs that must end in a footer), built on the heading parser
`templates/common/bin/lib/md_structure.sh` that `bin/ci/check_pr_template.sh` also sources.
`bin/ci/check_readme_structure.sh` runs it over the root README and, with `--template`, every
template README; `--generated` scaffolds every skeleton and runs the copy each generated project
ships. Each `skeleton.meta` carries an optional `readme_archetype=` that `validate_meta.sh`
enforces, and `bin/lib/scaffold_readme.sh` renders the README (archetype blocks, `LINKEDIN_URL`
resolution) for all 11 scaffolds. Rules and rationale: `docs/readme-layout.md`.

The **TypeScript doc-commands gate** (`templates/ts-common/bin/check_doc_commands.sh`, blueprintx#1079)
fails a generated project whose `README.md`, `CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md` or `docs/**/*.md`
cites an `npm run <x>` that `package.json` does not define. Both `ts_*.sh` scaffolds copy it, and
`bin/ci/scaffold_ts_test.sh` runs `npm run lint:docs` inside a real generated project, which is the
oracle; `tests/test_ts_doc_commands_gate.sh` is the should-fail witness. It has no Python twin yet.

### Releasing / version bump
**The version is the git tag — there is no hand-bump.** Cut a release from the **`Release`
GitHub Action** (`release.yml`, `workflow_dispatch` → `version` field): the `tag` job pushes
`vX.Y.Z` and the package-manager jobs stamp that version into each artifact. You enter the version
**once**, in the Action's field — no `make bump_version`, no commit to `main`. The field is
validated before the tag is pushed: `MAJOR.MINOR.PATCH`, optionally followed by `-<prerelease>`
(e.g. `0.2.0`, `0.2.0-rc.1`) — a rejected value is retyped, never a tag that has to be deleted.

`blueprintx --version` resolves the version at runtime (mirrors how a Python wheel gets its version
from the tag, one layer down):
- **From a git checkout** → `git describe --tags` (a clone always reports the latest tag; nothing
  to bump).
- **From a packaged install** (Homebrew/Chocolatey/apt) or **`make install`** → no `.git`, so
  it reads the `BLUEPRINTX_VERSION` literal that the install path **stamps from the tag** (the
  `install` recipe seds it; each `release_*.yml` stamps it into its artifact).

In-repo, both `pyproject.toml` (`version = "0.0.0"`, docs-only) and `BLUEPRINTX_VERSION` stay at the
`"0.0.0"` stub — `bin/ci/check_version_sync.sh` enforces this and rejects an accidental hand-bump.
Do not edit either by hand.

### Generated project commands (inside a scaffolded project)
Once a project is created the template Makefile provides:
```bash
make init_venv     # bootstrap poetry venv
make vscode_init   # install VS Code extensions + keybindings
make export_deps   # export locked deps to requirements-lock.txt (pip-only hosts)
make export_context # flatten the repo into repo_context.txt for pasting into a web-UI LLM
poetry run pytest tests/unit/
poetry run pytest tests/integration/
```

## Repo architecture

```
BlueprintX/
├── Makefile                        # top-level entry points
├── tasks.sh                        # same targets for non-make usage
├── bin/
│   ├── blueprintx.sh               # interactive menu + mode parsing (--dev, --dry-run, --clean)
│   ├── preview.sh                  # skeleton structure previews
│   ├── help.sh                     # usage tips
│   ├── venv.sh                     # venv bootstrap for this repo
│   └── scaffold/
│       ├── python_ddd_service.sh      # DDD native-DB scaffold logic
│       ├── python_ddd_service_orm.sh  # DDD SQLAlchemy ORM scaffold logic
│       ├── python_api_service.sh      # API service (FastAPI) native-DB scaffold logic
│       ├── python_mvc_service.sh      # MVC native-DB scaffold logic
│       ├── python_mvc_service_orm.sh  # MVC SQLAlchemy ORM scaffold logic
│       ├── python_lib_minimal.sh      # lib-minimal scaffold logic
│       ├── ts_react_app.sh            # React SPA (Webpack) scaffold logic
│       ├── ts_react_capability.sh     # helper: add a capability to an existing React SPA
│       ├── ts_lib.sh                  # publishable TS library scaffold logic
│       ├── etcher_chromeos.sh         # ChromeOS Flex / FydeOS pendrive flasher CLI scaffold logic
│       └── ventoy_usb.sh              # Ventoy drive builder scaffold logic
├── templates/
│   ├── common/                     # language-agnostic assets copied into EVERY skeleton
│   │                               #   (CODEOWNERS, PR template, bin/ git-diff scripts + export_repo_content.sh + lib/common.sh, make/git_diff.mk)
│   ├── python-common/              # shared assets copied into ALL Python skeletons
│   ├── ts-common/                  # shared assets copied into ALL TypeScript skeletons
│   ├── api-service-native-db/      # Hexagonal API service (FastAPI transport) with native DB drivers
│   │   └── skeleton.meta
│   ├── ddd-service-native-db/      # DDD skeleton with native DB drivers
│   │   └── skeleton.meta           # discovery descriptor (language, display_name, scaffold)
│   ├── ddd-service-orm-db/         # DDD skeleton with SQLAlchemy ORM
│   │   └── skeleton.meta
│   ├── mvc-service-native-db/      # layered MVC skeleton with native DB drivers
│   │   └── skeleton.meta
│   ├── mvc-service-orm-db/         # layered MVC skeleton with SQLAlchemy ORM
│   │   └── skeleton.meta
│   ├── lib-minimal/                # minimal library skeleton
│   │   └── skeleton.meta
│   ├── react-spa-webpack/          # React 19 + TypeScript + Webpack 5 SPA skeleton
│   │   └── skeleton.meta
│   ├── ts-lib/                     # publishable TypeScript library skeleton
│   │   └── skeleton.meta
│   ├── bash-cli/                   # standalone Bash CLI, git-tag versioned, bats + shellcheck
│   │   └── skeleton.meta
│   ├── ventoy-usb/                 # Ventoy drive builder: manifest-driven latest ISOs, verified, ventoy.json
│   ├── etcher-chromeos/            # Bash CLI that flashes ChromeOS Flex or FydeOS to a USB pendrive
│   │   └── skeleton.meta
│   └── licenses/                   # license text files (MIT, Apache-2.0, GPL-3.0, …)
├── docs/                           # MkDocs source pages
└── mkdocs.yml
```

## Discovery system

`bin/blueprintx.sh` builds the language and skeleton menus at runtime by scanning every `templates/*/skeleton.meta` file. A `skeleton.meta` is a shell-sourceable KEY=VALUE file with five required fields plus the optional `readme_archetype`:

```
language=<python|typescript|…>
display_name=<Human-readable name shown in the menu>
description=<One-line description shown in previews>
scaffold=<relative path from repo root, e.g. bin/scaffold/ts_react_app.sh>
readme_archetype=<optional: library|cli|spa|service|usb-tool>
ships_docs=<true|false: whether the generated project ships a documentation site>
```

- `prompt_language` de-duplicates `language=` values across all discovered metas.
- `prompt_skeleton` shows only skeletons whose `language=` matches the user's choice.
- `create_project` reads `scaffold=` from the matched meta and delegates to that script.
- Directories without `skeleton.meta` (`common`, `python-common`, `ts-common`, `licenses`) are ignored.

To add a new skeleton: create its directory under `templates/`, add a `skeleton.meta`, write a scaffold script under `bin/scaffold/`, and the menu updates automatically — no changes to `blueprintx.sh` required.

## How scaffolding works

**Eleven skeletons ship today** — six Python (`ddd-service-native-db`, `ddd-service-orm-db`,
`api-service-native-db`, `mvc-service-native-db`, `mvc-service-orm-db`, `lib-minimal`), two TypeScript
(`react-spa-webpack`, `ts-lib`) and three Bash (`bash-cli`, `etcher-chromeos`, `ventoy-usb`), one `skeleton.meta` each (see "Repo architecture" above and
"Discovery system" below). `bin/ci/validate_meta.sh` enforces that every one of these
directory names is also named here — this count is a should-fail witness in its own right:
add or remove a skeleton without updating it and the number goes stale before the paragraph
does (blueprintx#478).

### Python skeletons (`python_ddd_service.sh`, `python_ddd_service_orm.sh`, `python_api_service.sh`, `python_mvc_service.sh`, `python_mvc_service_orm.sh`, `python_lib_minimal.sh`)

1. `validate_inputs` — checks required args.
2. `resolve_github_username` — env var → `gh` CLI → interactive prompt.
3. `create_directory_structure` — `mkdir -p` for the target layout (hexagonal `chassis/`+`capabilities/` for DDD; flat `controller/model/view` for MVC).
4. `create_python_files` — copies the skeleton's `src/` into the project.
5. `copy_templates` — copies project-specific files (`.env`, README, etc.).
6. `copy_common_templates` — `envsubst` renders `pyproject.toml`, then copies everything from `templates/python-common/` (ruff.toml, pre-commit config, Makefile, CI workflow, etc.).
7. `prompt_git_remote_setup` — optionally initialises git, creates GitHub repo via `gh`, and applies branch protection.
8. `apply_offline_mode` — when the user **declines** a GitHub remote, GitHub-only assets are skipped and the offline git-diff workflow (`bin/git_diff_*.sh` + `make/git_diff.mk`) is copied from `templates/common/` instead.

### TypeScript skeletons (`ts_react_app.sh`, `ts_lib.sh`)

**`ts_react_app.sh`** (React SPA):

1. `validate_inputs` — checks required args.
2. `resolve_github_username` — env var → `gh` CLI → interactive prompt.
3. `create_directory_structure` — `mkdir -p` for the target layout.
4. `copy_skeleton_files` — copies `templates/react-spa-webpack/` verbatim, and seeds both `.env` (working copy, git-ignored) and `.env.example` (committed template) from the skeleton's `.env.example`.
5. `copy_common_templates` — `envsubst` renders `ts-common/package.json`; copies `.gitignore`, `.vscode/settings.json`, `CONTRIBUTING.md`, license file.
6. `prompt_git_remote_setup` — optionally initialises git, creates GitHub repo via `gh`, and applies branch protection.
7. `apply_offline_mode` — same offline git-diff fallback as the Python skeletons when no GitHub remote is connected.

`bin/scaffold/ts_react_capability.sh` is a standalone helper (not a skeleton): run it against an existing React SPA to scaffold a new `src/capabilities/<name>/` with its `domain/application/infrastructure/ui` layers wired in.

**`ts_lib.sh`** (publishable TS library — dual ESM + CJS + `.d.ts`, `tsc` only, no bundler):
mechanically the same shape (`validate_inputs` → `resolve_github_username` →
`create_directory_structure` → `copy_skeleton_files` → `copy_common_templates` →
`prompt_git_remote_setup` → `apply_offline_mode`), with two differences `ts_react_app.sh`
has no analogue for: `render_package_json`/`render_docusaurus_config` render `package.json`
and the skeleton's own Docusaurus docs site through Python's `json.dumps` rather than
`envsubst` — a description containing a quote or apostrophe would otherwise produce invalid
JSON (`package.json`) or break the single-quoted `tagline:` value (`docusaurus.config.js`);
and it ships its own `.github/workflows/{docs,docs-deploy,pack-smoke,release-npm}.yml` for
the docs site and npm publish flow, none of which `ts_react_app.sh` needs.

The `templates/python-common/` directory is the **single source of truth** for shared Python tooling. The `templates/ts-common/` directory is the **single source of truth** for shared TypeScript tooling, and `templates/common/` for language-agnostic assets (CODEOWNERS, PR template, offline git-diff workflow). Changes to any of them propagate to all relevant skeletons on the next scaffold run.

## Template Python conventions (must be respected in all template files)

- **Ruff** is the linter/formatter. Config lives in `templates/python-common/ruff.toml`: line-length 99, 4-space indent, double quotes, NumPy docstrings.
- **Pre-commit hooks** (`.pre-commit-config.yaml`): ruff, pydocstyle (DAR/D412/D417), codespell, commitizen, gitlint, hadolint, unit + integration tests, coverage badge.
- **Tests**: every skeleton runs `pytest` (`make unit_tests` → `poetry run pytest tests/unit/`; `pytest.ini` is shipped from `templates/python-common/` to all tiers). Tests are pytest-style — plain functions with fixtures (`conftest.py`, `capsys`, `monkeypatch`, `pytest_mock`) — not `unittest.TestCase`. Write new tests as pytest functions regardless of tier.
- **One class per file**. Ports (ABCs) in `domain/ports.py`, ORM/DB implementations in `infrastructure/`, orchestration in `application/use_cases.py`. Never mix layers in one file.
- **Explicit column typing on load** — every DataFrame or SQL-to-memory load must declare its column types via a dtype dict passed to `apply_dtypes` (`templates/python-common/src/utils/dtypes.py`), never relying on pandas' inference. `apply_dtypes` also accepts optional `list_date_cols` / `list_datetime_cols`. This applies across every layout (capabilities/model/view).
- **Brazilian identifiers** — CNPJ/CPF formatting goes through `templates/python-common/src/utils/br_identifiers.py` (`mask_*`, `unmask_*`, `is_valid_*`), a thin re-export of the `purepii-br` runtime dependency; the logic (alphanumeric 2026 CNPJ included) lives in that package, not here.
- `pyproject.toml` in templates uses `${VARIABLE}` placeholders — these are resolved via `envsubst` at scaffold time; do not replace them with literal values.
- **Type-prefix naming** — every variable name starts with a type prefix to make the type visible without inspecting annotations. Never use bare names or underscore prefixes.

  | Prefix | Type | Prefix | Type |
  |--------|------|--------|------|
  | `cls_` | class instance | `list_` | `list` |
  | `float_` | `float` | `tuple_` | `tuple` |
  | `decimal_` | `Decimal` | `dict_` | `dict` (parsed) |
  | `int_` | `int` | `json_` | raw JSON string |
  | `str_` | `str` | `df_` | `pd.DataFrame` |
  | `bool_` | `bool` (or `is_`/`has_`/`can_`) | `series_` | `pd.Series` |
  | `dt_` | `datetime`/`date` | `arr_` | `np.ndarray` |
  | `path_` | `pathlib.Path` | `bytes_` | `bytes` |
  | `fn_` | `Callable` (standalone vars only — not class methods/attrs) | `re_` | `re.Pattern` |
  | `set_` | `set`/`frozenset` | | |

## Hexagonal / DDD layer boundaries (ddd-service skeletons)

| Layer | Location | Allowed dependencies |
|-------|----------|----------------------|
| Domain | `capabilities/<feature>/domain/` | Nothing (pure Python, no I/O) |
| Application | `capabilities/<feature>/application/` | Domain only |
| Infrastructure | `capabilities/<feature>/infrastructure/` | Domain ports + external libs |
| Chassis | `src/chassis/` | Cross-cutting providers (db, db_schema, db_wschema, …) |

`chassis/db/domain/ports.py` defines `DatabaseHandler` (ABC) — all DB handlers extend it and implement `create / read / update / delete / backup / close`. SQL backends live in `chassis/db_schema/`, schema-less backends (JSON, CSV, joblib) in `chassis/db_wschema/`.

## Cross-language quality parity

Every quality decision applies to **all** scaffolded languages (Python and TypeScript/JS today),
unless that language's own community standard says otherwise — the community standard (PEP-8/
PEP-257, ECMAScript) then outranks the house rule. Parity is by **prohibited construct, never by
number**: `complexity: 2` in ESLint is stricter than `max-complexity = 2` in ruff because ESLint
counts `&&`/`||` and mccabe doesn't (blueprintx#425), and PEP-8 requires a space around `=` with a
type annotation but forbids one without — a single "uniform" rule would be wrong on both sides.

These decisions live in `CONTRIBUTING.md` / `README.md` / `docs/`, never as a code comment
(QA-suppression comments — `noqa`, `complexity-ok`, `type: ignore`, `codespell:ignore` — are
exempt, blueprintx#303). Not a gate: "was this applied to both language families?" isn't
machine-decidable, so it stays a review question. Full precedence order, the worked examples, and
the dated Python-vs-TS gate-parity table live in `CONTRIBUTING.md` → "Cross-Language Quality
Parity" — re-measure that table before trusting it, and update its date when you do.

## File naming conventions

Output files (exports, backups, model artifacts, reports):

```
name-like-this_YYYYMMDD_HHMMSS.<ext>
```

- Name part: kebab-case (dashes, no underscores)
- Separator before timestamp: single `_`
- Timestamp: `YYYYMMDD_HHMMSS` (uppercase, sortable)
- Extension: lowercase

Exception for joblib binary artifacts with integrity checking: `name-like-this_YYYYMMDD_HHMMSS_{sha256_prefix8}.joblib` — the SHA256 suffix is added for security purposes only.

## Branch and commit conventions

From `CONTRIBUTING.md`:
- Branch names: `feat/<name>`, `fix/<desc>`, `docs/<desc>`, `refactor/<desc>`, `chore/<desc>`, `hotfix/<desc>`, `release/<version>`
- Commits: Conventional Commits — `feat(scope): message`, `fix(scope): message`, etc.
- Direct commits to `main` are blocked by pre-commit (`no-commit-to-branch`).

## Backlog discipline (persist progress to `.specs/`)

Any multi-step effort here (a backport wave, a multi-PR feature) MUST be tracked in a
file created the moment the plan is approved and updated after every slice (tick done
items, add new to-dos, remove superseded ones). This is **not optional and not replaced
by a session task tool** (TaskCreate/TodoWrite are session-local; the tracker is the
in-repo, team-reviewable, cross-session record). At the start of work, **re-read the
existing tracker** and keep it current.

**Where it goes — `.specs/`, never `docs/`.** `docs/` is solely for published
documentation, so the old `docs/backlog/` home contradicted that boundary outright, and
`mkdocs.yml`'s `exclude_docs` hid 45 tracked files from the site rather than resolving
it — the exclusion *was* the violation's camouflage (blueprintx#575).

- **The effort maps to one feature** → `.specs/features/<feature-name>/tasks.md`, beside
  the `design.md` / `plan.md` that `s:brainstorming` and `s:writing-plans` already land
  there. Per-feature, **not one global file**: a single tracker is a merge-conflict magnet
  the moment two subagents touch it, and this repo routinely runs five at once. It also
  gives the file a natural end — the feature ships, the file stays as the record.
- **It maps to no single feature** (a backport wave, a cross-cutting audit) →
  `.specs/backlog/<kebab-topic>_YYYYMMDD_HHMMSS.md`. The filename timestamp is set at
  creation and never renamed.

**Status markers:** `[ ]` to-do, `[~] <branch>` doing, `[x]` done. ⚠️ `[~]` carries the
**branch**, not an agent id — agent ids die with the session, and "doing" without "by
whom" re-creates the collision the tracker exists to expose. ⚠️ A marker is a claim,
never evidence: an `[x]` with no merged PR behind it is blueprintx#509's failure (merged
with an empty `closingIssuesReferences`, so #355 never closed) in a cheaper file.

**Do NOT delete a tracker once every box is `[x]`** — keep it as a permanent,
team-reviewable record of what was done and why. When complete, tick the last box and add
a short "Completed — kept as a record" note instead of removing the file. `.specs/` is
outside the MkDocs source tree entirely, so nothing has to be excluded to keep it
unpublished. `bin/ci/check_specs_structure.sh` enforces the layout, here via `--root .` and in every
Python scaffold as a copy of that same file. (Lesson:
persist-todo-in-docs-backlog, written when trackers lived in `docs/backlog/`; they moved
in blueprintx#575.)

## Prose language: en-US everywhere in this repo

This repository's own prose — `CLAUDE.md`, `CONTRIBUTING.md`, `docs/`, `.specs/`,
commit messages, comments, PR descriptions — is en-US, no exceptions. This is scoped to
**BlueprintX itself**. It does not extend to a project BlueprintX scaffolds, which may
legitimately be bilingual — see `templates/python-common/CLAUDE.md`'s description of
`bin/check_comment_language.py`, whose locale-agnostic design is a feature for a *generated*
project, not a statement about this one (blueprintx#194).
