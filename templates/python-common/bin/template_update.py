"""Bring template fixes into a scaffolded project with a three-way merge (blueprintx#872).

``check_template_drift.py`` only reports. This script acts on the same base/ours/theirs data:
base is the template file at the stamped ``blueprintx_commit``, theirs is the file in the
BlueprintX checkout now, ours is the project's file. Per template-managed path:

- the project file is missing: add it;
- the project file equals base: fast-forward to theirs;
- the project edited it: ``git merge-file`` base/ours/theirs. A clean merge is written, a
  conflict is written with markers and listed. A local edit is never overwritten silently.

Dry run by default. ``--apply`` creates ``chore/template-update-<short-sha>`` (never the
current branch), writes the files and rewrites ``blueprintx_commit`` in the stamp only when
every file applied cleanly. Nothing is committed. A conflict or an unmergeable file makes
``--apply`` exit 1; a self-skip (no stamp, no checkout, no usable commit) prints why and
exits 0, like the reporter. Files the template shipped at the stamped commit and no longer
ships are listed, with their successor, in both modes and never deleted. A file the
scaffold delivered and the project deleted is not added back, and a changed template file
that is not compared is listed; neither holds the stamp back. Rationale:
``docs/template-updates.md``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING

import check_template_drift as drift


if TYPE_CHECKING:
    import sqlite3


_MAX_CONFLICTS = 127
_BRANCH_PREFIX = "chore/template-update-"
_BLOCKING = frozenset({"conflict", "error"})
_LABELS = {
    "add": "➕ add:",
    "fast_forward": "⬆️ fast-forward:",
    "merged": "🔀 merged cleanly:",
    "conflict": "⚠️ conflict (markers written):",
    "error": "❌ unmergeable (left untouched):",
}
_RE_STAMP_COMMIT = re.compile(r"^blueprintx_commit:.*$", re.MULTILINE)
_RE_MARKERS = re.compile(r"^(<<<<<<< |>>>>>>> )", re.MULTILINE)


def _git_env() -> dict[str, str]:
    """Return the environment without the ``GIT_*`` variables a hook may have exported.

    Returns
    -------
    dict[str, str]
            A copy of ``os.environ`` that cannot redirect git at another repository.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def merge_three_way(
    bytes_ours: bytes, *, bytes_base: bytes, bytes_theirs: bytes
) -> tuple[bytes | None, int]:
    """Merge two edits of one base with ``git merge-file``.

    Parameters
    ----------
    bytes_ours : bytes
        The project's content.
    bytes_base : bytes
        The template content at the stamped commit.
    bytes_theirs : bytes
        The template content now.

    Returns
    -------
    tuple of (bytes or None, int)
            The merged content (with conflict markers when there are conflicts) and the number
            of conflicts; ``(None, -1)`` when git could not merge the files.
    """
    with tempfile.TemporaryDirectory() as str_dir:
        path_dir = pathlib.Path(str_dir)
        (path_dir / "ours").write_bytes(bytes_ours)
        (path_dir / "base").write_bytes(bytes_base)
        (path_dir / "theirs").write_bytes(bytes_theirs)
        cls_run = subprocess.run(  # noqa: S603
            ["git", "merge-file", "-p", "-L", "ours", "-L", "base", "-L", "template"]  # noqa: S607
            + ["ours", "base", "theirs"],
            cwd=path_dir,
            capture_output=True,
            check=False,
            env=_git_env(),
        )
    if cls_run.returncode > _MAX_CONFLICTS:
        return None, -1
    return cls_run.stdout, cls_run.returncode


def _in_project_eol(bytes_new: bytes, *, bytes_raw: bytes) -> bytes:
    """Return ``bytes_new`` in the line endings of a project file, when that file is all CRLF.

    Parameters
    ----------
    bytes_new : bytes
        The content about to be written.
    bytes_raw : bytes
        The project file as it is on disk.

    Returns
    -------
    bytes
        ``bytes_new`` with CRLF endings when every line of ``bytes_raw`` ends in CRLF, else
        ``bytes_new`` unchanged (an LF, mixed or binary file is left as it was).
    """
    int_crlf = bytes_raw.count(b"\r\n")
    if int_crlf and int_crlf == bytes_raw.count(b"\n") and b"\0" not in bytes_raw:
        return drift.fold_crlf(bytes_new).replace(b"\n", b"\r\n")
    return bytes_new


