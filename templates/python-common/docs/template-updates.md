# Template updates

A scaffold is a one-shot copy. A fix that lands in `templates/` afterwards reaches only
projects generated after it. `poe template_drift` is the reporter that closes that gap
(blueprintx#872).

## What it compares

For a project stamped with `tier` and `blueprintx_commit` in `.blueprintx-provenance.yaml`,
three versions of every template-managed file exist:

| Name | Where it comes from |
|---|---|
| base | the template file at the stamped `blueprintx_commit` |
| theirs | the template file in the BlueprintX checkout now |
| ours | the project's file |

The set of template-managed files is never listed by hand. Each tier's scaffold entry (the
`scaffold=` script of its `skeleton.meta`) answers `--list-copies` by dry-running its own copy
steps and printing one `COPY` or `RM` line per copy, so the tier's shared tests, utilities and
example code are compared along with the common step. A checkout or stamped commit whose entry
cannot answer falls back to `bin/lib/scaffold_python_templates.sh`, which lists the common step
only. An offline project (`bin/git_diff_export.sh` present, no `.github`) also gets the
offline-mode copies, such as `poe_tasks.offline.toml`.

Some scaffolds rewrite an import after copying (the MVC tiers turn `chassis.typing` into
`utils.typing`; lib-minimal turns `utils.x` into `<package>._internal.utils.x`). The dry run
prints each rewrite as a `SED` line, and base and theirs get the same rewrite before they are
compared. Both sides use the current scaffold's rule, so a change of the rule alone is not
seen.

The tier in the stamp must be a directory of `templates/` and the `scaffold=` script must be
inside `bin/scaffold/`; otherwise the run prints `SKIPPED`. The dry run stubs `cp`, `rm`, `mkdir`, `touch`, `chmod`,
`envsubst` and `print_status` through `scaffold_dry_run` in `bin/lib/scaffold_provenance.sh`,
so the output cannot disagree with what the scaffold does.

The dry run takes `--roster true|false` to match the project's review-bot roster choice, and
clears `GITGUARDIAN_API_KEY` so the output never depends on the caller's environment. Files that
are rendered rather than copied (`README.md`, `pyproject.toml`) do not appear. BlueprintX's own CI
scaffolds every tier for real and fails when `--list-copies` and the generated tree disagree.

## What it reports

- Missing: the template ships a path the project does not have.
- Template changed since scaffold: ours equals base and theirs differs.
- Both changed: ours and theirs both differ from base and from each other.

The report still names files you deleted on purpose (it is a report and exits 0);
`poe template_update` leaves them alone.

A file the project edited while the template stood still is not drift. Files a scaffold
renders through `envsubst` (`pyproject.toml`, `LICENSE`, `README.md`, `SECURITY.md`) are not
verbatim copies, so they are outside the comparison, as are files copied from `bin/ci/`.
`poe template_update` names the ones that changed (see "Files that are not compared"), except
`LICENSE`: the license texts live in `templates/licenses/`, which it does not read.
Copies guarded by an answer given at scaffold time (the review-bot roster) are listed exactly
when the dry run is given the matching value, read back from the stamp. Other guarded copies
(a GitGuardian key, publish targets) are not policed yet, and the dry run ignores the
caller's `GITGUARDIAN_API_KEY` so the verdict never depends on the environment. A file absent
at the stamped commit that the project wrote itself is reported as both changed, unless its
content already equals the current template, in which case it is the same.

## Files the template removed

A third class covers the opposite direction: a file the template shipped at the stamped
commit, no longer ships now, and the project still has. Today it is invisible, because every
other class starts from the current copy list. A project scaffolded before a removal keeps the
orphan (`Makefile`, `tasks.sh`, `docs/api.md`) and nothing says so. Each is reported as
`removed` or `replaced by <successor>`:

```text
🗑️ removed: docs/api.md
🔁 replaced by poe_tasks.toml: Makefile
```

The stamped copy list is computed with the same `--list-copies` dry run, run against the
stamped commit: `git archive` exports that commit's `bin/` and `templates/` to a temporary
directory and its own scaffold entry answers there. A path in that list and not in the current
one, present in the project, is removed. A successor is named from two sources only:

