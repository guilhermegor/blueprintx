"""Report files this project's template tier ships that this project never received.

Scaffolding is a one-shot copy (blueprintx#109): adding a file to ``templates/<tier>/`` (or
the shared ``templates/python-common/``) protects only projects generated AFTER that commit.
No existing project is ever compared against the template it came from, so a fix landing in
the template silently never reaches a project scaffolded before it — forever, unless someone
remembers to backfill it by hand. Two independent real cases motivated this: a network-block
``conftest.py`` guard and a ``.codespellrc`` skip pattern, both missing from a downstream
project scaffolded before either was added to ``templates/python-common/``.

Shape: presence first, then content. Presence reports files the template ships that the
project never received. Content uses the stamped ``blueprintx_commit`` as a merge base and
reports "template changed since scaffold" for a file the project left alone and "both
changed" for one it edited too; a project's own edits are never reported on their own.
Rationale: ``templates/python-common/docs/template-updates.md`` in the BlueprintX checkout.

Reporter, not a gate — like ``check_contract_drift.py`` in this same directory (read its
header first; the reasoning is identical). Drift in a downstream project is not that
project's fault on the day it is detected: a template gaining a fix after a project was
scaffolded and a source dropping a column are the same shape, something changed on a
DIFFERENT clock than the one CI is checking. So this always exits 0.

What it needs to run: a BLUEPRINTX CHECKOUT (``--blueprintx-root``, or
``BLUEPRINTX_TEMPLATE_ROOT`` in the environment) — nothing here vendors a second copy of the
template tree. Absent one, it self-skips LOUDLY (prints why, never a silent pass) — the same
contract ``check_actions.sh`` documents for its own missing tool. Absent a provenance stamp
(``.blueprintx-provenance.yaml``, written at scaffold time by
``bin/lib/scaffold_provenance.sh::scaffold_stamp_provenance``) it also self-skips
loudly: that is the path BlueprintX's OWN tree always takes (not a scaffolded project, no
tier — ``--root .`` here never falls through to a comparison), and the path any project
scaffolded before this feature shipped takes too.

What the stamp is used for: ``tier`` and ``review_bot_roster`` select what to compare;
``blueprintx_commit`` is the merge base for content drift. Without a usable commit the
content section self-skips loudly while the presence section still runs.

The required-path set is DERIVED, not a hand-maintained second list: each tier's scaffold
entry (``bin/lib/scaffold_python_templates.sh`` for the service tiers,
``bin/scaffold/python_lib_minimal.sh`` for lib-minimal) answers ``--list-copies`` by
dry-running the copies it would make, so this check cannot drift from what a scaffold copies.
Scoped to ``templates/python-common/``, ``templates/common/`` and ``templates/<tier>/``
sources; a file a scaffold renders through ``envsubst`` is not a verbatim copy and is out of
scope.
"""

import argparse
import collections
import io
import os
import pathlib
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib


_PROVENANCE_FILENAME = ".blueprintx-provenance.yaml"
_SCAFFOLD_LIB_RELPATH = pathlib.Path("bin/lib/scaffold_python_templates.sh")
_COMMON_TEMPLATE_RELPATH = pathlib.Path("templates/python-common")
_TIER_LIST_SCRIPTS = {"lib-minimal": pathlib.Path("bin/scaffold/python_lib_minimal.sh")}
_UNKNOWN_COMMIT = "unknown"
_PLACEHOLDER_PREFIX = "src/project/"
_CONTENT_LABELS = {
    "⬆️ template changed since scaffold:": "template_changed",
    "⚠️ both changed:": "both_changed",
}
_INT_COPY_FIELDS = 4
_INT_RM_FIELDS = 2
_INT_SED_FIELDS = 3
_SUCCESSOR_RULES = {
    "Makefile": "poe_tasks.toml",
    "tasks.sh": "poe_tasks.toml",
    "make/library.mk": "poe_tasks.library.toml",
}
_RE_SCAFFOLD_ENTRY = re.compile(r"^scaffold=(\S+)$", re.MULTILINE)
_SKIPPED_DIRS = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", "site"}
)
_PACKAGE_PREFIX = "project._internal"


def read_tier(path_root: pathlib.Path) -> str | None:
    """Return the ``tier:`` value stamped in the project's provenance file, or ``None``.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root to inspect.

    Returns
    -------
    str or None
            The stamped tier name, or ``None`` when there is no provenance stamp at all.
    """
    path_stamp = path_root / _PROVENANCE_FILENAME
    if not path_stamp.exists():
        return None
    for str_line in path_stamp.read_text(encoding="utf-8").splitlines():
        str_stripped = str_line.strip()
        if str_stripped.startswith("tier:"):
            return str_stripped.split(":", 1)[1].strip()
    return None


def review_bot_roster_enabled(path_root: pathlib.Path) -> bool | None:
    """Return the ``review_bot_roster:`` choice stamped at scaffold time, or ``None``.

    Provenance recorded only tier/version/commit/timestamp, so the drift checker could not
    recover an opt-out and had to guess. It now records the choice; ``None`` means the
    project predates the stamp, and the caller must not assume either answer.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root to inspect.

    Returns
    -------
    bool or None
            The stamped choice, or ``None`` when the stamp is absent or silent on it.
    """
    path_stamp = path_root / _PROVENANCE_FILENAME
    if not path_stamp.exists():
        return None
    for str_line in path_stamp.read_text(encoding="utf-8").splitlines():
        str_stripped = str_line.strip()
        if str_stripped.startswith("review_bot_roster:"):
            return str_stripped.split(":", 1)[1].strip().lower() in {"true", "yes", "y", "1"}
    return None


def _template_roots(path_blueprintx_root: pathlib.Path, *, str_tier: str) -> list[pathlib.Path]:
    """Return the template directories whose copies the drift check polices.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier, whose own template directory is policed too.

    Returns
    -------
    list of pathlib.Path
            ``templates/python-common``, the language-agnostic ``templates/common`` and
            ``templates/<tier>``.
    """
    list_roots = [
        path_blueprintx_root / _COMMON_TEMPLATE_RELPATH,
        path_blueprintx_root / "templates/common",
    ]
    path_tier = path_blueprintx_root / "templates" / str_tier
    if (path_tier / "skeleton.meta").is_file():
        list_roots.append(path_tier)
    return list_roots


def _lists_copies(path_script: pathlib.Path) -> bool:
    """Return whether ``path_script`` exists and answers ``--list-copies``.

    Parameters
    ----------
    path_script : pathlib.Path
        A shell script of the checkout.

    Returns
    -------
    bool
            ``True`` when the dry run can be asked of it.
    """
    return path_script.is_file() and "--list-copies" in path_script.read_text(
        encoding="utf-8", errors="replace"
    )