def plan_file(
    path_project_file: pathlib.Path,
    *,
    path_theirs: pathlib.Path,
    bytes_base: bytes | None,
    list_expressions: tuple[str, ...] = (),
) -> tuple[str, bytes | None]:
    """Decide what to do with one template-managed file.

    Parameters
    ----------
    path_project_file : pathlib.Path
        The project's copy, which may not exist.
    path_theirs : pathlib.Path
        The template file in the current checkout.
    bytes_base : bytes or None
        The template file at the stamped commit; ``None`` when it did not exist then.
    list_expressions : tuple of str
        Rewrites the scaffold applies, done to both template sides before comparing.

    Returns
    -------
    tuple of (str, bytes or None)
            ``(action, new content)``. The action is ``same``, ``add``, ``fast_forward``,
            ``merged``, ``conflict`` or ``error``; the content is ``None`` for ``same`` and
            ``error``.
    """
    list_rewrites = list(list_expressions)
    bytes_theirs = drift.rewrite(path_theirs.read_bytes(), list_expressions=list_rewrites)
    bytes_base = drift.rewrite(bytes_base, list_expressions=list_rewrites)
    if not path_project_file.is_file():
        return "add", bytes_theirs
    bytes_raw = path_project_file.read_bytes()
    bytes_ours = drift.fold_crlf(bytes_raw)
    bytes_new = drift.fold_crlf(bytes_theirs)
    if bytes_new in {bytes_ours, bytes_base}:
        return "same", None
    if bytes_ours == bytes_base:
        return "fast_forward", _in_project_eol(bytes_theirs, bytes_raw=bytes_raw)
    bytes_merged, int_conflicts = merge_three_way(
        bytes_ours, bytes_base=bytes_base or b"", bytes_theirs=bytes_new
    )
    if bytes_merged is None:
        return "error", None
    bytes_merged = _in_project_eol(bytes_merged, bytes_raw=bytes_raw)
    return ("conflict" if int_conflicts else "merged"), bytes_merged


def build_plan(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    str_commit: str,
    dict_sources: dict[str, str],
    dict_rewrites: dict[str, list[str]] | None = None,
) -> dict[str, tuple[str, bytes | None]]:
    """Plan every template-managed file that is not already identical to the template.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The commit stamped at scaffold time (the merge base).
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.
    dict_rewrites : dict[str, list[str]] or None
        Project-relative path to the scaffold's rewrites of it.

    Returns
    -------
    dict[str, tuple[str, bytes | None]]
            Project-relative path to ``(action, new content)``, sorted, without ``same``. A
            source the copy list names but the checkout lacks is an ``error``, so it blocks the
            stamp instead of being skipped.
    """
    dict_plan = {
        str_rel: plan_file(
            path_root / str_rel,
            path_theirs=path_blueprintx / str_src,
            bytes_base=drift.base_blob(path_blueprintx, str_commit=str_commit, str_src=str_src),
            list_expressions=tuple((dict_rewrites or {}).get(str_rel, ())),
        )
        if (path_blueprintx / str_src).is_file()
        else ("error", None)
        for str_rel, str_src in sorted(dict_sources.items())
    }
    return {k: v for k, v in dict_plan.items() if v[0] != "same"}


def _head(path_blueprintx: pathlib.Path, *, bool_short: bool) -> str | None:
    """Return the checkout's HEAD commit, abbreviated or full.

    Parameters
    ----------
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    bool_short : bool
        Abbreviate the commit.

    Returns
    -------
    str or None
            The commit, or ``None`` when git cannot answer.
    """
    list_argv = ["git", "-C", str(path_blueprintx), "rev-parse"]
    list_argv += ["--short=10", "HEAD"] if bool_short else ["HEAD"]
    cls_run = subprocess.run(  # noqa: S603
        list_argv, capture_output=True, encoding="utf-8", check=False, env=_git_env()
    )
    str_out = cls_run.stdout.strip()
    return str_out if cls_run.returncode == 0 and str_out else None


def _print_plan(dict_plan: dict[str, tuple[str, bytes | None]]) -> None:
    """Print one line per planned file.

    Parameters
    ----------
    dict_plan : dict[str, tuple[str, bytes | None]]
        The result of :func:`build_plan`.

    Returns
    -------
    None
    """
    for str_rel, (str_action, _) in dict_plan.items():
        print(f"{_LABELS[str_action]} {str_rel}")


