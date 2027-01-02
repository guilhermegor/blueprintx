# **Offline Wheelhouse**

How a scaffolded Python project installs its dependencies on a machine that cannot reach
PyPI at all — a corporate box behind a TLS-inspecting proxy that blocks the index outright,
not merely one that needs its CA trusted. Ships in every Python skeleton via
`templates/python-common/bin/build_wheelhouse.sh` (blueprintx#299, pieces 1-3 of #127).

> **See also:** [Troubleshooting](troubleshooting.md) for the corporate-CA half of this
> problem · [FAQ](faq.md).

---

## Why this exists

[`poe venv`](cli-reference.md) already fails **loudly** on a blocked index instead of
silently leaving an empty `.venv` behind (`verify_venv_imports.py`, blueprintx#127 piece 4).
Failing loudly names the problem; it does not fix it. When the index is genuinely
unreachable — not just untrusted — the only remedy is to bring the wheels with you.

Two probes that lie, worth repeating because both were the actual cause the first time this
was measured:

- **`curl` reaching pypi.org proves nothing about `pip`.** A reachable host and a usable
  package index are different questions.
- **A `pip install` that never needed `--upgrade` never queried the index.** A probe package
  already satisfied locally passes even when the network is fully blocked.

## Building the wheelhouse (on a machine WITH internet access)

```bash
poe wheelhouse
```

In VS Code, the same step is the `wheelhouse` entry in the Tasks menu (and
`wheelhouse_assemble` for the target-side step below).

This writes a **sibling** payload — `../_wheels/<repo-name>/`, one level *outside* the
project — never inside it: code changes constantly, wheels almost never, and a payload
inside the repo would be a `git add` candidate and would not survive a re-clone. It is
per-repo because sibling projects pin different versions.

Three steps, run in order:

1. **Export** the locked, marker-annotated dependency set via `poe export_deps`'s own
   `poetry export` (reused, not reimplemented).
2. **Select** — evaluate each requirement's PEP 508 marker against a TARGET environment,
   not the build machine's own. `pip download --platform` does **not** do this: it evaluates
   markers against the CURRENT interpreter, so a Linux build downloading for a Windows
   target silently drops `pywin32` (declared with `markers = "sys_platform == 'win32'"`)
   with no error. This step also prunes whichever DB driver `DB_BACKEND` did not select —
   the native-DB tiers ship `pyodbc`/`oracledb`/`psycopg`/`mysql-connector-python`
   **unconditionally** (the backend is chosen at runtime from config, not at scaffold time),
   so shipping all four in the wheelhouse is pure waste (measured 65 MB → 45 MB).
   The bootstrap set (`requirements.txt`: Poetry and its plugins) gets the same treatment for its
   **transitive** dependencies (blueprintx#1302). `pip download` with its dependencies would
   evaluate their markers against the builder, so a Windows target built on Linux would lose
   Poetry's `sys_platform == "win32"` requirements. Instead every download uses `--no-deps`
   (the host-marker resolve never runs) and `wheelhouse_select.py close` repeats one round:
   read `Requires-Dist` from the wheels already downloaded for the requirement set, keep the
   lines whose marker holds for the TARGET (the same evaluator `select` uses), download what is
   new, and stop when the set no longer changes. The project-lock constraint (`-c`) applies to
   every round. Extras a parent requests (`cachecontrol[filecache]`) are carried per name and the
   marker is evaluated once per requested extra; an `extra ==` dependency nobody requested is
   dropped. The loop stops with an error after `WHEELHOUSE_CLOSURE_MAX_ROUNDS` rounds (default
   50). Alternatives rejected: pip has no target-marker option, and a Poetry export would have
   to resolve Poetry itself for the target. Known limit: when two parents narrow the same name
   differently, pip may download two versions and both stay in the pack.
3. **Pack** — zip the downloaded wheels, split into fixed-size parts, and write
   `manifest.json` recording every part's sha256 plus the whole archive's sha256. A truncated
   `cat` of 1-of-5 parts otherwise writes a zip whose only symptom is `End-of-central-directory
   signature not found` — a message naming nothing useful. The manifest is what lets the
   install side catch that *before* writing a broken archive.

### Targeting a different machine than the one you're building on

Unset, the wheelhouse targets the build machine's own Python version, platform and
architecture — the common case (build and target are the same OS, only the network
differs). Override any of these to build for a **different** target:

| Variable | Default | Meaning |
|---|---|---|
| `WHEELHOUSE_DIR` | `../_wheels/<repo-name>` | Where the payload is written |
| `WHEELHOUSE_TARGET_PYTHON_VERSION` | build machine's | Target `python_version` for marker evaluation |
| `WHEELHOUSE_TARGET_SYS_PLATFORM` | build machine's | Target `sys.platform` (`win32`/`linux`/`darwin`) |
| `WHEELHOUSE_TARGET_PLATFORM_MACHINE` | build machine's | Target `platform.machine()` (`x86_64`, `AMD64`, ...) |
| `WHEELHOUSE_TARGET_IMPLEMENTATION` | `cpython` | Target Python implementation |
| `WHEELHOUSE_PIP_PLATFORM` | unset | pip's own `--platform` tag (`win_amd64`, `manylinux2014_x86_64`, ...) — needed only for a genuinely cross-platform binary download; see below |
| `WHEELHOUSE_PIP_ABI` | unset | pip's own `--abi` tag, paired with `WHEELHOUSE_PIP_PLATFORM` |
| `WHEELHOUSE_PART_MB` | `45` | Split-part size |
| `DB_BACKEND` | unset | `postgresql`/`mysql`/`mariadb`/`oracle`/`mssql`/`databricks` — prunes the other native-DB drivers (see the install caveat below). Only the MVC native-DB skeleton can run on `databricks` |

`WHEELHOUSE_TARGET_*` only changes **which packages are selected** (the marker-evaluation
step). It does not by itself make pip fetch a binary wheel built for a different platform —
that needs `WHEELHOUSE_PIP_PLATFORM` too, using pip's own platform-tag vocabulary
(deliberately not re-derived here; see
[pip's own `--platform` docs](https://pip.pypa.io/en/stable/cli/pip_download/)). Most users
building and installing on the same OS never need to set it.

## Transferring the payload

Copy `../_wheels/<repo-name>/` (USB drive, internal file share, whatever the corporate
network policy allows) so it sits **beside** the offline clone of the project — the same
sibling relationship it was built in.

A zip made by `poe ship` already extracts to a folder named like the source one (`<repo-name>/`,
underscores kept; only the archive's file name is kebab-case). That folder must sit directly beside
`_wheels/`, with its name unchanged. "Extract All" in Windows Explorer adds an outer folder named
after the archive: move the inner one out of it.

## Installing (on the OFFLINE target)

```bash
bash bin/venv.sh
```

When Poetry cannot build the environment, `bin/venv.sh` looks for
`../_wheels/<repo-name>/manifest.json` (or `WHEELHOUSE_DIR`). If it is there and its wheels fit this
operating system (see below), the script assembles the payload and installs the **main** group with
`--no-index`, so this install never contacts an index. A dependency declared by URL is installed by
name from the wheelhouse. The `dev` and `docs` groups are skipped, because the wheelhouse does not
carry them.

Poetry is still tried first, and that attempt may wait on the network. A machine that built its own
wheelhouse has one beside the project too, and must keep getting the full Poetry environment.

The manifest detects a damaged transfer: when every part is present, each checksum is verified and
the wheels are extracted again. It does not prove where the payload came from, because someone who
replaces the archive can replace the manifest too. When parts are missing but `wheels/` already
holds files with the names the manifest lists, those files are used and their contents are **not**
checked.

`poe` is a main dependency of the five service tiers, so this step installs it in `.venv`. Run tasks
with `bash bin/poe_exec.sh <task>`, which finds it there; `bin/venv.sh` does not change your `PATH`.
In `lib-minimal` it stays a dev dependency, because a main dependency there would be installed by
everyone who installs the published library; offline, call the `bin/` scripts directly.

Two checks apply to this offline install, and never to the Poetry attempt before it:

- **Python version.** Compiled wheels fit one Python minor. `bin/venv.sh` and `bin/run.sh` look for
  that minor (`py -3.x`, `python3.x`, `python3`, `python`), never inside a virtualenv, and stop,
  naming the version to install, when it is missing.
- **Operating system.** A wheelhouse whose compiled wheels are all for another system is ignored, so
  a Linux machine that built a Windows payload keeps installing from the index.

Without a wheelhouse nothing changes: the pip fallback uses the index and tolerates another Python
version with a warning.

### Installing by hand

```bash
poe wheelhouse_assemble
pip install --no-index --find-links ../_wheels/<repo-name>/wheels -r requirements-lock.txt
```

`poe` itself comes from PyPI, so it may be missing on the offline target. The task only runs
`bash bin/build_wheelhouse.sh assemble`, which you can call directly.

⚠️ **If you built with `DB_BACKEND` set, do not install with `-r requirements-lock.txt`.** The lock
file still names the pruned drivers, and `--no-index` cannot fetch them, so pip fails with
`No matching distribution found`. Install the wheel set itself instead — it is a complete
dependency closure:

```bash
pip install --no-index --find-links ../_wheels/<repo-name>/wheels ../_wheels/<repo-name>/wheels/*.whl
```

`wheelhouse_assemble` accepts three payload shapes, tried in order, and **REFUSES** rather
than writing a broken result:

1. **Loose wheels** already sitting in the output directory — nothing to do.
2. **Manifest + split parts** (what `poe wheelhouse` produces) — every part's presence and
   sha256 is checked against `manifest.json` before concatenation, and the reassembled
   archive's own sha256 is checked again before extraction. A missing part, a part-count
   mismatch, or a single corrupted byte aborts with a named cause instead of silently
   producing a truncated `wheels/` directory.
3. **A bare `wheelhouse.zip`** with no manifest — accepted as-is (e.g. someone zipped the
   `wheels/` folder by hand for a quick transfer); there is nothing to verify it against, so
   this path is explicitly unverified.

## Should-fail witness

Verified against an actually blocked index, not merely an absent one — a reachable-but-empty
index still looks like success to a probe that never asked for the right thing:

```bash
poe wheelhouse_assemble
dir_witness="$(mktemp -d)" && python -m venv "$dir_witness"   # fresh: nothing pre-installed
PIP_INDEX_URL=http://127.0.0.1:1/simple "$dir_witness/bin/pip" install --find-links ../_wheels/<repo-name>/wheels -r requirements-lock.txt
```

The venv must be fresh: in an environment that already holds the requirements, pip is satisfied
locally and passes without ever reading the wheelhouse, so a missing wheel goes unnoticed (the
second probe that lies, above).

The command deliberately omits `--no-index`: with it pip never contacts `PIP_INDEX_URL`, so the
unreachable index would prove nothing. Without it, a wheel missing from the wheelhouse falls
through to the blocked index and the install fails, which is the property this section
witnesses. The install must succeed with the network fully denied. A wheelhouse that is never exercised
this way is not verified — it is a directory.