def _list_script(path_blueprintx_root: pathlib.Path, *, str_tier: str) -> pathlib.Path | None:
    """Return the script that lists the tier's copies.

    The tier's own scaffold entry covers every copy it makes; the shared lib covers only the
    common step, so it serves a checkout or stamped commit whose entry cannot answer.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.

    Returns
    -------
    pathlib.Path or None
            The tier's ``scaffold=`` script, else the shared scaffold lib; ``None`` when that
            script resolves outside ``bin/scaffold``.
    """
    path_meta = path_blueprintx_root / "templates" / str_tier / "skeleton.meta"
    str_meta = path_meta.read_text(encoding="utf-8") if path_meta.is_file() else ""
    cls_match = _RE_SCAFFOLD_ENTRY.search(str_meta)
    str_entry = cls_match[1] if cls_match else _TIER_LIST_SCRIPTS.get(str_tier)
    if str_entry:
        path_entry = path_blueprintx_root / str_entry
        path_allowed = (path_blueprintx_root / "bin" / "scaffold").resolve()
        if not path_entry.resolve().is_relative_to(path_allowed):
            return None
        if _lists_copies(path_entry):
            return path_entry
    return path_blueprintx_root / _SCAFFOLD_LIB_RELPATH


def _dry_run_lines(
    path_blueprintx_root: pathlib.Path, *, str_tier: str, bool_roster: bool, bool_offline: bool
) -> list[str] | None:
    """Run the tier's scaffold entry in ``--list-copies`` mode and return its stdout lines.

    This sources and executes shell from ``path_blueprintx_root``, so that checkout has the
    same trust level as running the scaffolder itself.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The tier whose copy list to print.
    bool_roster : bool
        Whether the review-bot roster was opted into (it gates one copy).
    bool_offline : bool
        Whether to list the offline-mode copies too.

    Returns
    -------
    list of str or None
            The output lines, or ``None`` when the script is missing, bash is missing, or the
            dry run failed — the caller treats that as SKIPPED, never as "nothing required".
    """
    path_script = _list_script(path_blueprintx_root, str_tier=str_tier)
    str_bash = shutil.which("bash")
    if str_bash is None or path_script is None or not _lists_copies(path_script):
        return None
    dict_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    dict_env["SCAFFOLD_LIST_OFFLINE"] = "true" if bool_offline else "false"
    list_argv = [str_bash, str(path_script), "--list-copies"]
    list_argv += ["--roster", "true" if bool_roster else "false"]
    if path_script == path_blueprintx_root / _SCAFFOLD_LIB_RELPATH:
        list_argv += ["--tier", str_tier]
    cls_run = subprocess.run(  # noqa: S603
        list_argv,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=dict_env,
        stdin=subprocess.DEVNULL,
    )
    return cls_run.stdout.splitlines() if cls_run.returncode == 0 else None


def _parse_dry_run(list_lines: list[str]) -> tuple[list[tuple[str, str, str]], set[str]]:
    """Split ``--list-copies`` output into copies and removals.

    Parameters
    ----------
    list_lines : list of str
        Output lines: ``COPY<TAB>file|dir<TAB>src<TAB>dst`` and ``RM<TAB>dst``.

    Returns
    -------
    tuple of (list of tuple of str, set of str)
            ``(kind, source relative to the checkout, project-relative destination)`` per
            copy, and the project-relative paths the scaffold deletes after copying.
    """
    list_copies: list[tuple[str, str, str]] = []
    set_removed: set[str] = set()
    for str_line in list_lines:
        list_fields = str_line.split("\t")
        if list_fields[0] == "COPY" and len(list_fields) == _INT_COPY_FIELDS:
            list_copies.append((list_fields[1], list_fields[2], list_fields[3]))
        elif list_fields[0] == "RM" and len(list_fields) == _INT_RM_FIELDS:
            set_removed.add(list_fields[1])
    return list_copies, set_removed


def _copy_destinations(
    path_blueprintx_root: pathlib.Path,
    *,
    tuple_copy: tuple[str, str, str],
    dict_tracked: dict[pathlib.Path, set[str]],
) -> dict[str, str]:
    """Return the project paths one dry-run copy delivers, mapped to their sources.

    A directory source delivers every tracked file under it. A file source is dropped only
    when it exists but git does not track it (a draft matched by a shell glob is not a
    template file); with no git answer every existing file counts as tracked.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    tuple_copy : tuple of str
        ``(kind, source, destination)`` from the dry run.
    dict_tracked : dict[pathlib.Path, set[str]]
        Tracked files per policed template root, relative to that root.

    Returns
    -------
    dict[str, str]
            Project-relative destination to checkout-relative source; empty when the source
            is outside the policed roots.
    """
    str_kind, str_src, str_dst = tuple_copy
    path_src = path_blueprintx_root / str_src
    for path_root, set_tracked in dict_tracked.items():
        if not path_src.is_relative_to(path_root):
            continue
        if str_kind == "dir":
            return {
                posixpath.join(str_dst, str_rel): posixpath.join(str_src, str_rel)
                for str_rel in _template_files(path_blueprintx_root, path_dir=path_src)
            }
        bool_draft = (
            path_src.exists() and path_src.relative_to(path_root).as_posix() not in set_tracked
        )
        return {} if bool_draft else {str_dst: str_src}
    return {}


def _listing(
    path_blueprintx_root: pathlib.Path, *, str_tier: str, bool_roster: bool, bool_offline: bool
) -> tuple[dict[str, str], dict[str, list[str]], dict[str, set[str]]]:
    """Read one dry run into what is compared, how it is rewritten and what else is delivered.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.
    bool_roster : bool
        Whether the project opted into the review-bot roster.
    bool_offline : bool
        Whether the project was scaffolded without a GitHub remote.

    Returns
    -------
    tuple of (dict, dict, dict)
            Compared destinations to their source; destinations to the ``sed -E``
            expressions the scaffold applies after copying them, in order; and every copied or
            appended source, policed or not, to its destinations. All empty when the dry run
            could not be made.
    """
    list_lines = _dry_run_lines(
        path_blueprintx_root,
        str_tier=str_tier,
        bool_roster=bool_roster,
        bool_offline=bool_offline,
    )
    if list_lines is None:
        return {}, {}, {}
    dict_tracked = {
        path_root: set(_template_files(path_blueprintx_root, path_dir=path_root))
        for path_root in _template_roots(path_blueprintx_root, str_tier=str_tier)
        if path_root.is_dir()
    }
    dict_sources: dict[str, str] = {}
    dict_rewrites: dict[str, list[str]] = {}
    dict_known: dict[str, set[str]] = {}
    for list_fields in (str_line.split("\t") for str_line in list_lines):
        if list_fields[0] == "COPY" and len(list_fields) == _INT_COPY_FIELDS:
            dict_new = _copy_destinations(
                path_blueprintx_root,
                tuple_copy=tuple(list_fields[1:]),
                dict_tracked=dict_tracked,
            )
            dict_sources |= dict_new
            list(map(lambda str_dst: dict_rewrites.pop(str_dst, None), dict_new))
            dict_known.setdefault(list_fields[2], set()).add(list_fields[3])
        elif list_fields[0] == "APPEND" and len(list_fields) == _INT_SED_FIELDS:
            dict_known.setdefault(list_fields[1], set()).add(list_fields[2])
        elif list_fields[0] == "SED" and len(list_fields) == _INT_SED_FIELDS:
            for str_dst in [k for k in dict_sources if k.startswith(f"{list_fields[1]}/")]:
                dict_rewrites.setdefault(str_dst, []).append(list_fields[2])
    set_removed = _parse_dry_run(list_lines)[1]
    dict_kept = {
        str_rel: str_src
        for str_rel, str_src in dict_sources.items()
        if not _is_removed(str_rel, set_removed=set_removed)
    }
    return dict_kept, dict_rewrites, dict_known