def _write_plan(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    dict_plan: dict,
    dict_sources: dict[str, str],
) -> None:
    """Write every planned file that has content; an added file takes the template's mode.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    dict_plan : dict
        The plan to write.
        Maps ``str`` to ``(str, bytes or None)``.
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.

    Returns
    -------
    None
    """
    for str_rel, (str_action, bytes_new) in dict_plan.items():
        if bytes_new is None:
            continue
        path_file = path_root / str_rel
        path_file.parent.mkdir(parents=True, exist_ok=True)
        path_file.write_bytes(bytes_new)
        if str_action == "add":
            shutil.copymode(path_blueprintx / dict_sources[str_rel], path_file)


def _has_markers(path_file: pathlib.Path) -> bool:
    """Return whether a file still holds ``git merge-file`` conflict markers.

    Parameters
    ----------
    path_file : pathlib.Path
        The project file to inspect.

    Returns
    -------
    bool
            ``True`` when a marker line is present.
    """
    return bool(_RE_MARKERS.search(path_file.read_text(encoding="utf-8", errors="replace")))


def _attempts_file(path_root: pathlib.Path, *, str_branch: str) -> pathlib.Path:
    """Locate the record of the files already written, kept inside the git directory.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    str_branch : str
        The update branch; each one has its own record.

    Returns
    -------
    pathlib.Path
            A per-worktree path that git never lists as a project change.

    Raises
    ------
    subprocess.CalledProcessError
        If git cannot answer.
    """
    str_record = f"template-update-merges-{str_branch.replace('/', '-')}"
    cls_run = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_root), "rev-parse", "--git-path", str_record],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        check=True,
        env=_git_env(),
    )
    return path_root / cls_run.stdout.strip()


def _attempted_merges(path_attempts: pathlib.Path) -> set[str] | None:
    """Read the files earlier runs wrote on this branch.

    Parameters
    ----------
    path_attempts : pathlib.Path
        The result of :func:`_attempts_file`.

    Returns
    -------
    set of str or None
            Project-relative paths; ``None`` when there is no record for this branch, so a
            resolution made by hand cannot be told from a file that was never written.
    """
    if not path_attempts.is_file():
        return None
    return set(path_attempts.read_text(encoding="utf-8").splitlines())


def _record_merges(path_attempts: pathlib.Path, *, set_merges: set[str]) -> None:
    """Replace the record in one step, so an interrupted write keeps the old one.

    Parameters
    ----------
    path_attempts : pathlib.Path
        The result of :func:`_attempts_file`.
    set_merges : set[str]
        Every file written on the branch so far.

    Returns
    -------
    None
    """
    path_new = path_attempts.with_name(f"{path_attempts.name}.new")
    path_new.write_text(
        "".join(f"{str_rel}\n" for str_rel in sorted(set_merges)), encoding="utf-8"
    )
    path_new.replace(path_attempts)


def _digest(path_file: pathlib.Path) -> str:
    """Return a fingerprint of a file's content, or ``missing``.

    Parameters
    ----------
    path_file : pathlib.Path
        The project file.

    Returns
    -------
    str
            The SHA-256 hex digest.
    """
    if not path_file.is_file():
        return "missing"
    return hashlib.sha256(path_file.read_bytes()).hexdigest()


def _save_originals(
    path_originals: pathlib.Path,
    *,
    path_root: pathlib.Path,
    list_new: list[str],
    bool_resume: bool,
) -> dict[str, str]:
    """Record what each file held before the update first wrote it.

    Parameters
    ----------
    path_originals : pathlib.Path
        The record beside the merge record.
    path_root : pathlib.Path
        The project root.
    list_new : list of str
        Files about to be written.
    bool_resume : bool
        Keep the entries of the earlier runs on this branch.

    Returns
    -------
    dict[str, str]
            Project-relative path to its fingerprint before the update.
    """
    dict_originals: dict[str, str] = {}
    if bool_resume and path_originals.is_file():
        list_lines = path_originals.read_text(encoding="utf-8").splitlines()
        dict_originals = dict(str_line.split("\t", 1)[::-1] for str_line in list_lines)
    dict_originals = {k: _digest(path_root / k) for k in list_new} | dict_originals
    path_originals.write_text(
        "".join(f"{v}\t{k}\n" for k, v in sorted(dict_originals.items())), encoding="utf-8"
    )
    return dict_originals


