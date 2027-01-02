# **Troubleshooting**

What broke in a generated project (issue #1457) and while wiring this site's brand assets and
reader routing (issue #250), the cause, and the change that closed it. Kept as a record — see
[Contributing](contributing.md) if a future change needs to add to it.

> **See also:** [FAQ](faq.md) · [Get Started](get-started.md).

---

## `poe` cannot find the working directory on a network share (fixed)

On Windows, every `poe` task of a generated project failed when the project sat on a network
share, even through a mapped drive letter (issue #1457):

```text
Error: Working directory \\server\share\server\share\...\project could not be found.
```

**Cause.** This is a `poethepoet` defect, present from 0.46.0 to at least 0.49.0. `poe` turns
the drive letter into the share path, then reads that path with its own template parser, which
takes `\\` for an escaped backslash. `\\server\share\...` becomes `\server\share\...`, which is
not absolute, so `poe` joins it to the project folder and the share name appears twice.

**Change.** Every task the templates ship declares `cwd = "."`. It has no backslash to lose, and
`poe` joins it to the project folder, so a task still runs from the project root when called
from a subfolder. `poe` has no project-wide setting for this, and the `cwd` of an `include` entry
goes through the same parser, so each task needs its own line. A task you add to a
`poe_tasks*.toml` file needs it too, and `tests/unit/test_poe_network_folder.py` fails without
it. That test does not read tasks declared in `pyproject.toml`; the templates declare none there.

The defect is reported upstream as
[nat-n/poethepoet#474](https://github.com/nat-n/poethepoet/issues/474).

**An existing project** needs `cwd = "."` added to the tasks in its `poe_tasks*.toml` files.
Until then, `bash bin/run.sh` runs a service without `poe`; a library has no such script.

**Not verified:** a run from a real Windows share. The same parser failure and the fix were
reproduced on Linux with a folder whose name holds two backslashes.

## The home page fetched its own logo over the network (fixed)

**Symptom:** `docs/index.md` embedded the logo as
`https://raw.githubusercontent.com/guilhermegor/blueprintx/main/assets/logo.png` instead of a
local path.

**Cause:** the asset lived at `assets/logo.png`, outside `docs_dir`. MkDocs only serves what is
under `docs/`, so there was no local path to point at, and the remote URL was substituted
instead.

**Why it mattered:** `bin/ci/check_docs_build.sh` (`mkdocs build --strict`) does not fetch
images, so a build behind a network-restricted or TLS-inspecting proxy — or fully offline —
still passed with a broken image. The remote URL also pinned every published version of the
site to the `main` branch of a public repo: renaming, moving, or privatising the repo would
have broken the logo retroactively in every past build.

**Fix:** copied the asset to `docs/assets/logo.png` and referenced it with a relative path.
`assets/logo.png` at the repo root is left in place — `README.md` still points at it directly,
and GitHub renders that path relative to the repo root regardless of `docs_dir`.

## A README logo with a relative path failed the logo gate (fixed)

**Symptom:** `check_logo_sync.sh` reported `README.md image: no logo reference found` for a README
whose logo was `<img src="assets/logo.jpg">`.

**Cause:** the gate only read a `raw.githubusercontent.com/<owner>/<repo>/main/<path>` URL, which
never resolves for a project with no GitHub remote.

**Fix:** the gate also accepts an `<img>` whose `src` has no scheme, resolved against the repo root,
and still compares the file byte for byte with the `docs/index.md` image and `mkdocs.yml`
`theme.logo` / `favicon`. A relative path to a missing or different image, and an absolute URL to
another host, still fail. Use the relative form when the project has no remote (blueprintx#1420).

## No `theme.logo` / `theme.favicon` (fixed)

**Symptom:** the header showed Material's default book glyph instead of the project mark.

**Cause:** `mkdocs.yml` set `theme.name: material` and a `palette`, nothing else. Material only
swaps in a logo/favicon when `theme.logo` / `theme.favicon` are set.

**Fix:** added both, pointing at `assets/logo.png` (path is resolved relative to `docs_dir`).

## The hero image had no width control (fixed)

**Symptom:** the logo on the home page rendered at full content width — there was no
`extra_css` entry in `mkdocs.yml` for a width rule to live in.

**Fix:** added `docs/stylesheets/extra.css` (registered via `extra_css:`) with a `.hero-logo`
rule, and switched the home-page image from a bare markdown `![]()` to an `<img class="hero-logo">`
tag — the markdown extensions enabled here do not include `attr_list`, so a class cannot be
attached to a markdown image; the raw HTML form can carry one.

## The home page had no reader routing (fixed)

**Symptom:** `docs/index.md` was a flat feature list — a first-time reader had no
task-oriented way to find the page they needed.

**Fix:** added a "Where to start" table ("If you want to… / Read…") and a `!!! info` admonition
naming the intended audience, ahead of the feature list.

## The logo file's bytes do not match its extension (recorded, not changed)

**Found while wiring the above:** `assets/logo.png` (and its `docs/assets/` copy) is JPEG-encoded
data (`file` reports `JPEG image data, JFIF standard 1.01`) despite the `.png` extension.
Browsers sniff image content rather than trusting the extension, so this renders correctly in
every path exercised here (hero image, `theme.logo`, `theme.favicon`, GitHub's README render).
Left unchanged: re-encoding risks a visible quality/color shift in a brand asset, which is a
design decision, not a docs-wiring one. Recorded here so the next person debugging an
image-related build oddity does not waste time on it.

---

## Decisions — what belongs in the scaffolded templates

Issue #250 asked which of the fixes above should also apply to `templates/*/mkdocs.yml`, since
every "yes" reaches every generated project. Recorded here (this page's edits stop at
BlueprintX's own site — none of these were implemented in `templates/`):

| Item | Decision | Why |
|---|---|---|
| `theme.logo` / `theme.favicon` wired to the shipped `templates/python-common/assets/logo_lorem_ipsum.png` | **Yes** | Same one-line config addition, and the placeholder asset already ships in every Python skeleton. Needs a template-side change — out of this issue's surface, tracked separately. |
| Remote-asset defect (logo fetched over the network) | **No action needed** | Audited every `templates/**/docs/*.md` for `raw.githubusercontent.com`: no matches. The defect was BlueprintX-only. |
| `extra_css` + role-based nav highlighting | **No, for now** | A generated project ships a single skeleton, not BlueprintX's multi-skeleton menu — there is no equivalent "reader role" split to highlight. Revisit only if a skeleton grows internal audience splits (e.g. operator vs. developer pages). |
| Home-page "Where to start" routing table | **No** | Same reasoning: a generated project's `index.md` already describes one skeleton, so there is nothing to route between. |
| Troubleshooting / "what broke" page | **Deferred to #240** | #240 already owns scaffolding an incident-record page into generated projects; this page is BlueprintX-only and should not fork that work. |