def required_relpaths(
    path_blueprintx_root: pathlib.Path, *, str_tier: str, bool_roster: bool = False
) -> set[str]:
    """Derive every template-sourced path a scaffold of ``str_tier`` copies.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.
    bool_roster : bool
        Whether the project opted into the review-bot roster.

    Returns
    -------
    set of str
            The keys of :func:`required_sources`.
    """
    return set(required_sources(path_blueprintx_root, str_tier=str_tier, bool_roster=bool_roster))


def required_sources(
    path_blueprintx_root: pathlib.Path,
    *,
    str_tier: str,
    bool_roster: bool = False,
    bool_offline: bool = False,
) -> dict[str, str]:
    """Derive every template-sourced path a scaffold of ``str_tier`` copies, with its source.

    Read from the tier's ``--list-copies`` dry run rather than hand-listed or parsed out of
    shell source, so a copy written in any shell form is seen. Copies guarded by the
    review-bot roster flag are present exactly when ``bool_roster`` is true, because the dry
    run evaluates the guard with that value. When two copies hit one destination the later
    one wins, as it does in the scaffold.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.
    bool_roster : bool
        Whether the project opted into the review-bot roster.
    bool_offline : bool
        Whether the project was scaffolded without a GitHub remote.

    Returns
    -------
    dict[str, str]
            Project-relative path (POSIX separators) to checkout-relative source. Empty when
            the dry run could not be made — the caller treats that as SKIPPED, never as
            "nothing is required".
    """
    return _listing(
        path_blueprintx_root,
        str_tier=str_tier,
        bool_roster=bool_roster,
        bool_offline=bool_offline,
    )[0]


def is_offline_project(path_root: pathlib.Path) -> bool:
    """Return whether the project was scaffolded without a GitHub remote.

    Parameters
    ----------
    path_root : pathlib.Path
        Root of the scaffolded project.

    Returns
    -------
    bool
            ``True`` when the offline git-diff tooling is present and ``.github`` is gone,
            which is the state ``apply_offline_mode`` leaves behind.
    """
    bool_tooling = (path_root / "bin/git_diff_export.sh").is_file()
    return bool_tooling and not (path_root / ".github").exists()


def _is_removed(str_rel: str, *, set_removed: set[str]) -> bool:
    """Return whether the scaffold ``rm``s this destination, or a directory above it.

    Parameters
    ----------
    str_rel : str
        A project-relative destination.
    set_removed : set of str
        Project-relative paths the scaffold deletes after copying.

    Returns
    -------
    bool
            ``True`` when ``str_rel`` never survives a scaffold.
    """
    str_rel = posixpath.normpath(str_rel)
    return any(
        str_rel == str_rm or str_rel.startswith(f"{str_rm}/")
        for str_rm in map(posixpath.normpath, set_removed)
    )


def _template_files(path_blueprintx_root: pathlib.Path, *, path_dir: pathlib.Path) -> list[str]:
    """List the template files under ``path_dir``, relative to it.

    Tracked files only when the checkout is a git repo: an untracked artifact (a log, an
    editor swap file) is not a template file and would be a permanent false "missing".
    Falls back to a walk that skips ``__pycache__`` when git cannot answer.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of the BlueprintX checkout.
    path_dir : pathlib.Path
        The template directory to list.

    Returns
    -------
    list of str
            POSIX paths relative to ``path_dir``.
    """
    dict_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        cls_git = subprocess.run(  # noqa: S603
            ["git", "-C", str(path_blueprintx_root), "ls-files", "-z", "--", str(path_dir)],  # noqa: S607, E501
            capture_output=True,
            check=False,
            env=dict_env,
        )
    except FileNotFoundError:
        cls_git = None
    str_out = cls_git.stdout.decode() if cls_git else ""
    list_tracked = [str_f for str_f in str_out.split("\0") if str_f]
    if cls_git and cls_git.returncode == 0 and list_tracked:
        path_rel_dir = path_dir.relative_to(path_blueprintx_root)
        return [pathlib.Path(str_f).relative_to(path_rel_dir).as_posix() for str_f in list_tracked]
    return [
        path_f.relative_to(path_dir).as_posix()
        for path_f in sorted(path_dir.rglob("*"))
        if path_f.is_file() and "__pycache__" not in path_f.parts
    ]


def missing_relpaths(path_root: pathlib.Path, *, set_required: set[str]) -> list[str]:
    """Return the required paths that do not exist under the project root, sorted.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root to check.
    set_required : set of str
        Project-relative paths the template ships.

    Returns
    -------
    list of str
            Sorted relative paths present in the template but absent from the project.
    """
    return sorted(str_rel for str_rel in set_required if not (path_root / str_rel).exists())


def _read_stamp_field(path_root: pathlib.Path, *, str_key: str) -> str | None:
    """Return one provenance value, or ``None`` when absent, empty or ``unknown``.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root to inspect.
    str_key : str
        The stamp key, without the colon.

    Returns
    -------
    str or None
            The stamped value, or ``None`` when the stamp is absent, silent on the key, or
            recorded ``unknown`` (a scaffold run outside a git checkout).
    """
    path_stamp = path_root / _PROVENANCE_FILENAME
    if not path_stamp.exists():
        return None
    for str_line in path_stamp.read_text(encoding="utf-8").splitlines():
        str_stripped = str_line.strip()
        if str_stripped.startswith(f"{str_key}:"):
            str_value = str_stripped.split(":", 1)[1].strip()
            return None if str_value in {"", _UNKNOWN_COMMIT} else str_value
    return None


def read_commit(path_root: pathlib.Path) -> str | None:
    """Return the ``blueprintx_commit:`` value stamped at scaffold time, or ``None``.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root to inspect.

    Returns
    -------
    str or None
            The stamped commit, or ``None`` when absent, silent on it, or ``unknown``.
    """
    return _read_stamp_field(path_root, str_key="blueprintx_commit")