def _warn_if_restored(path_root: pathlib.Path, *, dict_originals: dict[str, str]) -> None:
    """Warn when every file the update wrote holds its old content again.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    dict_originals : dict[str, str]
        The result of :func:`_save_originals`.

    Returns
    -------
    None
    """
    if dict_originals and all(_digest(path_root / k) == v for k, v in dict_originals.items()):
        print(
            "\nWARNING: every file this update wrote is back to its original content, so "
            "blueprintx_commit moves with no template change applied. To take the changes, "
            "discard this branch and run the update again."
        )


def _blocked(
    path_root: pathlib.Path, *, dict_plan: dict, bool_resume: bool, set_written: set[str]
) -> list[str]:
    """List the files that still need a human.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    dict_plan : dict
        The plan.
        Maps ``str`` to ``(str, bytes or None)``.
    bool_resume : bool
        Whether this run continues an earlier one on the same branch.
    set_written : set[str]
        Every file this run and the earlier ones wrote on this branch.

    Returns
    -------
    list of str
            On a fresh run, every conflict or error. On a resumed run, every error and every
            written file that still holds markers, in the plan or not, since the package
            mapping may have moved in between. A file the update never wrote is not read.
    """
    if not bool_resume:
        return [k for k, v in dict_plan.items() if v[0] in _BLOCKING]
    set_errors = {k for k, v in dict_plan.items() if v[0] == "error"}
    set_present = {str_rel for str_rel in set_written if (path_root / str_rel).is_file()}
    return sorted(set_errors | {k for k in set_present if _has_markers(path_root / k)})


def _current_branch(path_root: pathlib.Path) -> str:
    """Return the branch checked out in the project.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.

    Returns
    -------
    str
            The branch name, empty on a detached HEAD or when git cannot answer.
    """
    cls_run = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_root), "branch", "--show-current"],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        check=False,
        env=_git_env(),
    )
    return cls_run.stdout.strip()


def _enter_branch(path_root: pathlib.Path, *, str_branch: str) -> bool | None:
    """Create the update branch, or recognise that it is already checked out.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    str_branch : str
        The update branch name.

    Returns
    -------
    bool or None
            ``True`` when resuming on an existing checkout of the branch, ``False`` when it
            was just created, ``None`` (after printing why) when neither is possible.
    """
    if _current_branch(path_root) == str_branch:
        return True
    cls_switch = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_root), "switch", "-c", str_branch],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        check=False,
        env=_git_env(),
    )
    if cls_switch.returncode != 0:
        print(f"ERROR: cannot create branch {str_branch}: {cls_switch.stderr.strip()}")
        return None
    return False


def _checkout_dirty(path_blueprintx: pathlib.Path) -> bool:
    """Return whether the BlueprintX checkout has tracked or untracked changes.

    The merge base is read from history but "theirs" from the working tree, so a dirty
    checkout would deliver text that no commit holds and then stamp that commit.

    Parameters
    ----------
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.

    Returns
    -------
    bool
            ``True`` when ``status --porcelain`` prints anything or git cannot answer.
    """
    cls_run = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_blueprintx), "status", "--porcelain"],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        check=False,
        env=_git_env(),
    )
    return cls_run.returncode != 0 or bool(cls_run.stdout.strip())


def _print_missing_record(
    path_root: pathlib.Path, *, path_blueprintx: pathlib.Path, str_branch: str
) -> None:
    """Say how to restart an update whose branch has no record of the files written.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_branch : str
        The update branch.

    Returns
    -------
    None
    """
    path_script = path_blueprintx / "templates" / "python-common" / "bin" / "template_update.py"
    print(
        f"ERROR: there is no record of the files already written on {str_branch} (an older "
        f"updater wrote them, or the record is gone), so nothing was changed. To restart:\n"
        f"  1. commit your work there and rename the branch: git branch -m saved-update\n"
        f"  2. switch back to your own branch\n"
        f'  3. python -B "{path_script}" --root "{path_root}" '
        f'--blueprintx-root "{path_blueprintx}" --apply\n'
        f"  4. bring your resolutions back (git show saved-update:<file>) and run it again"
    )