- **A git rename.** `git diff -M` between the stamped commit and the checkout maps the old
  template source to its new path, and the successor is every project path the current copy
  list delivers from it.
- **An explicit rule table.** A rewrite is not a rename, so git cannot say that `Makefile`
  and `tasks.sh` became `poe_tasks.toml`, or `make/library.mk` became
  `poe_tasks.library.toml`. `_SUCCESSOR_RULES` in `bin/check_template_drift.py` lists these
  pairs. A rule applies only when its successor is in the current copy list, so a table entry
  can never name a file the template does not ship.

With neither, the file is plain `removed`. A guessed successor would be worse than none.

When the stamped commit cannot list its copies (it predates `--list-copies`, or the export
fails) the section prints `SKIPPED removed-file check` and says why, like the content section.
Nothing is reported as removed from a comparison that did not run.

`poe template_update` prints the same lines, in the dry run and in `--apply`, and never deletes
or moves one: removing a project file stays a human decision. The `blueprintx_commit` stamp still moves when the
other files applied cleanly, because an orphan is not a conflict. Orphans are measured from
`scaffold_commit`, which `--apply` never moves, so they stay listed until you delete them. A stamp
written before that field existed falls back to `blueprintx_commit`.

## Why it self-skips

Without a BlueprintX checkout, a stamp, or a usable `blueprintx_commit` (absent, `unknown`, or
not in the checkout's history), the content section prints `SKIPPED content drift` and says why.
It never prints a clean verdict for a comparison that did not run. The command always exits 0.

## Applying updates: `poe template_update`

`poe template_update` reads the same base, ours and theirs data and acts on it. It is a dry run
unless `--apply` is passed. The checkout comes from `--blueprintx-root` or
`BLUEPRINTX_TEMPLATE_ROOT`, as for the reporter, and the reporter's resolution of the managed
paths is reused rather than repeated (`managed_sources` in `bin/check_template_drift.py`).

| Project file | Action |
|---|---|
| missing, and never delivered | add it, with the template's file mode |
| missing, and delivered | not added back: you deleted it |
| equal to base | fast-forward to theirs |
| equal to theirs, or theirs equal to base | nothing to do |
| edited locally and the template moved too | `git merge-file` base, ours, theirs |

"Delivered" means the scaffold lists it at `scaffold_commit` or at the current
`blueprintx_commit`, with the review-bot roster off. A `.github/` file never counts as
delivered, because an offline project may have gone online since, so a deleted one is added
back. When neither can be listed, missing files are added and a `NOTE` line says
that deletions could not be determined.

A clean merge is written as is. A conflict is written with `<<<<<<< ours`, `=======` and
`>>>>>>> template` markers and listed in the output. A file git cannot merge (binary content)
is listed as unmergeable and left untouched. A local edit is never overwritten silently, and a
file whose base is unknown (added to the template after the stamped commit) merges against an
empty base, so a differing local copy surfaces as a conflict.

### Files that are not compared

A template file that changed since `blueprintx_commit`, has a copy in the project and is not
compared is listed in the dry run and in `--apply`:

```text
🔍 not compared: bin/check_specs_structure.sh (template: bin/ci/check_specs_structure.sh)
🚫 deleted in the project, not added back: src/view/example.py (template: ...)
```

These are rendered files (`README.md`, `pyproject.toml`), copies from `bin/ci/`, the ruff tier
overlay appended to `ruff.toml`, and code from an opt-in answer given at scaffold time. Copies
named by no scaffold line are found by file name, so treat the list as a prompt to look, not as
proof. These lines do not hold the stamp back, unlike a conflict or an unnamed package: the
update has no way to apply them, so the stamp could never move again. Compare each one before
you commit, with the `git diff` command the output prints, because the next update measures
from the new stamp.

An update run by an older script may have moved the stamp past files it skipped. To compare
them again, set `blueprintx_commit` in `.blueprintx-provenance.yaml` back to the value of
`scaffold_commit` and run the update: files already at the current text are left alone.

`--apply` first runs `git switch -c chore/template-update-<short-sha>`, where the short sha is
the checkout's HEAD. It never writes to the branch you were on, and it stops before changing
anything when the branch cannot be created (not a git work tree, or the branch exists). It then
writes the files and leaves them uncommitted for review. `blueprintx_commit` in the stamp moves
to the checkout's HEAD only when every file applied cleanly; after a conflict the stamp is
unchanged and the command exits 1, so resolving the markers and running it again continues from
the same base.

Without a usable stamp, checkout or `blueprintx_commit` the command prints `SKIPPED update`
(or the reporter's `SKIPPED`) and exits 0 without touching the project.

### Retrying after a conflict

Run `poe template_update --apply` again while the update branch is still checked out. The
branch is reused, a file an earlier run wrote is never rewritten (your edits to it stay), a
file that is new to the plan is written, and a file counts as resolved once it holds no
`<<<<<<<` or `>>>>>>>` marker line. Only files the update wrote are checked. Only then does
`blueprintx_commit` move. A resumed run that finds every file it wrote back to its earlier
content prints a `WARNING`, because the stamp moves with nothing applied. An unmergeable file keeps blocking until it is dealt with by hand.

The files written are recorded per update branch inside the git directory, and a resumed run
is refused without that record. A run that stopped half way leaves a marker beside it and
cannot be resumed: commit everything on the update branch, rename it
(`git branch -m saved-update`), switch back to your own branch and run again. Without the
commit, `git switch` carries the half-written files to your branch. Only one `--apply` runs
at a time, held by an exclusive SQLite lock that ends with its process.

#### A branch with no record

A project whose updater predates the record gets the new script from its own first run, so the
second run finds no record and stops. Restart with the checkout's updater, which writes one:

1. Commit your work on the update branch and rename it: `git branch -m saved-update`.
2. Switch back to your own branch.
3. Run the checkout's updater:

    ```bash
    python -B <checkout>/templates/python-common/bin/template_update.py \
      --root . --blueprintx-root <checkout> --apply
    ```

4. Take your resolutions from `saved-update` (`git show saved-update:<file>`), then run
   `poe template_update --apply` again.

Files of the placeholder package in a project whose real package cannot be named are listed
as errors and block the stamp; `poe template_drift` then says that not every check ran.

### Renamed gate tests

When the template renames a gate test (`test_check_x.py` to `test_x_gate.py`), delete the old
file in the project. The update reports it but never deletes it, and until it is gone both
copies run. `check_gate_integrity.py` reads the deletion of a gate test as a weakened gate and
asks the owner for a `gate-change-ok` line.

`--apply` also refuses a BlueprintX checkout with uncommitted or untracked changes, because
theirs is read from the working tree while the stamped commit comes from history.

## Aligning an existing library

`poe template_update` brings template files into a project that already has its own code. For
a library that is how the template's generic payload arrives: the placeholder `main.py`, every
vendored `_internal/utils` module, and the runtime dependencies those modules import. Every PR
stays green, because the tests cover the utils and deptry sees their imports.

- Re-decide `zero_dependency` for the library rather than keep the generic answer: a library
  whose public modules need none of the vendored toolkit should not declare its dependencies.
- Before the first release after the alignment, run `python3 bin/check_template_residue.py`.
  It fails while `src/<pkg>/main.py` still holds the template's placeholder, and it lists the
  `_internal/utils` modules no public module reaches, with the third-party imports only they
  make. Delete each one with its tests and its dependencies, or allowlist it in
  `.unreachable-modules.txt` with the reason it is loaded dynamically.
- Only `_internal/utils` residue is gated; other unreachable `_internal` modules are left to
  the 1.0.0 unreachable gate.
- In a `lib-minimal` project, `release-pypi.yaml` and `release-test-pypi.yaml` both run the
  same script with `--strict` before the build, so a release, or a Test PyPI dry run, fails on
  any finding left, including an allowlist entry with no reason or one that matches no
  unreachable module. A fresh scaffold therefore cannot publish to Test PyPI until its
  placeholder and unwired utils are dealt with.