def read_scaffold_commit(path_root: pathlib.Path) -> str | None:
    """Return the commit the project was scaffolded from, which ``--apply`` never moves.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root to inspect.

    Returns
    -------
    str or None
            The ``scaffold_commit:`` value; a stamp written before that field existed falls
            back to ``blueprintx_commit:``, and ``None`` when neither is usable.
    """
    return _read_stamp_field(path_root, str_key="scaffold_commit") or read_commit(path_root)


def base_blob(
    path_blueprintx_root: pathlib.Path, *, str_commit: str, str_src: str
) -> bytes | None:
    """Return a template file as it was at the stamped commit, or ``None``.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time.
    str_src : str
        Checkout-relative path of the template file.

    Returns
    -------
    bytes or None
            The file content at that commit; ``None`` when the commit is not in the checkout
            or the file did not exist then.
    """
    if str_commit.startswith("-"):
        return None
    dict_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        cls_git = subprocess.run(  # noqa: S603
            ["git", "-C", str(path_blueprintx_root), "show", f"{str_commit}:{str_src}"],  # noqa: S607
            capture_output=True,
            check=False,
            env=dict_env,
        )
    except FileNotFoundError:
        return None
    return fold_crlf(cls_git.stdout) if cls_git.returncode == 0 else None


def fold_crlf(bytes_data: bytes) -> bytes:
    """Return ``bytes_data`` with every CRLF folded to LF, the form drift is compared in.

    A blob, an autocrlf checkout and a project file pinned to ``eol=lf`` hold the same text
    with different line endings; comparing raw bytes reports drift that is only an EOL.
    Content holding a NUL byte is binary and comes back untouched.

    Parameters
    ----------
    bytes_data : bytes
        File content in any line-ending form.

    Returns
    -------
    bytes
        The content with LF line endings.
    """
    return bytes_data if b"\0" in bytes_data else bytes_data.replace(b"\r\n", b"\n")


def rewrite(bytes_data: bytes | None, *, list_expressions: list[str]) -> bytes | None:
    """Apply the ``sed -E`` expressions a scaffold applies to a file after copying it.

    Parameters
    ----------
    bytes_data : bytes or None
        A template file's content, or ``None`` for a file that does not exist.
    list_expressions : list of str
        Expressions from the dry run's ``SED`` lines, in order.

    Returns
    -------
    bytes or None
            The content as the scaffold would have left it.

    Raises
    ------
    subprocess.CalledProcessError
            If sed refuses an expression; an unrewritten comparison would be wrong.
    """
    if bytes_data is None or not list_expressions:
        return bytes_data
    list_argv = [shutil.which("bash") or "bash", "-c", 'sed -E "$@"', "sed"]
    list_argv += [str_arg for str_expr in list_expressions for str_arg in ("-e", str_expr)]
    return subprocess.run(  # noqa: S603
        list_argv, input=bytes_data, capture_output=True, check=True
    ).stdout


def error_cause(cls_error: subprocess.CalledProcessError) -> str:
    """Return what a failed command said, on one line.

    Parameters
    ----------
    cls_error : subprocess.CalledProcessError
        A failure whose ``stderr`` was captured, as text or bytes.

    Returns
    -------
    str
            The command's stderr, or the exception's own text when it said nothing.
    """
    str_said = cls_error.stderr or ""
    if isinstance(str_said, bytes):
        str_said = str_said.decode("utf-8", errors="replace")
    return " ".join(str_said.split()) or str(cls_error)


def use_utf8_streams() -> None:
    """Make stdout and stderr UTF-8, so a cp1252 console cannot raise on a non-ASCII line.

    Returns
    -------
    None
    """
    for cls_stream in (sys.stdout, sys.stderr):
        if hasattr(cls_stream, "reconfigure"):
            cls_stream.reconfigure(encoding="utf-8", errors="replace")


def commit_known(path_blueprintx_root: pathlib.Path, *, str_commit: str) -> bool:
    """Return whether ``str_commit`` resolves to a commit in the checkout.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time.

    Returns
    -------
    bool
            ``True`` when the checkout can read that commit.
    """
    if str_commit.startswith("-"):
        return False
    dict_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        cls_git = subprocess.run(  # noqa: S603
            ["git", "-C", str(path_blueprintx_root), "cat-file", "-e", f"{str_commit}^{{commit}}"],  # noqa: S607, E501
            capture_output=True,
            check=False,
            env=dict_env,
        )
    except FileNotFoundError:
        return False
    return cls_git.returncode == 0


def _content_state(
    path_project_file: pathlib.Path,
    *,
    path_theirs: pathlib.Path,
    bytes_base: bytes | None,
    list_expressions: tuple[str, ...] = (),
) -> str:
    """Classify one present file against its base and the current template.

    Parameters
    ----------
    path_project_file : pathlib.Path
        The project's copy.
    path_theirs : pathlib.Path
        The template file in the current checkout.
    bytes_base : bytes or None
        The template file at the stamped commit; ``None`` when it did not exist then.
    list_expressions : tuple of str
        Rewrites the scaffold applies, done to both template sides before comparing.

    Returns
    -------
    str
            ``same``, ``template_changed`` (project left it alone) or ``both_changed``.
    """
    bytes_ours = fold_crlf(path_project_file.read_bytes())
    bytes_theirs = rewrite(
        fold_crlf(path_theirs.read_bytes()), list_expressions=list(list_expressions)
    )
    bytes_base = rewrite(bytes_base, list_expressions=list(list_expressions))
    if bytes_theirs in {bytes_ours, bytes_base}:
        return "same"
    return "template_changed" if bytes_ours == bytes_base else "both_changed"


def content_drift(
    path_root: pathlib.Path,
    *,
    path_blueprintx_root: pathlib.Path,
    str_commit: str,
    dict_sources: dict[str, str],
    dict_rewrites: dict[str, list[str]] | None = None,
) -> dict[str, list[str]]:
    """Group the project's template-managed files by how their content drifted.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time (the merge base).
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.
    dict_rewrites : dict[str, list[str]] or None
        Project-relative path to the scaffold's rewrites of it.

    Returns
    -------
    dict[str, list[str]]
            ``template_changed`` and ``both_changed`` to sorted project-relative paths.
    """
    dict_drift: dict[str, list[str]] = {"template_changed": [], "both_changed": []}
    for str_rel, str_src in sorted(dict_sources.items()):
        path_theirs = path_blueprintx_root / str_src
        if not (path_root / str_rel).is_file() or not path_theirs.is_file():
            continue
        bytes_base = base_blob(path_blueprintx_root, str_commit=str_commit, str_src=str_src)
        str_state = _content_state(
            path_root / str_rel,
            path_theirs=path_theirs,
            bytes_base=bytes_base,
            list_expressions=tuple((dict_rewrites or {}).get(str_rel, ())),
        )
        if str_state != "same":
            dict_drift[str_state].append(str_rel)
    return dict_drift