def _move_stamp(path_root: pathlib.Path, *, str_commit: str) -> None:
    """Point ``blueprintx_commit`` at the applied commit, keeping ``scaffold_commit``.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    str_commit : str
        Full sha of the checkout that was applied.

    Returns
    -------
    None
    """
    path_stamp = path_root / drift._PROVENANCE_FILENAME
    str_stamp = path_stamp.read_text(encoding="utf-8")
    str_scaffold = drift.read_scaffold_commit(path_root)
    if str_scaffold and "scaffold_commit:" not in str_stamp:
        str_stamp = f"{str_stamp.rstrip()}\nscaffold_commit: {str_scaffold}\n"
    str_new = _RE_STAMP_COMMIT.sub(f"blueprintx_commit: {str_commit}", str_stamp)
    path_stamp.write_text(str_new, encoding="utf-8")


def _write_unattempted(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    dict_plan: dict,
    dict_sources: dict[str, str],
    set_attempted: set[str],
    path_attempts: pathlib.Path,
    bool_resume: bool,
) -> tuple[set[str], dict[str, str]]:
    """Write the planned files no earlier run wrote, after recording what they held.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    dict_plan : dict
        The plan.
        Maps ``str`` to ``(str, bytes or None)``.
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.
    set_attempted : set[str]
        Files an earlier run wrote on this branch.
    path_attempts : pathlib.Path
        The merge record of the branch.
    bool_resume : bool
        Whether this run continues an earlier one on the same branch.

    Returns
    -------
    tuple[set[str], dict[str, str]]
            Every file written on the branch so far and, on a resumed run only, the result
            of :func:`_save_originals`.
    """
    dict_write = {k: v for k, v in dict_plan.items() if k not in set_attempted}
    list_new = [k for k, v in dict_write.items() if v[1] is not None]
    dict_originals = _save_originals(
        path_attempts.with_name(f"{path_attempts.name}.original"),
        path_root=path_root,
        list_new=list_new,
        bool_resume=bool_resume,
    )
    _write_plan(
        path_root, path_blueprintx=path_blueprintx, dict_plan=dict_write, dict_sources=dict_sources
    )
    set_written = set_attempted | set(list_new)
    _record_merges(path_attempts, set_merges=set_written)
    return set_written, dict_originals if bool_resume else {}


def _apply(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    dict_plan: dict,
    dict_sources: dict[str, str],
) -> int:
    """Enter the update branch, write the plan, and stamp the new commit if all was clean.

    Running it again while the update branch is checked out resumes: a file an earlier run
    wrote is never rewritten, whatever was done to it since, a file that is new to the plan
    (the package mapping changed) is written, and a file counts as resolved once it holds no
    conflict markers.

    A marker in the git directory stands from before the branch is created until every file and
    the record are written. A run that finds it on the update branch was preceded by one
    that stopped half way, so it refuses: what was written is unknown.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    dict_plan : dict
        The result of :func:`build_plan`.
        Maps ``str`` to ``(str, bytes or None)``.
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.

    Returns
    -------
    int
            0 when every file applied cleanly and the stamp moved, otherwise 1.
    """
    str_short = _head(path_blueprintx, bool_short=True)
    str_full = _head(path_blueprintx, bool_short=False)
    if str_short is None or str_full is None:
        print(f"ERROR: cannot read HEAD of {path_blueprintx}; nothing was changed.")
        return 1
    str_branch = f"{_BRANCH_PREFIX}{str_short}"
    path_attempts = _attempts_file(path_root, str_branch=str_branch)
    path_writing = path_attempts.with_name(f"{path_attempts.name}.writing")
    bool_interrupted = path_writing.exists()
    if bool_interrupted and _current_branch(path_root) == str_branch:
        print(
            f"ERROR: an earlier run stopped while writing on {str_branch}, so what it wrote is "
            f"unknown; nothing was changed. Commit everything there, rename the branch "
            f"(git branch -m saved-update), switch back to your own branch and run this again."
        )
        return 1
    path_writing.touch()
    bool_resume = _enter_branch(path_root, str_branch=str_branch)
    if bool_resume is None:
        if not bool_interrupted:
            path_writing.unlink()
        return 1
    set_attempted = _attempted_merges(path_attempts) if bool_resume else set()
    if set_attempted is None:
        path_writing.unlink()
        _print_missing_record(path_root, path_blueprintx=path_blueprintx, str_branch=str_branch)
        return 1
    set_written, dict_originals = _write_unattempted(
        path_root,
        path_blueprintx=path_blueprintx,
        dict_plan=dict_plan,
        dict_sources=dict_sources,
        set_attempted=set_attempted,
        path_attempts=path_attempts,
        bool_resume=bool_resume,
    )
    path_writing.unlink()
    list_blocked = _blocked(
        path_root, dict_plan=dict_plan, bool_resume=bool_resume, set_written=set_written
    )
    if list_blocked:
        print(
            f"\nApplied on branch {str_branch}, but {len(list_blocked)} file(s) need a human; "
            f"blueprintx_commit is unchanged. Resolve the markers, then run this again."
        )
        return 1
    _warn_if_restored(path_root, dict_originals=dict_originals)
    _move_stamp(path_root, str_commit=str_full)
    print(
        f"\nApplied on branch {str_branch}; blueprintx_commit is now {str_full}. "
        f"Review and commit."
    )
    return 0