def _report_content(
    path_root: pathlib.Path,
    *,
    path_blueprintx_root: pathlib.Path,
    dict_sources: dict[str, str],
    dict_rewrites: dict[str, list[str]],
) -> bool | None:
    """Print the content-drift section, or say loudly why it could not be computed.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.
    dict_rewrites : dict[str, list[str]]
        Project-relative path to the scaffold's rewrites of it.

    Returns
    -------
    bool or None
            ``True`` when content drifted, ``False`` when clean, ``None`` when not checked.
    """
    str_commit = read_commit(path_root)
    if str_commit is None or not commit_known(path_blueprintx_root, str_commit=str_commit):
        print(
            f"SKIPPED content drift: the stamped blueprintx_commit ({str_commit}) is missing "
            f"or not in {path_blueprintx_root}, so there is no merge base. This run proves "
            f"nothing about content drift."
        )
        return None
    try:
        dict_drift = content_drift(
            path_root,
            path_blueprintx_root=path_blueprintx_root,
            str_commit=str_commit,
            dict_sources=dict_sources,
            dict_rewrites=dict_rewrites,
        )
    except subprocess.CalledProcessError as cls_error:
        print(
            f"SKIPPED content drift: {error_cause(cls_error)}. This run proves nothing about "
            f"content drift."
        )
        return None
    if not any(dict_drift.values()):
        return False
    for str_label, str_key in _CONTENT_LABELS.items():
        for str_rel in dict_drift[str_key]:
            print(f"{str_label} {str_rel}")
    print(
        f"\n{len(dict_drift['template_changed'])} file(s) changed in the template since "
        f"scaffold, {len(dict_drift['both_changed'])} changed on both sides. This is a "
        f"REPORT, not a gate."
    )
    return True


def _unpack_archive(bytes_tar: bytes, *, path_dest: pathlib.Path) -> None:
    """Write the regular files of a ``git archive`` tarball under ``path_dest``.

    Symlinks and any member whose path would land outside ``path_dest`` are skipped.

    Parameters
    ----------
    bytes_tar : bytes
        The tar stream produced by ``git archive --format=tar``.
    path_dest : pathlib.Path
        The directory to unpack into.

    Returns
    -------
    None
    """
    with tarfile.open(fileobj=io.BytesIO(bytes_tar), mode="r:") as cls_tar:
        for cls_member in filter(tarfile.TarInfo.isfile, cls_tar):
            path_file = path_dest / cls_member.name
            if not path_file.resolve().is_relative_to(path_dest.resolve()):
                continue
            path_file.parent.mkdir(parents=True, exist_ok=True)
            path_file.write_bytes(cls_tar.extractfile(cls_member).read())
            path_file.chmod(cls_member.mode)


def stamped_sources(
    path_blueprintx_root: pathlib.Path,
    *,
    str_commit: str,
    str_tier: str,
    bool_roster: bool,
    bool_offline: bool = False,
) -> dict[str, str]:
    """Derive the copy list the tier's scaffold made at the stamped commit.

    The commit's ``bin/`` and ``templates/`` are exported to a temporary directory and its
    own scaffold entry answers ``--list-copies`` there, so the list is what that scaffold
    copied and not a guess made from today's script.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time.
    str_tier : str
        The project's stamped tier.
    bool_roster : bool
        Whether the project opted into the review-bot roster.
    bool_offline : bool
        Whether the project was scaffolded without a GitHub remote.

    Returns
    -------
    dict[str, str]
            Project-relative path to checkout-relative source at that commit; empty when the
            commit cannot be exported or predates ``--list-copies``.
    """
    if str_commit.startswith("-"):
        return {}
    cls_git = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_blueprintx_root), "archive", "--format=tar", str_commit]  # noqa: S607
        + ["bin", "templates"],
        capture_output=True,
        check=False,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    if cls_git.returncode != 0:
        return {}
    with tempfile.TemporaryDirectory() as str_dir:
        _unpack_archive(cls_git.stdout, path_dest=pathlib.Path(str_dir))
        return required_sources(
            pathlib.Path(str_dir),
            str_tier=str_tier,
            bool_roster=bool_roster,
            bool_offline=bool_offline,
        )


def renamed_sources(path_blueprintx_root: pathlib.Path, *, str_commit: str) -> dict[str, str]:
    """Map each template path git renamed between the stamped commit and the checkout.

    Parameters
    ----------
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time.

    Returns
    -------
    dict[str, str]
            Checkout-relative path at the stamped commit to its path now; empty when git
            cannot answer.
    """
    cls_git = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_blueprintx_root), "diff", "--no-color", "-z", "-M", "-l0"]  # noqa: S607
        + ["--name-status", str_commit, "--", "templates"],
        capture_output=True,
        encoding="utf-8",
        check=False,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    if cls_git.returncode != 0:
        return {}
    list_fields = cls_git.stdout.split("\0")
    return {
        list_fields[int_i + 1]: list_fields[int_i + 2]
        for int_i, str_field in enumerate(list_fields[:-2])
        if str_field.startswith("R")
    }


def _successors(
    str_rel: str, *, str_src: str, dict_renamed: dict[str, str], dict_now: dict[str, str]
) -> list[str]:
    """Name what replaced one removed path, from a git rename or the rule table.

    Parameters
    ----------
    str_rel : str
        The removed project-relative path.
    str_src : str
        Its checkout-relative source at the stamped commit.
    dict_renamed : dict[str, str]
        The result of :func:`renamed_sources`.
    dict_now : dict[str, str]
        The current copy list, project-relative path to source.

    Returns
    -------
    list of str
            Sorted project-relative successors the current copy list ships; empty when none
            is known.
    """
    str_moved = dict_renamed.get(str_src, str_src)
    list_renamed = [str_dst for str_dst, str_now in dict_now.items() if str_now == str_moved]
    str_rule = _SUCCESSOR_RULES.get(str_rel)
    list_ruled = [str_rule] if str_rule in dict_now else []
    return sorted(list_renamed or list_ruled)


def removed_files(
    path_root: pathlib.Path,
    *,
    path_blueprintx_root: pathlib.Path,
    str_commit: str,
    str_tier: str,
    dict_now: dict[str, str],
) -> dict[str, list[str]] | None:
    """Find files the template shipped at the stamped commit, no longer ships, and the project has.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time.
    str_tier : str
        The project's stamped tier.
    dict_now : dict[str, str]
        The current copy list, project-relative path to checkout-relative source.

    Returns
    -------
    dict[str, list[str]] or None
            Removed project-relative path to its successors (empty for plain ``removed``),
            sorted; ``None`` when the stamped commit has no copy list to compare against.
    """
    dict_then = stamped_sources(
        path_blueprintx_root,
        str_commit=str_commit,
        str_tier=str_tier,
        bool_roster=bool(review_bot_roster_enabled(path_root)),
        bool_offline=is_offline_project(path_root),
    )
    if not dict_then:
        return None
    if any(k.startswith(_PLACEHOLDER_PREFIX) for k in dict_then):
        dict_then = resolve_placeholder(dict_then, path_root=path_root)
    dict_renamed = renamed_sources(path_blueprintx_root, str_commit=str_commit)
    return {
        str_rel: _successors(
            str_rel, str_src=str_src, dict_renamed=dict_renamed, dict_now=dict_now
        )
        for str_rel, str_src in sorted(dict_then.items())
        if str_rel not in dict_now and (path_root / str_rel).is_file()
    }


def removed_section(
    path_root: pathlib.Path,
    *,
    path_blueprintx_root: pathlib.Path,
    str_commit: str,
    str_tier: str,
    dict_now: dict[str, str],
) -> tuple[list[str], bool | None]:
    """Render the removed-file section, or say loudly why it could not be computed.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time, known to the checkout.
    str_tier : str
        The project's stamped tier.
    dict_now : dict[str, str]
        The current copy list, project-relative path to checkout-relative source.

    Returns
    -------
    tuple of (list of str, bool or None)
            The lines to print and whether any file was found (``None`` when not checked).
    """
    dict_removed = removed_files(
        path_root,
        path_blueprintx_root=path_blueprintx_root,
        str_commit=str_commit,
        str_tier=str_tier,
        dict_now=dict_now,
    )
    if dict_removed is None:
        return [
            f"SKIPPED removed-file check: the scaffold at the stamped blueprintx_commit "
            f"({str_commit}) cannot list its copies (it predates --list-copies, or the export "
            f"failed). This run proves nothing about files the template removed."
        ], None
    list_lines = [
        f"🔁 replaced by {', '.join(list_succ)}: {str_rel}"
        if list_succ
        else f"🗑️ removed: {str_rel}"
        for str_rel, list_succ in dict_removed.items()
    ]
    if list_lines:
        list_lines.append(
            f"\n{len(list_lines)} file(s) the template no longer ships are still in the "
            f"project. They are left in place; deleting one is a human decision."
        )
    return list_lines, bool(dict_removed)


def _report_removed(
    path_root: pathlib.Path,
    *,
    path_blueprintx_root: pathlib.Path,
    str_tier: str,
    dict_now: dict[str, str],
) -> bool | None:
    """Print the removed-file section when there is a usable stamped commit.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx_root : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.
    dict_now : dict[str, str]
        The current copy list, project-relative path to checkout-relative source.

    Returns
    -------
    bool or None
            ``True`` when removed files were found, ``False`` when none, ``None`` when not
            checked (the content section already said why when the commit is unusable).
    """
    str_commit = read_scaffold_commit(path_root)
    if str_commit is None:
        return None
    if not commit_known(path_blueprintx_root, str_commit=str_commit):
        print(
            f"SKIPPED removed-file check: the scaffold_commit ({str_commit}) is not in "
            f"{path_blueprintx_root}. This run proves nothing about files the template removed."
        )
        return None
    list_lines, bool_found = removed_section(
        path_root,
        path_blueprintx_root=path_blueprintx_root,
        str_commit=str_commit,
        str_tier=str_tier,
        dict_now=dict_now,
    )
    list(map(print, list_lines))
    return bool_found


def _parse_args(list_argv: list) -> tuple[pathlib.Path, pathlib.Path | None]:
    """Parse ``--root`` and ``--blueprintx-root`` out of argv, with env-var fallbacks.

    Parameters
    ----------
    list_argv : list
        Raw CLI arguments (``sys.argv[1:]``).
        Items: ``str``.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path or None)
            The project root (defaults to cwd) and the BlueprintX checkout root (defaults to
            ``BLUEPRINTX_TEMPLATE_ROOT`` in the environment, or ``None`` when unset).
    """
    cls_parser = argparse.ArgumentParser(description="Report template drift.")
    cls_parser.add_argument("--root", default=None)
    cls_parser.add_argument(
        "--blueprintx-root", default=os.environ.get("BLUEPRINTX_TEMPLATE_ROOT")
    )
    cls_args = cls_parser.parse_args(list_argv)
    path_root = pathlib.Path(cls_args.root).resolve() if cls_args.root else pathlib.Path.cwd()
    path_blueprintx = (
        pathlib.Path(cls_args.blueprintx_root).resolve() if cls_args.blueprintx_root else None
    )
    return path_root, path_blueprintx


def _report_missing(str_tier: str, *, list_missing: list, int_total: int) -> None:
    """Print the drift report body for a non-empty ``list_missing``.

    Parameters
    ----------
    str_tier : str
        The project's stamped tier name.
    list_missing : list
        Sorted relative paths the template ships that the project lacks.
        Items: ``str``.
    int_total : int
        How many paths were required in total (for the trailing summary line).

    Returns
    -------
    None
    """
    print(
        f"Template drift detected for tier '{str_tier}' — the template ships these paths and "
        f"this project does not have them:\n"
    )
    for str_rel in list_missing:
        print(f"➖ {str_rel}")
    print(
        f"\n{len(list_missing)} of {int_total} required path(s) missing. This is a REPORT, not "
        f"a gate — a project may have removed one of these on purpose; a human decides whether "
        f"to backfill it."
    )


def real_package(path_root: pathlib.Path) -> str | None:
    """Return the project's import package, or ``None`` when it cannot be told for certain.

    The first ``[tool.poetry] packages`` entry that is ``from = "src"`` wins; without one, the
    single directory under ``src/`` that holds an ``__init__.py`` does. Two candidates, none, or
    an unreadable pyproject is ``None`` — the name is never guessed.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.

    Returns
    -------
    str or None
            The import package name under ``src/``, or ``None``.
    """
    try:
        dict_toml = tomllib.loads((path_root / "pyproject.toml").read_text(encoding="utf-8"))
        list_packages = dict_toml.get("tool", {}).get("poetry", {}).get("packages", [])
    except (OSError, ValueError, AttributeError):
        list_packages = []
    list_declared = [
        d["include"]
        for d in (list_packages if isinstance(list_packages, list) else [])
        if isinstance(d, dict)
        and isinstance(d.get("include"), str)
        and pathlib.PurePosixPath(str(d.get("from", ""))) == pathlib.PurePosixPath("src")
        and d["include"].isidentifier()
    ]
    if list_declared:
        return list_declared[0] if (path_root / "src" / list_declared[0]).is_dir() else None
    path_src = path_root / "src"
    list_found = (
        sorted(
            p.name
            for p in path_src.iterdir()
            if p.name.isidentifier() and (p / "__init__.py").is_file()
        )
        if path_src.is_dir()
        else []
    )
    return list_found[0] if len(list_found) == 1 else None