def _parse_args(list_argv: list) -> tuple[pathlib.Path, pathlib.Path | None, bool]:
    """Parse ``--root``, ``--blueprintx-root`` and ``--apply``.

    Parameters
    ----------
    list_argv : list
        Raw CLI arguments (``sys.argv[1:]``).
        Items: ``str``.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path or None, bool)
            The project root (defaults to cwd), the BlueprintX checkout (defaults to
            ``BLUEPRINTX_TEMPLATE_ROOT``, or ``None``) and whether to apply.
    """
    cls_parser = argparse.ArgumentParser(description="Update template-managed files.")
    cls_parser.add_argument("--root", default=None)
    cls_parser.add_argument(
        "--blueprintx-root", default=os.environ.get("BLUEPRINTX_TEMPLATE_ROOT")
    )
    cls_parser.add_argument("--apply", action="store_true")
    cls_args = cls_parser.parse_args(list_argv)
    path_root = pathlib.Path(cls_args.root).resolve() if cls_args.root else pathlib.Path.cwd()
    path_blueprintx = (
        pathlib.Path(cls_args.blueprintx_root).resolve() if cls_args.blueprintx_root else None
    )
    return path_root, path_blueprintx, cls_args.apply


def main(list_argv: list) -> int:
    """Plan (and with ``--apply``, perform) the update of the project at ``--root``.

    Parameters
    ----------
    list_argv : list
        CLI arguments (``sys.argv[1:]``).
        Items: ``str``.

    Returns
    -------
    int
            0 for a dry run, a self-skip or a clean apply; 1 when ``--apply`` could not finish.
    """
    path_root, path_blueprintx, bool_apply = _parse_args(list_argv)
    if not bool_apply:
        return _update(path_root, path_blueprintx=path_blueprintx, bool_apply=False)
    if _find_base(path_root, path_blueprintx=path_blueprintx) is None:
        return 0
    try:
        path_lock = _attempts_file(path_root, str_branch="lock")
    except subprocess.CalledProcessError as cls_error:
        print(f"ERROR: git cannot read {path_root}: {cls_error.stderr.strip()}")
        return 1
    return _update_locked(path_lock, path_root=path_root, path_blueprintx=path_blueprintx)


def _update_locked(
    path_lock: pathlib.Path, *, path_root: pathlib.Path, path_blueprintx: pathlib.Path | None
) -> int:
    """Apply the update while holding the lock of ``path_lock``.

    ``sqlite3`` is imported here so that a dry run works on a Python built without it.

    Parameters
    ----------
    path_lock : pathlib.Path
        The lock file inside the git directory.
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path or None
        Root of a BlueprintX checkout, or ``None`` when none was given.

    Returns
    -------
    int
            The update's status; 1 when the lock cannot be opened or is held.
    """
    try:
        import sqlite3  # noqa: PLC0415 -- a dry run must not need it
    except ImportError as cls_error:
        print(f"ERROR: --apply needs sqlite3 ({cls_error}); nothing was changed.")
        return 1

    try:
        cls_lock = sqlite3.connect(path_lock, timeout=0)
        bool_taken = _take_lock(cls_lock)
    except sqlite3.Error as cls_error:
        print(f"ERROR: cannot lock {path_lock}: {cls_error}; nothing was changed.")
        return 1
    with contextlib.closing(cls_lock):
        if not bool_taken:
            print(f"ERROR: another update is running in {path_root}; nothing was changed.")
            return 1
        return _update(path_root, path_blueprintx=path_blueprintx, bool_apply=True)