def _map_placeholder_package(dict_sources: dict[str, str], *, str_package: str) -> dict[str, str]:
    """Rename the template's ``src/project/`` destinations to ``src/<str_package>/``.

    Parameters
    ----------
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative source, as the dry run printed it.
    str_package : str
        The project's real import package.

    Returns
    -------
    dict[str, str]
            The same map with placeholder-package keys renamed; sources are untouched, so the
            merge base is still read from the template's own path.
    """
    str_real = f"src/{str_package}/"
    return {
        (str_real + k[len(_PLACEHOLDER_PREFIX) :] if k.startswith(_PLACEHOLDER_PREFIX) else k): v
        for k, v in dict_sources.items()
    }


def resolve_placeholder(
    dict_sources: dict[str, str], *, path_root: pathlib.Path, bool_warn: bool = False
) -> dict[str, str]:
    """Map ``src/project/`` to the real package, or drop those paths when it is unknown.

    Only the placeholder paths depend on the package name, so an unknown name leaves them out
    and every other managed file is still handled.

    Parameters
    ----------
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative source.
    path_root : pathlib.Path
        The project root.
    bool_warn : bool
        Print a warning when the package cannot be determined.

    Returns
    -------
    dict[str, str]
            The map with placeholder paths renamed, or removed when the package is unknown.
    """
    str_package = real_package(path_root)
    if str_package is not None:
        return _map_placeholder_package(dict_sources, str_package=str_package)
    if bool_warn:
        print(
            f"WARNING: the template ships a placeholder package ({_PLACEHOLDER_PREFIX}) but the "
            f"real package under {path_root}/src could not be determined — set [tool.poetry] "
            f"packages in pyproject.toml, or leave exactly one package under src/. Every "
            f"{_PLACEHOLDER_PREFIX}** file was left out; the rest was handled as usual."
        )
    return {k: v for k, v in dict_sources.items() if not k.startswith(_PLACEHOLDER_PREFIX)}


def scaffold_rewrites(
    path_root: pathlib.Path, *, path_blueprintx: pathlib.Path, str_tier: str
) -> tuple[dict[str, list[str]], dict[str, set[str]]]:
    """Read the project's rewrites and deliveries, with the real package name put in.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.

    Returns
    -------
    tuple of (dict, dict)
            Project-relative path to its ``sed -E`` expressions, and every delivered source to
            its project-relative destinations. With an unknown package the placeholder names
            are left as the dry run printed them.
    """
    _, dict_rewrites, dict_known = _listing(
        path_blueprintx,
        str_tier=str_tier,
        bool_roster=bool(review_bot_roster_enabled(path_root)),
        bool_offline=is_offline_project(path_root),
    )
    str_package = real_package(path_root)
    if str_package is None:
        return dict_rewrites, dict_known
    str_internal = f"{str_package}._internal"
    dict_mapped = {
        str_rel: [str_expr.replace(_PACKAGE_PREFIX, str_internal) for str_expr in list_expr]
        for str_rel, list_expr in _map_placeholder_package(
            dict_rewrites, str_package=str_package
        ).items()
    }
    return dict_mapped, {
        str_src: set(_map_placeholder_package(dict.fromkeys(set_dst, ""), str_package=str_package))
        for str_src, set_dst in dict_known.items()
    }


def _changed_sources(
    path_blueprintx: pathlib.Path, *, str_commit: str, str_tier: str
) -> list[str]:
    """List the template files added or modified since ``str_commit`` that a tier can receive.

    Parameters
    ----------
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The merge base, known to the checkout.
    str_tier : str
        The project's stamped tier.

    Returns
    -------
    list of str
            Checkout-relative paths, as git sorts them.

    Raises
    ------
    subprocess.CalledProcessError
            If git cannot compare, since an empty answer would read as "nothing changed".
    """
    cls_git = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_blueprintx), "diff", "--no-renames", "--name-only", "-z"]  # noqa: S607
        + ["--diff-filter=AM", str_commit, "--", _COMMON_TEMPLATE_RELPATH.as_posix()]
        + ["templates/common", f"templates/{str_tier}", "bin/ci"],
        capture_output=True,
        encoding="utf-8",
        check=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    return [str_src for str_src in cls_git.stdout.split("\0") if str_src]


def _project_files(path_root: pathlib.Path) -> list[pathlib.PurePosixPath]:
    """List the project's files, leaving out environments and build output.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.

    Returns
    -------
    list of pathlib.PurePosixPath
            Project-relative paths.
    """
    list_found: list[pathlib.PurePosixPath] = []
    for str_dir, list_dirs, list_names in os.walk(path_root):
        list_dirs[:] = [str_name for str_name in list_dirs if str_name not in _SKIPPED_DIRS]
        path_rel = pathlib.PurePosixPath(pathlib.Path(str_dir).relative_to(path_root).as_posix())
        list_found += [path_rel / str_name for str_name in list_names]
    return list_found


def _same_place_files(
    str_src: str,
    *,
    list_files: list[pathlib.PurePosixPath],
    cls_names: collections.Counter,
) -> list[str]:
    """Guess the project copies of a template file that no scaffold copy names.

    A file name that only one template file has matches wherever the project keeps it; a
    repeated one (``README.md``, ``__init__.py``) also needs the same parent directory name.

    Parameters
    ----------
    str_src : str
        Checkout-relative template source under ``templates/<root>/``.
    list_files : list of pathlib.PurePosixPath
        The project's files.
    cls_names : collections.Counter
        How many template files carry each name.

    Returns
    -------
    list of str
            Project-relative paths.
    """
    path_src = pathlib.PurePosixPath(*pathlib.PurePosixPath(str_src).parts[2:])
    str_name = path_src.name.removesuffix(".tmpl")
    bool_anywhere = cls_names[str_name] == 1 or "rendered" in path_src.parts
    return [
        str(path_file)
        for path_file in list_files
        if path_file.name == str_name
        and (bool_anywhere or path_file.parent.name == path_src.parent.name)
    ]


def not_compared(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    str_commit: str,
    str_tier: str,
    dict_sources: dict[str, str],
    dict_known: dict[str, set[str]],
) -> list[tuple[str, str]]:
    """List project files whose template file changed and is not compared.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The merge base, known to the checkout.
    str_tier : str
        The project's stamped tier.
    dict_sources : dict[str, str]
        What is compared: project-relative path to checkout-relative source.
    dict_known : dict[str, set[str]]
        Every source the scaffold delivers, to its project-relative destinations.

    Returns
    -------
    list of tuple of (str, str)
            ``(project path, template source)`` pairs, sorted.
    """
    list_files = _project_files(path_root)
    cls_names = collections.Counter(
        pathlib.PurePosixPath(str_rel).name.removesuffix(".tmpl")
        for path_dir in _template_roots(path_blueprintx, str_tier=str_tier)
        if path_dir.is_dir()
        for str_rel in _template_files(path_blueprintx, path_dir=path_dir)
    )
    set_changed = set(_changed_sources(path_blueprintx, str_commit=str_commit, str_tier=str_tier))
    set_pairs: set[tuple[str, str]] = set()
    for str_src in set_changed - set(dict_sources.values()):
        if str_src in dict_known:
            list_found = [k for k in dict_known[str_src] if (path_root / k).is_file()]
        elif str_src.startswith("templates/"):
            list_guessed = _same_place_files(str_src, list_files=list_files, cls_names=cls_names)
            list_found = [str_rel for str_rel in list_guessed if str_rel not in dict_sources]
        else:
            list_found = []
        set_pairs |= {(str_rel, str_src) for str_rel in list_found}
    return sorted(set_pairs)