def _take_lock(cls_lock: sqlite3.Connection) -> bool:
    """Take the exclusive lock of an empty SQLite file, held until the connection closes.

    SQLite locks through the operating system on Linux, macOS and Windows, so the lock of a
    killed run ends with its process and nobody has to delete a file.

    Parameters
    ----------
    cls_lock : sqlite3.Connection
        A connection to the lock file that does not wait.

    Returns
    -------
    bool
            ``False`` when another process holds it.

    Raises
    ------
    sqlite3.OperationalError
        When the lock fails for a reason other than a holder.
    """
    import sqlite3  # noqa: PLC0415 -- a dry run must not need it

    try:
        cls_lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError as cls_error:
        if not cls_error.sqlite_errorname.startswith("SQLITE_BUSY"):
            raise
        return False
    return True


def _find_base(
    path_root: pathlib.Path, *, path_blueprintx: pathlib.Path | None
) -> tuple[str, dict[str, str], str] | None:
    """Resolve what an update starts from, or print why there is nothing to start from.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path or None
        Root of a BlueprintX checkout, or ``None`` when none was given.

    Returns
    -------
    tuple[str, dict[str, str], str] or None
            The tier, the managed files and their sources, and the stamped commit, which the
            checkout knows; ``None`` after printing the reason for the skip.
    """
    str_tier, dict_sources, str_skip = drift.managed_sources(
        path_root, path_blueprintx=path_blueprintx
    )
    if str_skip is not None:
        print(str_skip)
        return None
    str_commit = drift.read_commit(path_root)
    if str_commit is None or not drift.commit_known(path_blueprintx, str_commit=str_commit):
        print(
            f"SKIPPED update: the stamped blueprintx_commit ({str_commit}) is missing or not in "
            f"{path_blueprintx}, so there is no merge base. Nothing was changed."
        )
        return None
    return str_tier, dict_sources, str_commit


def _delivered_paths(
    path_root: pathlib.Path, *, path_blueprintx: pathlib.Path, str_tier: str
) -> set[str] | None:
    """Return the paths the scaffold listed at ``scaffold_commit`` and ``blueprintx_commit``.

    The first is what the scaffold delivered, the second adds what later updates brought.
    Both are listed with the roster off, and ``.github/`` is left out, because the project
    may have turned either on since.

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
    set of str or None
            Project-relative paths; ``None`` when neither commit can list its copies.
    """
    dict_then: dict[str, str] = {}
    for str_commit in {drift.read_scaffold_commit(path_root), drift.read_commit(path_root)}:
        if str_commit and drift.commit_known(path_blueprintx, str_commit=str_commit):
            dict_then |= drift.stamped_sources(
                path_blueprintx,
                str_commit=str_commit,
                str_tier=str_tier,
                bool_roster=False,
                bool_offline=drift.is_offline_project(path_root),
            )
    if not dict_then:
        return None
    set_listed = set(drift.resolve_placeholder(dict_then, path_root=path_root))
    return {k for k in set_listed if not k.startswith(".github/")}


def _print_left_alone(
    list_left: list[tuple[str, str]], *, path_blueprintx: pathlib.Path, str_commit: str
) -> None:
    """List the changed template files whose project copy the update does not touch.

    Parameters
    ----------
    list_left : list of tuple of (str, str)
        ``(line, template source)`` pairs.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_commit : str
        The merge base.

    Returns
    -------
    None
    """
    if not list_left:
        return
    for str_line, str_src in list_left:
        print(f"{str_line} (template: {str_src})")
    print(
        f"\n{len(list_left)} changed file(s) above are left as they are and do not hold "
        f"blueprintx_commit back. Compare each by hand: "
        f'git -C "{path_blueprintx}" diff {str_commit} -- <template>'
    )


def _plan_update(
    path_root: pathlib.Path,
    *,
    path_blueprintx: pathlib.Path,
    str_tier: str,
    str_commit: str,
    dict_sources: dict[str, str],
) -> tuple[dict[str, tuple[str, bytes | None]], list[tuple[str, str]]]:
    """Plan the compared files and name the changed ones the plan leaves alone.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path
        Root of a BlueprintX checkout.
    str_tier : str
        The project's stamped tier.
    str_commit : str
        The merge base.
    dict_sources : dict[str, str]
        Project-relative path to checkout-relative template source.

    Returns
    -------
    tuple of (dict, list)
            The plan of :func:`build_plan` (unmapped package files as errors) and the
            ``(line, template source)`` pairs of :func:`_print_left_alone`.
    """
    dict_rewrites, dict_known = drift.scaffold_rewrites(
        path_root, path_blueprintx=path_blueprintx, str_tier=str_tier
    )
    set_unnamed = set()
    if drift.real_package(path_root) is None:
        set_unnamed = {k for k, v in dict_rewrites.items() if drift._PACKAGE_PREFIX in "".join(v)}
    set_delivered = _delivered_paths(path_root, path_blueprintx=path_blueprintx, str_tier=str_tier)
    if set_delivered is None:
        print("NOTE: cannot tell which files you deleted, so missing files are added.")
        set_delivered = set()
    set_changed = set(
        drift._changed_sources(path_blueprintx, str_commit=str_commit, str_tier=str_tier)
    )
    set_deleted = {k for k in set_delivered & set(dict_sources) if not (path_root / k).is_file()}
    dict_compared = {k: v for k, v in dict_sources.items() if k not in set_deleted | set_unnamed}
    dict_plan = build_plan(
        path_root,
        path_blueprintx=path_blueprintx,
        str_commit=str_commit,
        dict_sources=dict_compared,
        dict_rewrites=dict_rewrites,
    )
    list_unmapped = drift.unmapped_relpaths(
        path_root, path_blueprintx=path_blueprintx, str_tier=str_tier, str_commit=str_commit
    )
    list_uncompared = drift.not_compared(
        path_root,
        path_blueprintx=path_blueprintx,
        str_commit=str_commit,
        str_tier=str_tier,
        dict_sources=dict_compared,
        dict_known=dict_known,
    )
    list_left = [
        (f"🚫 deleted in the project, not added back: {k}", dict_sources[k])
        for k in sorted(set_deleted)
        if dict_sources[k] in set_changed
    ]
    list_left += [(f"🔍 not compared: {k}", str_src) for k, str_src in list_uncompared]
    return dict_plan | dict.fromkeys(list_unmapped, ("error", None)), list_left


def _update(
    path_root: pathlib.Path, *, path_blueprintx: pathlib.Path | None, bool_apply: bool
) -> int:
    """Plan the update and print it; with ``bool_apply``, perform it.

    Parameters
    ----------
    path_root : pathlib.Path
        The project root.
    path_blueprintx : pathlib.Path or None
        Root of a BlueprintX checkout, or ``None`` when none was given.
    bool_apply : bool
        Write the plan. The caller holds the lock, from before the plan to after the stamp.

    Returns
    -------
    int
            0 for a dry run, a self-skip or a clean apply; 1 when the apply could not finish.
    """
    tuple_base = _find_base(path_root, path_blueprintx=path_blueprintx)
    if tuple_base is None:
        return 0
    str_tier, dict_sources, str_commit = tuple_base
    try:
        dict_plan, list_left = _plan_update(
            path_root,
            path_blueprintx=path_blueprintx,
            str_tier=str_tier,
            str_commit=str_commit,
            dict_sources=dict_sources,
        )
    except subprocess.CalledProcessError as cls_error:
        print(f"ERROR: cannot compare with the template: {drift.error_cause(cls_error)}")
        return 1
    _print_plan(dict_plan)
    _print_left_alone(list_left, path_blueprintx=path_blueprintx, str_commit=str_commit)
    drift._report_removed(
        path_root, path_blueprintx_root=path_blueprintx, str_tier=str_tier, dict_now=dict_sources
    )
    bool_resuming = _current_branch(path_root) == (
        f"{_BRANCH_PREFIX}{_head(path_blueprintx, bool_short=True)}"
    ) and str_commit != _head(path_blueprintx, bool_short=False)
    if not (dict_plan or list_left or (bool_apply and bool_resuming)):
        print("Template files are up to date.")
        return 0
    if not bool_apply:
        print(f"\n{len(dict_plan)} file(s) would change. Dry run; pass --apply to write them.")
        return 0
    if _checkout_dirty(path_blueprintx):
        print(f"ERROR: {path_blueprintx} has uncommitted changes; nothing was changed.")
        return 1
    return _apply(
        path_root, path_blueprintx=path_blueprintx, dict_plan=dict_plan, dict_sources=dict_sources
    )


if __name__ == "__main__":
    drift.use_utf8_streams()
    sys.exit(main(sys.argv[1:]))