def unmapped_relpaths(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    str_tier: str,
    str_commit: str | None = None,
) -> list[str]:
    """List the placeholder-package files that no comparison can cover.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.
    str_commit : str or None
        When given, keep only the files the template changed since that commit.

    Returns
    -------
    list of str
            Template paths under ``src/project/``, sorted; empty when the real package is known.
    """
    if real_package(path_root) is not None:
        return []
    dict_all = required_sources(
        path_blueprintx, str_tier=str_tier, bool_roster=bool(review_bot_roster_enabled(path_root))
    )
    return sorted(
        k
        for k, str_src in dict_all.items()
        if k.startswith(_PLACEHOLDER_PREFIX)
        and (
            str_commit is None
            or (path_blueprintx / str_src).is_file()
            and base_blob(path_blueprintx, str_commit=str_commit, str_src=str_src)
            != fold_crlf((path_blueprintx / str_src).read_bytes())
        )
    )


def _unknown_tier_skip(path_blueprintx: pathlib.Path, *, str_tier: str) -> str | None:
    """Say why a stamped tier is refused: it must name a directory of ``templates/``.

    Parameters
    ----------
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The tier read from the project's stamp, which is later joined into paths.

    Returns
    -------
    str or None
            The SKIPPED message, or ``None`` when the tier is a template directory.
    """
    if str_tier in {p.name for p in (path_blueprintx / "templates").glob("*") if p.is_dir()}:
        return None
    return (
        f"SKIPPED: the stamped tier {str_tier!r} is not a directory under "
        f"{path_blueprintx}/templates. This run proves nothing about drift."
    )


def managed_sources(
    path_root: pathlib.Path, *, path_blueprintx: pathlib.Path | None
) -> tuple[str, dict[str, str], str | None]:
    """Resolve the project's tier and the template-managed paths, or say why it cannot.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path or None
        Root of a BlueprintX checkout, or ``None`` when none was given.

    Returns
    -------
    tuple[str, dict[str, str], str | None]
            The stamped tier, the project-relative path to checkout-relative source map and,
            when nothing can be compared, the SKIPPED message to print (the map is then empty).
    """
    str_tier = read_tier(path_root)
    if str_tier is None:
        return (
            "",
            {},
            (
                f"SKIPPED: no {_PROVENANCE_FILENAME} at {path_root} — nothing to check. Either "
                f"this tree was not scaffolded by BlueprintX (this repo, run over itself, always "
                f"takes this path), or it predates provenance stamping (blueprintx#109). This "
                f"run proves nothing about drift."
            ),
        )
    if path_blueprintx is None or not path_blueprintx.exists():
        return (
            str_tier,
            {},
            (
                f"SKIPPED: tier is '{str_tier}' but no BlueprintX checkout is available to "
                f"compare against — pass --blueprintx-root or set BLUEPRINTX_TEMPLATE_ROOT. This "
                f"run proves nothing about drift."
            ),
        )
    str_skip = _unknown_tier_skip(path_blueprintx, str_tier=str_tier)
    if str_skip is not None:
        return str_tier, {}, str_skip
    dict_sources = required_sources(
        path_blueprintx,
        str_tier=str_tier,
        bool_roster=bool(review_bot_roster_enabled(path_root)),
        bool_offline=is_offline_project(path_root),
    )
    if is_offline_project(path_root):
        dict_sources = {k: v for k, v in dict_sources.items() if not k.startswith(".github/")}
    if not dict_sources:
        return (
            str_tier,
            {},
            (
                f"SKIPPED: found no required paths under {path_blueprintx} — the scaffold entry "
                f"for tier '{str_tier}' is missing there, or its --list-copies dry run failed or "
                f"printed nothing (bash is also required). This run proves nothing about drift, "
                f"and is NOT the same as a clean comparison."
            ),
        )
    if any(k.startswith(_PLACEHOLDER_PREFIX) for k in dict_sources):
        dict_sources = resolve_placeholder(dict_sources, path_root=path_root, bool_warn=True)
    if not dict_sources:
        return (
            str_tier,
            {},
            (
                f"SKIPPED: every required path is under {_PLACEHOLDER_PREFIX} and the real "
                f"package under {path_root}/src is unknown. This run proves nothing about drift."
            ),
        )
    return str_tier, dict_sources, None


def main(list_argv: list) -> int:
    """Report template drift for the project at ``--root``. Always returns 0 (a reporter).

    Parameters
    ----------
    list_argv : list
        CLI arguments (``sys.argv[1:]``).
        Items: ``str``.

    Returns
    -------
    int
            Always 0 — see the module docstring for why this never gates.
    """
    path_root, path_blueprintx = _parse_args(list_argv)
    str_tier, dict_sources, str_skip = managed_sources(path_root, path_blueprintx=path_blueprintx)
    if str_skip is not None:
        print(str_skip)
        return 0

    list_missing = missing_relpaths(path_root, set_required=set(dict_sources))
    if list_missing:
        _report_missing(str_tier, list_missing=list_missing, int_total=len(dict_sources))
    bool_content_drift = _report_content(
        path_root,
        path_blueprintx_root=path_blueprintx,
        dict_sources=dict_sources,
        dict_rewrites=scaffold_rewrites(
            path_root, path_blueprintx=path_blueprintx, str_tier=str_tier
        )[0],
    )
    bool_removed = _report_removed(
        path_root, path_blueprintx_root=path_blueprintx, str_tier=str_tier, dict_now=dict_sources
    )
    if not (list_missing or bool_content_drift or bool_removed):
        list_unmapped = unmapped_relpaths(
            path_root, path_blueprintx=path_blueprintx, str_tier=str_tier
        )
        bool_all_checked = (
            bool_content_drift is False and bool_removed is False and not list_unmapped
        )
        str_note = "" if bool_all_checked else " (not every check ran)"
        print(
            f"No template drift detected — {len(dict_sources)} required path(s) present{str_note}."
        )
    return 0


if __name__ == "__main__":
    use_utf8_streams()
    sys.exit(main(sys.argv[1:]))
