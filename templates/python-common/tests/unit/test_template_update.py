"""Unit tests for ``poe template_update`` (blueprintx#872; offline, no scaffold run).

Each scenario builds a synthetic BlueprintX checkout in git (a base commit, then the template
moving on) and a project stamped with the base commit, then runs the updater against them.
The checkout's scaffold lib is a stand-in speaking the ``--list-copies`` contract.
"""

from collections.abc import Iterator
import contextlib
import importlib.util
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from types import ModuleType
from unittest import mock

import pytest


_BIN = Path(__file__).resolve().parents[2] / "bin"
_COMMON = "templates/python-common"
_TIER = "mvc-service-native-db"
_LIB = "bin/lib/scaffold_python_templates.sh"
_STR_LOCK = ".git/template-update-merges-lock"


def _load(str_name: str) -> ModuleType:
    """Load a ``bin/`` script by path (``bin/`` is not a package).

    Parameters
    ----------
    str_name : str
        Module stem under ``bin/``.

    Returns
    -------
    ModuleType
            The imported module.
    """
    cls_spec = importlib.util.spec_from_file_location(str_name, _BIN / f"{str_name}.py")
    cls_module = importlib.util.module_from_spec(cls_spec)
    sys.modules[str_name] = cls_module
    cls_spec.loader.exec_module(cls_module)
    return cls_module


drift = _load("check_template_drift")
updater = _load("template_update")


def _git(path_root: Path, *tuple_args: str) -> str:
    """Run one git command in ``path_root`` and return its stdout.

    Parameters
    ----------
    path_root : pathlib.Path
        The repository directory.
    *tuple_args : str
        Arguments after ``git -C <path_root>``.

    Returns
    -------
    str
            The command's stdout, stripped.
    """
    cls_run = subprocess.run(  # noqa: S603
        ["git", "-C", str(path_root), "-c", "user.name=t", "-c", "user.email=t@t", *tuple_args],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        check=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    return cls_run.stdout.strip()


def _commit_all(path_root: Path, *, str_message: str) -> None:
    """Stage everything and commit it without signing.

    Parameters
    ----------
    path_root : pathlib.Path
        The repository directory.
    str_message : str
        The commit message.

    Returns
    -------
    None
    """
    _git(path_root, "add", "-A")
    _git(path_root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", str_message)


def _write(path_root: Path, *, str_rel: str, str_text: str) -> None:
    """Write a text file, creating its parent directories.

    Parameters
    ----------
    path_root : pathlib.Path
        The directory the path is relative to.
    str_rel : str
        The relative path.
    str_text : str
        The content.

    Returns
    -------
    None
    """
    path_file = path_root / str_rel
    path_file.parent.mkdir(parents=True, exist_ok=True)
    path_file.write_text(str_text, encoding="utf-8")


def _write_all(path_root: Path, *, dict_files: dict[str, str]) -> None:
    """Write several text files.

    Parameters
    ----------
    path_root : pathlib.Path
        The directory the paths are relative to.
    dict_files : dict[str, str]
        Relative path to content.

    Returns
    -------
    None
    """
    list(
        map(
            lambda tuple_item: _write(path_root, str_rel=tuple_item[0], str_text=tuple_item[1]),
            dict_files.items(),
        )
    )


def _copy_line(str_rel: str) -> str:
    """Return the ``--list-copies`` line for one verbatim template file.

    Parameters
    ----------
    str_rel : str
        The path, both under the template root and in the project.

    Returns
    -------
    str
            The tab-separated COPY line.
    """
    return f"COPY\tfile\t{_COMMON}/{str_rel}\t{str_rel}"


def _scenario(
    path_tmp: Path,
    *,
    dict_base: dict[str, str],
    dict_ours: dict[str, str],
    dict_theirs: dict[str, str],
    bool_stamp_commit: bool = True,
) -> tuple[Path, Path, str]:
    """Build a checkout (base commit, then theirs committed) and a project stamped with base.

    Parameters
    ----------
    path_tmp : pathlib.Path
        A temporary directory to build under.
    dict_base : dict[str, str]
        Template files at the commit the project was scaffolded from.
    dict_ours : dict[str, str]
        The project's files.
    dict_theirs : dict[str, str]
        Template files now, written over the base ones.
    bool_stamp_commit : bool
        Whether the provenance stamp carries ``blueprintx_commit``.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path, str)
            The project root, the checkout root and the checkout's current HEAD.
    """
    path_bx = path_tmp / "bx"
    _git(path_tmp, "init", "-q", str(path_bx))
    (path_bx / "templates" / _TIER).mkdir(parents=True)
    _write_all(path_bx / _COMMON, dict_files=dict_base)
    _commit_all(path_bx, str_message="base")
    str_base = _git(path_bx, "rev-parse", "HEAD")
    _write_all(path_bx / _COMMON, dict_files=dict_theirs)
    _write(
        path_bx,
        str_rel=_LIB,
        str_text='[[ "$1" == --list-copies ]] || exit 2\n'
        + "cat <<'X'\n"
        + "\n".join(map(_copy_line, dict_theirs))
        + "\nX\n",
    )
    _commit_all(path_bx, str_message="template moves on")
    path_project = path_tmp / "project"
    _git(path_tmp, "init", "-q", str(path_project))
    str_commit_line = f"blueprintx_commit: {str_base}\n" if bool_stamp_commit else ""
    _write(
        path_project,
        str_rel=drift._PROVENANCE_FILENAME,
        str_text=f"tier: {_TIER}\n{str_commit_line}",
    )
    _write_all(path_project, dict_files=dict_ours)
    _commit_all(path_project, str_message="scaffold")
    return path_project, path_bx, _git(path_bx, "rev-parse", "HEAD")


def _update(path_project: Path, *tuple_flags: str, path_bx: Path) -> int:
    """Run the updater against a project and a checkout.

    Parameters
    ----------
    path_project : pathlib.Path
        The project root.
    path_bx : pathlib.Path
        The BlueprintX checkout.
    *tuple_flags : str
        Extra flags such as ``--apply``.

    Returns
    -------
    int
            The updater's exit status.
    """
    return updater.main(
        ["--root", str(path_project), "--blueprintx-root", str(path_bx), *tuple_flags]
    )


_BASE = {"a.txt": "base\n"}
_THREE_LINES = {"a.txt": "l1\nl2\nl3\n"}


def test_a_dry_run_writes_nothing(tmp_path: Path) -> None:
    """Without ``--apply`` the project is left exactly as it was."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "base\n"


def test_a_dry_run_names_the_file_it_would_fast_forward(
    tmp_path: Path, *, capsys: pytest.CaptureFixture
) -> None:
    """The dry run is the report: it lists the file and says nothing was written."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, path_bx=path_bx)

    assert "fast-forward: a.txt" in capsys.readouterr().out


def test_an_untouched_file_is_fast_forwarded(tmp_path: Path) -> None:
    """Project equals base, template moved on: take theirs."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "new\n"


def test_a_file_the_project_lacks_is_added(tmp_path: Path) -> None:
    """A template path absent from the project is created, parent directories included."""
    dict_theirs = {"a.txt": "base\n", "docs/b.txt": "fresh\n"}
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs=dict_theirs
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "docs/b.txt").read_text(encoding="utf-8") == "fresh\n"


def test_a_local_edit_the_template_never_touched_is_left_alone(tmp_path: Path) -> None:
    """Theirs equals base: the project's own edit is not drift and is not rewritten."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs=_BASE
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "mine\n"


def test_disjoint_edits_merge_into_one_file(tmp_path: Path) -> None:
    """A local edit and a template edit on different lines both survive."""
    dict_ours = {"a.txt": "mine1\nl2\nl3\n"}
    dict_theirs = {"a.txt": "l1\nl2\nnew3\n"}
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_THREE_LINES, dict_ours=dict_ours, dict_theirs=dict_theirs
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "mine1\nl2\nnew3\n"


def test_a_clean_apply_moves_the_stamp_to_the_checkout_head(tmp_path: Path) -> None:
    """Every file applied cleanly, so ``blueprintx_commit`` advances."""
    path_project, path_bx, str_head = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_head


def test_apply_works_on_a_new_branch_named_after_the_checkout_head(tmp_path: Path) -> None:
    """The update never lands on the branch the project was on."""
    path_project, path_bx, str_head = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (
        _git(path_project, "branch", "--show-current") == f"chore/template-update-{str_head[:10]}"
    )


def test_conflicting_edits_keep_markers_in_the_file(tmp_path: Path) -> None:
    """Both sides changed the same line: the markers are written, nothing is dropped."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert "<<<<<<< ours" in (path_project / "a.txt").read_text(encoding="utf-8")


def test_a_conflict_keeps_the_local_edit_inside_the_markers(tmp_path: Path) -> None:
    """The project's line is still in the file after a conflict."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert "mine\n" in (path_project / "a.txt").read_text(encoding="utf-8")


def test_a_conflict_leaves_the_stamp_unchanged(tmp_path: Path) -> None:
    """One unresolved file is enough to keep the old merge base."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )
    str_before = drift.read_commit(path_project)

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_before


def test_a_conflict_makes_apply_exit_nonzero(tmp_path: Path) -> None:
    """A caller scripting ``--apply`` must be able to tell it did not finish."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )

    assert _update(path_project, "--apply", path_bx=path_bx) == 1


def test_a_conflict_is_listed_by_name(tmp_path: Path, *, capsys: pytest.CaptureFixture) -> None:
    """The file that needs a human is named in the output."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert "conflict (markers written): a.txt" in capsys.readouterr().out


def test_a_stamp_without_a_commit_skips_loudly(
    tmp_path: Path, *, capsys: pytest.CaptureFixture
) -> None:
    """An old stamp has no merge base: say so, never pretend the project is up to date."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_BASE,
        dict_ours=_BASE,
        dict_theirs={"a.txt": "new\n"},
        bool_stamp_commit=False,
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert "SKIPPED update" in capsys.readouterr().out


def test_a_stamp_without_a_commit_changes_nothing(tmp_path: Path) -> None:
    """The self-skip happens before any branch or file is touched."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_BASE,
        dict_ours=_BASE,
        dict_theirs={"a.txt": "new\n"},
        bool_stamp_commit=False,
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "base\n"


def test_a_missing_checkout_skips_loudly(tmp_path: Path, *, capsys: pytest.CaptureFixture) -> None:
    """No BlueprintX checkout means nothing to merge from."""
    path_project, _, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    updater.main(["--root", str(path_project), "--blueprintx-root", str(tmp_path / "absent")])

    assert "SKIPPED" in capsys.readouterr().out


def test_a_dirty_checkout_is_refused(tmp_path: Path) -> None:
    """Theirs is read from the working tree, so uncommitted template edits must stop --apply."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    (path_bx / _COMMON / "a.txt").write_text("uncommitted\n", encoding="utf-8")

    assert _update(path_project, "--apply", path_bx=path_bx) == 1


def test_a_dirty_checkout_leaves_the_project_untouched(tmp_path: Path) -> None:
    """The refusal happens before any branch or file change."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    (path_bx / _COMMON / "a.txt").write_text("uncommitted\n", encoding="utf-8")

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "base\n"


def test_a_listed_source_the_checkout_lacks_blocks_the_stamp(tmp_path: Path) -> None:
    """A copy whose source is missing is an error, never a silent skip."""
    path_project, path_bx, str_commit = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs=_BASE
    )

    dict_plan = updater.build_plan(
        path_project,
        path_blueprintx=path_bx,
        str_commit=str_commit,
        dict_sources={"gone.txt": "gone.txt"},
    )

    assert dict_plan == {"gone.txt": ("error", None)}


def _conflict_then_resolve(path_tmp: Path) -> tuple[Path, Path, str]:
    """Apply a conflicting update, then replace the conflicted file with a resolution.

    Parameters
    ----------
    path_tmp : pathlib.Path
        A temporary directory to build under.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path, str)
            The project root, the checkout root and the checkout HEAD.
    """
    path_project, path_bx, str_head = _scenario(
        path_tmp, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )
    _update(path_project, "--apply", path_bx=path_bx)
    (path_project / "a.txt").write_text("resolved\n", encoding="utf-8")
    return path_project, path_bx, str_head


def test_rerunning_after_resolving_a_conflict_advances_the_stamp(tmp_path: Path) -> None:
    """The branch is reused and a marker-free resolution is accepted."""
    path_project, path_bx, str_head = _conflict_then_resolve(tmp_path)

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_head


def test_rerunning_keeps_the_resolution_text(tmp_path: Path) -> None:
    """A resolved file is never overwritten by a fresh merge on retry."""
    path_project, path_bx, _ = _conflict_then_resolve(tmp_path)

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "resolved\n"


def test_rerunning_with_markers_still_left_keeps_the_stamp(tmp_path: Path) -> None:
    """Unresolved markers on retry keep blocking the stamp."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )
    str_before = drift.read_commit(path_project)
    _update(path_project, "--apply", path_bx=path_bx)

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_before


def _removal_scenario(
    path_tmp: Path, *, dict_then: dict[str, str], dict_now: dict[str, str]
) -> tuple[Path, Path]:
    """Build a checkout whose copy list changes between two commits, and a project from the first.

    Parameters
    ----------
    path_tmp : pathlib.Path
        A temporary directory to build under.
    dict_then : dict[str, str]
        Template files, by project path, at the stamped commit.
    dict_now : dict[str, str]
        Template files, by project path, at the current commit.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path)
            The project root and the checkout root.
    """
    path_bx = path_tmp / "bx"
    path_tpl = path_bx / _COMMON
    _git(path_tmp, "init", "-q", str(path_bx))
    (path_bx / "templates" / _TIER).mkdir(parents=True)
    _write_all(path_tpl, dict_files=dict_then)
    _write(
        path_bx,
        str_rel=_LIB,
        str_text='[[ "$1" == --list-copies ]] || exit 2\n'
        + "cat <<'X'\n"
        + "\n".join(map(_copy_line, dict_then))
        + "\nX\n",
    )
    _commit_all(path_bx, str_message="base")
    str_base = _git(path_bx, "rev-parse", "HEAD")
    list(map(lambda str_rel: (path_tpl / str_rel).unlink(), set(dict_then) - set(dict_now)))
    _write_all(path_tpl, dict_files=dict_now)
    _write(
        path_bx,
        str_rel=_LIB,
        str_text='[[ "$1" == --list-copies ]] || exit 2\n'
        + "cat <<'X'\n"
        + "\n".join(map(_copy_line, dict_now))
        + "\nX\n",
    )
    _commit_all(path_bx, str_message="template moves on")
    path_project = path_tmp / "project"
    _git(path_tmp, "init", "-q", str(path_project))
    _write(
        path_project,
        str_rel=drift._PROVENANCE_FILENAME,
        str_text=f"tier: {_TIER}\nblueprintx_commit: {str_base}\nscaffold_commit: {str_base}\n",
    )
    _write_all(path_project, dict_files=dict_then)
    _commit_all(path_project, str_message="scaffold")
    return path_project, path_bx


_REMOVAL_THEN = {"a.txt": "kept\n" * 8, "dropped.txt": "dropped\n" * 8, "old.txt": "moved\n" * 8}
_REMOVAL_NOW = {"a.txt": "kept\n" * 8, "new.txt": "moved\n" * 8}


@pytest.mark.parametrize("tuple_flags", [(), ("--apply",)])
@pytest.mark.parametrize("str_line", ["removed: dropped.txt", "replaced by new.txt: old.txt"])
def test_removed_files_are_named_in_the_dry_run_and_in_apply(
    tmp_path: Path, *, capsys: pytest.CaptureFixture, tuple_flags: tuple[str, ...], str_line: str
) -> None:
    """The class is listed with its successor in both modes."""
    path_project, path_bx = _removal_scenario(
        tmp_path, dict_then=_REMOVAL_THEN, dict_now=_REMOVAL_NOW
    )

    _update(path_project, *tuple_flags, path_bx=path_bx)

    assert str_line in capsys.readouterr().out


@pytest.mark.parametrize("str_rel", ["dropped.txt", "old.txt"])
def test_apply_never_deletes_a_file_the_template_removed(tmp_path: Path, *, str_rel: str) -> None:
    """Removing a project file stays a human decision."""
    path_project, path_bx = _removal_scenario(
        tmp_path, dict_then=_REMOVAL_THEN, dict_now=_REMOVAL_NOW
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / str_rel).is_file()


def test_removed_files_are_listed_when_nothing_else_needs_updating(
    tmp_path: Path, *, capsys: pytest.CaptureFixture
) -> None:
    """An otherwise up-to-date project still hears about its orphans."""
    dict_now = {"a.txt": _REMOVAL_THEN["a.txt"]}
    path_project, path_bx = _removal_scenario(tmp_path, dict_then=_REMOVAL_THEN, dict_now=dict_now)

    _update(path_project, path_bx=path_bx)

    assert "removed: dropped.txt" in capsys.readouterr().out


def test_orphans_are_still_listed_after_an_apply_moved_the_stamp(
    tmp_path: Path, *, capsys: pytest.CaptureFixture
) -> None:
    """The stamp moves on apply, but the scaffold commit it is measured from does not."""
    path_project, path_bx = _removal_scenario(
        tmp_path, dict_then=_REMOVAL_THEN, dict_now=_REMOVAL_NOW
    )
    _update(path_project, "--apply", path_bx=path_bx)
    capsys.readouterr()

    _update(path_project, path_bx=path_bx)

    assert "removed: dropped.txt" in capsys.readouterr().out


def test_orphans_survive_an_apply_on_a_stamp_without_scaffold_commit(
    tmp_path: Path, *, capsys: pytest.CaptureFixture
) -> None:
    """An old stamp gains the baseline on apply instead of losing it to the moved stamp."""
    path_project, path_bx = _removal_scenario(
        tmp_path, dict_then=_REMOVAL_THEN, dict_now=_REMOVAL_NOW
    )
    path_stamp = path_project / drift._PROVENANCE_FILENAME
    str_stamp = path_stamp.read_text()
    path_stamp.write_text(re.sub(r"scaffold_commit: .*\n", "", str_stamp))
    _update(path_project, "--apply", path_bx=path_bx)
    capsys.readouterr()

    _update(path_project, path_bx=path_bx)

    assert "removed: dropped.txt" in capsys.readouterr().out


def test_update_says_why_when_the_scaffold_commit_is_unknown_to_the_checkout(
    tmp_path: Path, *, capsys: pytest.CaptureFixture
) -> None:
    """The reporter's accurate skip message reaches the update output too."""
    path_project, path_bx = _removal_scenario(
        tmp_path, dict_then=_REMOVAL_THEN, dict_now=_REMOVAL_NOW
    )
    path_stamp = path_project / drift._PROVENANCE_FILENAME
    str_stamp = path_stamp.read_text()
    path_stamp.write_text(
        re.sub(r"scaffold_commit: \w+", f"scaffold_commit: {'0' * 40}", str_stamp)
    )
    capsys.readouterr()

    _update(path_project, path_bx=path_bx)

    assert "SKIPPED removed-file check: the scaffold_commit" in capsys.readouterr().out


def test_a_crlf_checkout_of_an_unchanged_file_is_not_drift(tmp_path: Path) -> None:
    """An autocrlf checkout holds the blob's text; folding CRLF makes the two compare equal."""
    path_ours = tmp_path / "ours.txt"
    path_theirs = tmp_path / "theirs.txt"
    path_ours.write_bytes(b"l1\r\nl2\r\n")
    path_theirs.write_bytes(b"l1\nl2\n")

    str_action, _ = updater.plan_file(path_ours, path_theirs=path_theirs, bytes_base=b"l1\nl2\n")

    assert str_action == "same"


def test_fold_crlf_leaves_binary_content_untouched() -> None:
    """A NUL byte marks binary content, whose CRLF pairs are data, not line endings."""
    bytes_binary = b"\x00\r\n\x01"

    assert drift.fold_crlf(bytes_binary) == bytes_binary


def test_a_merge_keeps_the_crlf_a_project_file_already_has(tmp_path: Path) -> None:
    """Both sides edited a CRLF file: the merged result stays CRLF instead of flipping to LF."""
    path_ours = tmp_path / "ours.txt"
    path_theirs = tmp_path / "theirs.txt"
    path_ours.write_bytes(b"a\r\nb\r\nc\r\nd\r\ne\r\nf\r\nours\r\n")
    path_theirs.write_bytes(b"theirs\nb\nc\nd\ne\nf\ng\n")

    str_action, bytes_merged = updater.plan_file(
        path_ours, path_theirs=path_theirs, bytes_base=b"a\nb\nc\nd\ne\nf\ng\n"
    )

    assert (str_action, b"\r\n" in bytes_merged, b"\n" in bytes_merged.replace(b"\r\n", b"")) == (
        "merged",
        True,
        False,
    )


def test_a_fast_forward_keeps_the_crlf_a_project_file_already_has(tmp_path: Path) -> None:
    """The project left a CRLF file alone, so the template's new content lands as CRLF too."""
    path_ours = tmp_path / "ours.txt"
    path_theirs = tmp_path / "theirs.txt"
    path_ours.write_bytes(b"a\r\nb\r\n")
    path_theirs.write_bytes(b"a\nb\nc\n")

    str_action, bytes_new = updater.plan_file(
        path_ours, path_theirs=path_theirs, bytes_base=b"a\nb\n"
    )

    assert (str_action, bytes_new) == ("fast_forward", b"a\r\nb\r\nc\r\n")


def test_a_mixed_ending_file_is_not_rewritten_to_crlf(tmp_path: Path) -> None:
    """One CRLF line among LF lines is not a CRLF file; the new content stays LF."""
    path_ours = tmp_path / "ours.txt"
    path_theirs = tmp_path / "theirs.txt"
    path_ours.write_bytes(b"a\r\nb\n")
    path_theirs.write_bytes(b"a\nb\nc\n")

    _, bytes_new = updater.plan_file(path_ours, path_theirs=path_theirs, bytes_base=b"a\nb\n")

    assert bytes_new == b"a\nb\nc\n"


def test_drift_sees_a_crlf_checkout_of_an_unchanged_file_as_same(tmp_path: Path) -> None:
    """``_content_state`` folds the CRLF checkout, so it matches the template's LF text."""
    path_ours = tmp_path / "ours.txt"
    path_theirs = tmp_path / "theirs.txt"
    path_ours.write_bytes(b"l1\r\nl2\r\n")
    path_theirs.write_bytes(b"l1\nl2\n")

    str_state = drift._content_state(path_ours, path_theirs=path_theirs, bytes_base=b"l1\nl2\n")

    assert str_state == "same"


_PLACEHOLDER = {"src/project/mod.py": "l1\nl2\nl3\n"}
_REAL = {"src/mypkg/__init__.py": "", "src/mypkg/mod.py": "l1\nl2\nl3\n"}


def test_a_placeholder_package_change_merges_into_the_real_package(tmp_path: Path) -> None:
    """The template's ``src/project/`` file lands in the project's ``src/<real_pkg>/``."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_PLACEHOLDER,
        dict_ours=_REAL,
        dict_theirs={"src/project/mod.py": "l1\nl2\nl3\nl4\n"},
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "src/mypkg/mod.py").read_text(encoding="utf-8") == "l1\nl2\nl3\nl4\n"


def test_a_placeholder_package_change_never_creates_src_project(tmp_path: Path) -> None:
    """No stray ``src/project/`` tree is emitted beside the real package."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_PLACEHOLDER,
        dict_ours=_REAL,
        dict_theirs={"src/project/mod.py": "l1\nl2\nl3\nl4\n"},
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert not (path_project / "src/project").exists()


def test_the_pyproject_package_wins_over_the_src_listing(tmp_path: Path) -> None:
    """``[tool.poetry] packages`` names the real package even when ``src/`` holds two."""
    _write_all(
        tmp_path,
        dict_files={
            "pyproject.toml": '[tool.poetry]\npackages = [{ include = "mypkg", from = "src" }]\n',
            "src/mypkg/__init__.py": "",
            "src/other/__init__.py": "",
        },
    )

    assert drift.real_package(tmp_path) == "mypkg"


def test_an_ambiguous_src_has_no_real_package(tmp_path: Path) -> None:
    """Two packages and no pyproject hint: the name is not guessed."""
    _write_all(tmp_path, dict_files={"src/a/__init__.py": "", "src/b/__init__.py": ""})

    assert drift.real_package(tmp_path) is None


@pytest.fixture
def unmapped_run(tmp_path: Path, *, capsys: pytest.CaptureFixture) -> tuple[Path, str]:
    """Apply an update to a project whose real package cannot be determined.

    Returns
    -------
    tuple of (pathlib.Path, str)
            The project root and what the updater printed.
    """
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base={**_PLACEHOLDER, "a.txt": "l1\nl2\n"},
        dict_ours={"README.md": "x\n", "a.txt": "l1\nl2\n"},
        dict_theirs={"src/project/mod.py": "new\n", "a.txt": "l1\nl2\nl3\n"},
    )
    _update(path_project, "--apply", path_bx=path_bx)
    return path_project, capsys.readouterr().out


def test_an_undeterminable_package_prints_a_warning(unmapped_run: tuple[Path, str]) -> None:
    """The unmapped placeholder files are reported loudly, not skipped silently."""
    assert "WARNING" in unmapped_run[1]


def test_an_undeterminable_package_writes_no_placeholder_tree(
    unmapped_run: tuple[Path, str],
) -> None:
    """No ``src/`` tree is created when the package name is unknown."""
    assert not (unmapped_run[0] / "src").exists()


def test_an_undeterminable_package_still_updates_other_files(
    unmapped_run: tuple[Path, str],
) -> None:
    """A file that does not depend on the package name is updated as usual."""
    assert (unmapped_run[0] / "a.txt").read_text(encoding="utf-8") == "l1\nl2\nl3\n"


def test_an_undeterminable_package_keeps_the_stamp(tmp_path: Path) -> None:
    """The stamp never moves past package files that were left out of the comparison."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base={**_PLACEHOLDER, **_BASE},
        dict_ours=_BASE,
        dict_theirs={"src/project/mod.py": "new\n", "a.txt": "new\n"},
    )
    str_before = drift.read_commit(path_project)

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_before


@pytest.fixture
def remapped_project(tmp_path: Path) -> tuple[Path, Path]:
    """Stop an update on an unknown package, then declare the package in ``pyproject.toml``.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path)
            The project root, on the update branch, and the checkout root.
    """
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_PLACEHOLDER,
        dict_ours={
            "src/one/__init__.py": "",
            "src/two/__init__.py": "",
            "src/two/mod.py": "mine\n",
        },
        dict_theirs={"src/project/mod.py": "new\n"},
    )
    _update(path_project, "--apply", path_bx=path_bx)
    _write(
        path_project,
        str_rel="pyproject.toml",
        str_text='[[tool.poetry.packages]]\ninclude = "two"\nfrom = "src"\n',
    )
    return path_project, path_bx


def test_a_merge_new_to_a_resumed_plan_is_written(remapped_project: tuple[Path, Path]) -> None:
    """Naming the package after the first run still brings the template edit in."""
    path_project, path_bx = remapped_project

    _update(path_project, "--apply", path_bx=path_bx)

    assert "new\n" in (path_project / "src/two/mod.py").read_text(encoding="utf-8")


def test_a_merge_new_to_a_resumed_plan_keeps_the_stamp(
    remapped_project: tuple[Path, Path],
) -> None:
    """The conflict written on the second run blocks the stamp like one of the first run."""
    path_project, path_bx = remapped_project
    str_before = drift.read_commit(path_project)

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_before


def test_a_resolution_equal_to_the_template_advances_the_stamp(tmp_path: Path) -> None:
    """Taking the template's own text empties the plan, and the resume still finishes."""
    path_project, path_bx, str_head = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )
    _update(path_project, "--apply", path_bx=path_bx)
    (path_project / "a.txt").write_text("new\n", encoding="utf-8")

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_head


def test_markers_in_an_untracked_file_that_left_the_plan_keep_the_stamp(tmp_path: Path) -> None:
    """Git lists no untracked file, so the merge record is what still finds the conflict."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_PLACEHOLDER,
        dict_ours={"src/one/__init__.py": ""},
        dict_theirs={"src/project/mod.py": "new\n"},
    )
    _write(path_project, str_rel="src/one/mod.py", str_text="mine\n")
    str_before = drift.read_commit(path_project)
    _update(path_project, "--apply", path_bx=path_bx)
    _write_all(
        path_project,
        dict_files={
            "pyproject.toml": '[[tool.poetry.packages]]\ninclude = "two"\nfrom = "src"\n',
            "src/two/__init__.py": "",
        },
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_before


def _raise_disk_full(*_tuple_args: object, **_dict_kwargs: object) -> None:
    """Stand in for a step of the update that the disk refuses.

    Raises
    ------
    OSError
        Always.
    """
    raise OSError("disk full")


@pytest.fixture(params=["a.txt\n", "other.txt\n"], ids=["file-recorded", "file-not-recorded"])
def str_old_record(request: pytest.FixtureRequest) -> str:
    """Return a merge record left by an earlier run on a branch of the same name.

    Returns
    -------
    str
            One that names the file under test, or one that does not.
    """
    return request.param


@pytest.fixture(params=["_write_plan", "_record_merges", "_enter_branch"])
def interrupted_update(
    tmp_path: Path,
    *,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    str_old_record: str,
) -> tuple[Path, Path]:
    """Stop an update in one of its steps, with the update branch checked out.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path)
            The project root and the checkout root.
    """
    path_project, path_bx, str_head = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )
    str_short = _git(path_bx, "rev-parse", "--short=10", str_head)
    path_record = path_project / f".git/template-update-merges-chore-template-update-{str_short}"
    path_record.write_text(str_old_record, encoding="utf-8")
    with monkeypatch.context() as cls_patch:
        cls_patch.setattr(updater, request.param, _raise_disk_full)
        with pytest.raises(OSError, match="disk full"):
            _update(path_project, "--apply", path_bx=path_bx)
    _git(path_project, "switch", "-q", "-C", f"chore/template-update-{str_short}")
    (path_project / "a.txt").write_text("resolved\n", encoding="utf-8")
    return path_project, path_bx


def test_an_interrupted_update_is_not_resumed_over_a_resolution(
    interrupted_update: tuple[Path, Path],
) -> None:
    """Whatever step failed, the next run leaves the file alone."""
    path_project, path_bx = interrupted_update

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "resolved\n"


def test_resuming_an_interrupted_update_reports_a_failure(
    interrupted_update: tuple[Path, Path],
) -> None:
    """The refusal is an error status, not a quiet success."""
    path_project, path_bx = interrupted_update

    assert _update(path_project, "--apply", path_bx=path_bx) == 1


@pytest.fixture
def locked_project(tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    """Yield a project where another update holds the lock.

    Yields
    ------
    tuple of (pathlib.Path, pathlib.Path)
            The project root and the checkout root.
    """
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    with contextlib.closing(sqlite3.connect(path_project / _STR_LOCK, timeout=0)) as cls_lock:
        cls_lock.execute("BEGIN EXCLUSIVE")
        yield path_project, path_bx


def _lock_is_free(path_project: Path) -> bool:
    """Return whether an update could take the lock now.

    Parameters
    ----------
    path_project : pathlib.Path
        The project root.

    Returns
    -------
    bool
        ``False`` when a connection holds it.
    """
    with contextlib.closing(sqlite3.connect(path_project / _STR_LOCK, timeout=0)) as cls_lock:
        return updater._take_lock(cls_lock)


def test_a_second_update_at_the_same_time_is_refused(locked_project: tuple[Path, Path]) -> None:
    """Two updates in one worktree would write the same files and share one record."""
    path_project, path_bx = locked_project

    assert _update(path_project, "--apply", path_bx=path_bx) == 1


def test_a_refused_second_update_writes_nothing(locked_project: tuple[Path, Path]) -> None:
    """The files stay as the running update left them."""
    path_project, path_bx = locked_project

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").read_text(encoding="utf-8") == "base\n"


def test_a_refused_second_update_leaves_the_lock(locked_project: tuple[Path, Path]) -> None:
    """Only the update that took the lock may release it."""
    path_project, path_bx = locked_project

    _update(path_project, "--apply", path_bx=path_bx)

    assert not _lock_is_free(path_project)


def test_a_finished_update_releases_the_lock(tmp_path: Path) -> None:
    """The next update can run."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert _lock_is_free(path_project)


def test_the_lock_file_of_an_earlier_run_does_not_block(tmp_path: Path) -> None:
    """Only a live process holds the lock, so nobody has to delete the file of a killed one."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    (path_project / _STR_LOCK).touch()

    assert _update(path_project, "--apply", path_bx=path_bx) == 0


def test_a_lock_that_fails_for_another_reason_is_not_reported_as_held() -> None:
    """A disk error is not another update."""
    cls_error = sqlite3.OperationalError("disk I/O error")
    cls_error.sqlite_errorname = "SQLITE_IOERR"
    cls_lock = mock.Mock(spec=sqlite3.Connection)
    cls_lock.execute.side_effect = cls_error

    with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
        updater._take_lock(cls_lock)


def test_an_interrupted_update_keeps_the_stamp(interrupted_update: tuple[Path, Path]) -> None:
    """A run that does not know what was written never claims the update is complete."""
    path_project, path_bx = interrupted_update
    str_base = _git(path_bx, "rev-parse", "HEAD~1")

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_base


def test_renaming_the_branch_of_an_interrupted_update_allows_a_new_one(
    interrupted_update: tuple[Path, Path],
) -> None:
    """The way out the error names works: the merge is written on the new branch."""
    path_project, path_bx = interrupted_update
    _commit_all(path_project, str_message="half written")
    _git(path_project, "branch", "-m", "saved-update")
    _git(path_project, "switch", "-q", "--detach", "HEAD~1")

    _update(path_project, "--apply", path_bx=path_bx)

    assert "new\n" in (path_project / "a.txt").read_text(encoding="utf-8")


@pytest.fixture
def path_record_after_failed_write(  # complexity-ok: nested stub
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Fail a merge-record write half way; the error must reach the caller.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Holds the record.
    monkeypatch : pytest.MonkeyPatch
        Makes the write stop half way.

    Returns
    -------
    pathlib.Path
        The record that existed before the failed write.
    """
    path_record = tmp_path / "record"
    path_record.write_bytes(b"a.txt\nb.txt\n")

    def _fail(path_self: Path, *_tuple_args: object, **_dict_kwargs: object) -> None:
        path_self.write_bytes(b"a.txt\n")
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", _fail)
    with pytest.raises(OSError, match="disk full"):
        updater._record_merges(path_record, set_merges={"a.txt", "b.txt", "c.txt"})
    return path_record


def test_a_failed_record_write_keeps_the_previous_record(
    path_record_after_failed_write: Path,
) -> None:
    """The record is replaced whole: a write that fails half way leaves the old one."""
    assert path_record_after_failed_write.read_bytes() == b"a.txt\nb.txt\n"


def test_a_resolution_that_restores_the_original_text_is_accepted(tmp_path: Path) -> None:
    """Keeping the project's own text is a valid resolution, and is not merged again."""
    path_project, path_bx, str_head = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={"a.txt": "mine\n"}, dict_theirs={"a.txt": "new\n"}
    )
    _update(path_project, "--apply", path_bx=path_bx)
    (path_project / "a.txt").write_text("mine\n", encoding="utf-8")

    _update(path_project, "--apply", path_bx=path_bx)

    str_kept = (path_project / "a.txt").read_text(encoding="utf-8")
    assert (drift.read_commit(path_project), str_kept) == (str_head, "mine\n")


def test_a_later_update_leaves_the_earlier_branch_resumable(tmp_path: Path) -> None:
    """Each update branch keeps its own record, so a second update does not erase the first."""
    path_project, path_bx, str_head = _conflict_then_resolve(tmp_path)
    str_first = _git(path_project, "branch", "--show-current")
    _commit_all(path_project, str_message="first update")
    _git(path_project, "switch", "-q", "-")
    _write(path_bx / _COMMON, str_rel="a.txt", str_text="newer\n")
    _commit_all(path_bx, str_message="template moves again")
    _update(path_project, "--apply", path_bx=path_bx)
    _commit_all(path_project, str_message="second update")
    _git(path_project, "switch", "-q", str_first)
    _git(path_bx, "checkout", "-q", str_head)

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_head


def test_resuming_without_a_record_of_the_merges_is_refused(tmp_path: Path) -> None:
    """Without the record a hand-made resolution could be overwritten, so nothing runs."""
    path_project, path_bx, _ = _conflict_then_resolve(tmp_path)
    str_branch = _git(path_project, "branch", "--show-current").replace("/", "-")
    (path_project / f".git/template-update-merges-{str_branch}").unlink()

    int_status = _update(path_project, "--apply", path_bx=path_bx)

    str_kept = (path_project / "a.txt").read_text(encoding="utf-8")
    assert (int_status, str_kept) == (1, "resolved\n")


def test_the_missing_record_error_names_the_checkout_updater(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """An older updater leaves no record, and only the checkout's script can start one."""
    path_project, path_bx, _ = _conflict_then_resolve(tmp_path)
    str_branch = _git(path_project, "branch", "--show-current").replace("/", "-")
    (path_project / f".git/template-update-merges-{str_branch}").unlink()
    capsys.readouterr()

    _update(path_project, "--apply", path_bx=path_bx)

    str_script = str(path_bx / _COMMON / "bin" / "template_update.py")
    assert str_script in capsys.readouterr().out


def test_the_drift_summary_says_the_package_was_not_compared(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the package files left out, a clean report does not read as a full comparison."""
    monkeypatch.setattr(drift, "_report_removed", lambda *_tuple_args, **_dict_kwargs: False)
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base={**_PLACEHOLDER, **_BASE},
        dict_ours=_BASE,
        dict_theirs={"src/project/mod.py": "new\n", **_BASE},
    )

    drift.main(["--root", str(path_project), "--blueprintx-root", str(path_bx)])

    assert "(not every check ran)" in capsys.readouterr().out


def test_markers_outside_the_new_plan_still_keep_the_stamp(tmp_path: Path) -> None:
    """A conflicted file that a mapping change dropped from the plan still blocks a resume."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base=_PLACEHOLDER,
        dict_ours={"src/one/__init__.py": "", "src/one/mod.py": "mine\n"},
        dict_theirs={"src/project/mod.py": "new\n"},
    )
    str_before = drift.read_commit(path_project)
    _update(path_project, "--apply", path_bx=path_bx)
    _write_all(
        path_project,
        dict_files={
            "pyproject.toml": '[[tool.poetry.packages]]\ninclude = "two"\nfrom = "src"\n',
            "src/two/__init__.py": "",
        },
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_before


@pytest.mark.parametrize(
    "str_toml",
    [
        '[tool.poetry]\npackages = "mypkg"\n',
        '[tool.poetry]\npackages = ["mypkg"]\n',
        '[tool.poetry]\npackages = [{ include = "mypkg*", from = "src" }]\n',
        '[tool.poetry]\npackages = [{ include = "mypkg/sub", from = "src" }]\n',
    ],
)
def test_a_malformed_packages_entry_is_not_trusted(tmp_path: Path, *, str_toml: str) -> None:
    """A non-table, glob, or sub-path ``include`` falls back to the single ``src/`` package."""
    _write_all(tmp_path, dict_files={"pyproject.toml": str_toml, "src/mypkg/__init__.py": ""})

    assert drift.real_package(tmp_path) == "mypkg"


def test_a_declared_package_missing_on_disk_is_not_replaced_by_a_guess(tmp_path: Path) -> None:
    """A valid entry whose directory is gone yields ``None``, not the lone other package."""
    _write_all(
        tmp_path,
        dict_files={
            "pyproject.toml": '[tool.poetry]\npackages = [{ include = "mypkg", from = "src" }]\n',
            "src/utils/__init__.py": "",
        },
    )

    assert drift.real_package(tmp_path) is None


def test_a_non_table_tool_poetry_falls_back_to_the_listing(tmp_path: Path) -> None:
    """``[tool] poetry = "x"`` is valid TOML but not a table; it must not crash."""
    _write_all(
        tmp_path,
        dict_files={"pyproject.toml": '[tool]\npoetry = "x"\n', "src/mypkg/__init__.py": ""},
    )

    assert drift.real_package(tmp_path) == "mypkg"


def test_a_non_utf8_pyproject_falls_back_to_the_listing(tmp_path: Path) -> None:
    """Invalid UTF-8 is a ``ValueError``; it must not crash the tool."""
    _write_all(tmp_path, dict_files={"src/mypkg/__init__.py": ""})
    (tmp_path / "pyproject.toml").write_bytes(b"\xff\xfe")

    assert drift.real_package(tmp_path) == "mypkg"


def test_a_slash_spelled_src_from_still_names_the_package(tmp_path: Path) -> None:
    """``from = "./src/"`` is the same directory as ``"src"``."""
    _write_all(
        tmp_path,
        dict_files={
            "pyproject.toml": (
                '[tool.poetry]\npackages = [{ include = "mypkg", from = "./src/" }]\n'
            ),
            "src/mypkg/__init__.py": "",
            "src/other/__init__.py": "",
        },
    )

    assert drift.real_package(tmp_path) == "mypkg"


def test_removed_files_follow_the_real_package(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file the template dropped from ``src/project/`` is found under ``src/<real_pkg>/``."""
    _write_all(
        tmp_path,
        dict_files={
            "src/mypkg/__init__.py": "",
            "src/mypkg/mod.py": "a\n",
            "src/mypkg/old.py": "b\n",
        },
    )
    monkeypatch.setattr(
        drift,
        "stamped_sources",
        lambda *_a, **_k: {"src/project/mod.py": "t/mod.py", "src/project/old.py": "t/old.py"},
    )
    monkeypatch.setattr(drift, "renamed_sources", lambda *_a, **_k: {})

    dict_removed = drift.removed_files(
        tmp_path,
        path_blueprintx_root=tmp_path,
        str_commit="x",
        str_tier="lib-minimal",
        dict_now={"src/mypkg/mod.py": "t/mod.py"},
    )

    assert dict_removed == {"src/mypkg/old.py": []}


def _fail_discovery(_path_project: Path) -> str:
    """Return the skip message of a template checkout that cannot list its copies.

    Parameters
    ----------
    _path_project : pathlib.Path
        The project root, unused.

    Returns
    -------
    str
        The message.
    """
    return "SKIPPED: no copies"


def _advance_stamp(path_project: Path) -> None:
    """Stamp a commit that the checkout does not know, as another update would.

    Parameters
    ----------
    path_project : pathlib.Path
        The project root.
    """
    path_stamp = path_project / drift._PROVENANCE_FILENAME
    str_stamp = path_stamp.read_text(encoding="utf-8")
    path_stamp.write_text(
        str_stamp.replace(drift.read_commit(path_project), "f" * 40), encoding="utf-8"
    )


@pytest.fixture(params=[_fail_discovery, _advance_stamp], ids=["discovery-fails", "stamp-moves"])
def base_lost_before_the_lock(  # complexity-ok: nested stub, fires between two steps
    remapped_project: tuple[Path, Path],
    *,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, list[str]]:
    """Lose the merge base between an apply's first check and its lock.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path, list of str)
            The project root, the checkout root and, once the base is lost, the stamp then.
    """
    path_project, path_bx = remapped_project
    fn_managed_sources = drift.managed_sources
    fn_attempts_file = updater._attempts_file
    list_stamp: list[str] = []

    def _lose_then_locate(path_root: Path, *, str_branch: str) -> Path:
        str_skip = request.param(path_root)
        list_stamp.append(drift.read_commit(path_root))
        monkeypatch.setattr(updater, "_attempts_file", fn_attempts_file)
        monkeypatch.setattr(
            drift,
            "managed_sources",
            lambda *tuple_args, **dict_kwargs: (
                ("", {}, str_skip) if str_skip else fn_managed_sources(*tuple_args, **dict_kwargs)
            ),
        )
        return fn_attempts_file(path_root, str_branch=str_branch)

    monkeypatch.setattr(updater, "_attempts_file", _lose_then_locate)
    return path_project, path_bx, list_stamp


def test_an_apply_whose_base_is_lost_before_the_lock_writes_nothing(
    base_lost_before_the_lock: tuple[Path, Path, list[str]],
) -> None:
    """The template edit that the new package needs is still pending afterwards."""
    path_project, path_bx, _ = base_lost_before_the_lock

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "src/two/mod.py").read_text(encoding="utf-8") == "mine\n"


def test_an_apply_whose_base_is_lost_before_the_lock_keeps_the_stamp(
    base_lost_before_the_lock: tuple[Path, Path, list[str]],
) -> None:
    """An update that did not run is not recorded as done."""
    path_project, path_bx, list_stamp = base_lost_before_the_lock

    _update(path_project, "--apply", path_bx=path_bx)

    assert [drift.read_commit(path_project)] == list_stamp


@pytest.fixture
def edited_after_a_partial_apply(tmp_path: Path) -> tuple[Path, Path]:
    """Apply an update with one conflict, then edit the other files the run wrote.

    Parameters
    ----------
    tmp_path : pathlib.Path
        A temporary directory to build under.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path)
            The project root and the checkout root.
    """
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base={"a.txt": "base\n", "b.txt": "base\n"},
        dict_ours={"a.txt": "base\n", "b.txt": "mine\n"},
        dict_theirs={"a.txt": "new\n", "b.txt": "new\n", "c.txt": "fresh\n"},
    )
    _update(path_project, "--apply", path_bx=path_bx)
    _write_all(
        path_project,
        dict_files={"a.txt": "new, tweaked\n", "b.txt": "resolved\n", "c.txt": "tweaked\n"},
    )
    return path_project, path_bx


@pytest.mark.parametrize(
    ("str_rel", "str_text"),
    [("a.txt", "new, tweaked\n"), ("c.txt", "tweaked\n")],
    ids=["fast-forwarded", "added"],
)
def test_a_resume_keeps_an_edit_to_a_file_the_update_wrote(
    edited_after_a_partial_apply: tuple[Path, Path], *, str_rel: str, str_text: str
) -> None:
    """A file the first run wrote belongs to the person from then on."""
    path_project, path_bx = edited_after_a_partial_apply

    int_status = _update(path_project, "--apply", path_bx=path_bx)

    assert (int_status, (path_project / str_rel).read_text(encoding="utf-8")) == (0, str_text)


def test_a_marker_line_in_a_file_the_update_never_wrote_does_not_block(tmp_path: Path) -> None:
    """The project's own files may hold a line that looks like a marker."""
    path_project, path_bx, str_head = _scenario(
        tmp_path,
        dict_base=_BASE,
        dict_ours={"a.txt": "mine\n", "notes.txt": "n\n"},
        dict_theirs={"a.txt": "new\n"},
    )
    _update(path_project, "--apply", path_bx=path_bx)
    _write_all(
        path_project, dict_files={"a.txt": "resolved\n", "notes.txt": "<<<<<<< an example\n"}
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_head


def test_a_resume_in_a_repository_with_no_commit_finishes(tmp_path: Path) -> None:
    """An unborn update branch has no ``HEAD`` to compare against, and needs none."""
    path_project, path_bx, str_head = _conflict_then_resolve(tmp_path)
    _git(path_project, "update-ref", "-d", "HEAD")

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == str_head


def test_an_apply_outside_a_git_repository_reports_and_fails(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """Git's refusal is printed with an exit status, not a traceback."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    (path_project / ".git").rename(tmp_path / "moved-git-dir")
    (path_project / ".git").write_text("gitdir: absent\n", encoding="utf-8")

    int_status = _update(path_project, "--apply", path_bx=path_bx)

    assert (int_status, "ERROR: git cannot read" in capsys.readouterr().out) == (1, True)


_A = f"{_COMMON}/a.txt"


def _line(str_src: str, *, str_dst: str) -> str:
    """Return one ``--list-copies`` COPY line for a checkout-relative source.

    Parameters
    ----------
    str_src : str
        Checkout-relative source.
    str_dst : str
        Project-relative destination.

    Returns
    -------
    str
        The tab-separated line.
    """
    return f"echo -e 'COPY\\tfile\\t{str_src}\\t{str_dst}'"


def _tier_scenario(
    path_tmp: Path,
    *,
    dict_base: dict[str, str],
    dict_theirs: dict[str, str],
    dict_ours: dict[str, str],
    list_script: list[str],
) -> tuple[Path, Path]:
    """Build a checkout whose tier has its own scaffold entry, and a project scaffolded from it.

    Parameters
    ----------
    path_tmp : pathlib.Path
        A temporary directory to build under.
    dict_base : dict[str, str]
        Checkout files, by checkout-relative path, at the stamped commit.
    dict_theirs : dict[str, str]
        Checkout files written over them afterwards.
    dict_ours : dict[str, str]
        The project's files.
    list_script : list of str
        Shell lines of the tier's ``--list-copies`` answer, the same at both commits.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path)
        The project root and the checkout root.
    """
    path_bx = path_tmp / "bx"
    _git(path_tmp, "init", "-q", str(path_bx))
    _write_all(
        path_bx,
        dict_files={
            f"templates/{_TIER}/skeleton.meta": "scaffold=bin/scaffold/tier.sh\n",
            "bin/scaffold/tier.sh": "# --list-copies\n" + "\n".join(list_script) + "\n",
            **dict_base,
        },
    )
    _commit_all(path_bx, str_message="base")
    str_base = _git(path_bx, "rev-parse", "HEAD")
    _write_all(path_bx, dict_files=dict_theirs)
    _commit_all(path_bx, str_message="template moves on")
    path_project = path_tmp / "project"
    _git(path_tmp, "init", "-q", str(path_project))
    str_stamp = f"tier: {_TIER}\nblueprintx_commit: {str_base}\nscaffold_commit: {str_base}\n"
    _write_all(path_project, dict_files={drift._PROVENANCE_FILENAME: str_stamp, **dict_ours})
    _commit_all(path_project, str_message="scaffold")
    return path_project, path_bx


def _read(path_file: Path) -> str:
    """Return a project file's text.

    Parameters
    ----------
    path_file : pathlib.Path
        The file.

    Returns
    -------
    str
        Its content.
    """
    return path_file.read_text(encoding="utf-8")


def test_a_file_only_the_tier_entry_copies_is_updated(tmp_path: Path) -> None:
    """The tier's own scaffold entry is asked, not only the shared common step."""
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "base\n"},
        dict_theirs={_A: "new\n"},
        dict_ours={"a.txt": "base\n"},
        list_script=[_line(_A, str_dst="a.txt")],
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert _read(path_project / "a.txt") == "new\n"


def test_an_offline_project_gets_its_offline_copies_updated(tmp_path: Path) -> None:
    """The dry run is told the project is offline, so the offline-only copies are listed."""
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "base\n"},
        dict_theirs={_A: "new\n"},
        dict_ours={"a.txt": "base\n", "bin/git_diff_export.sh": "x\n"},
        list_script=[f'[[ "$SCAFFOLD_LIST_OFFLINE" == true ]] && {_line(_A, str_dst="a.txt")}'],
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert _read(path_project / "a.txt") == "new\n"


_REWRITE = "echo -e 'SED\\tsrc\\ts|chassis\\\\.x|utils.x|g'"


@pytest.fixture
def rewritten_project(tmp_path: Path) -> tuple[Path, Path]:
    """Build a project whose scaffold rewrote an import of the file it copied.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path)
        The project root and the checkout root.
    """
    str_src = f"{_COMMON}/m.py"
    return _tier_scenario(
        tmp_path,
        dict_base={str_src: "import chassis.x\none\n"},
        dict_theirs={str_src: "import chassis.x\ntwo\n"},
        dict_ours={"src/m.py": "import utils.x\none\n"},
        list_script=[_line(str_src, str_dst="src/m.py"), _REWRITE],
    )


def test_a_rewritten_file_is_fast_forwarded_with_the_same_rewrite(
    rewritten_project: tuple[Path, Path],
) -> None:
    """Base and theirs are rewritten as the scaffold did, so the file counts as untouched."""
    path_project, path_bx = rewritten_project

    _update(path_project, "--apply", path_bx=path_bx)

    assert _read(path_project / "src/m.py") == "import utils.x\ntwo\n"


def test_the_drift_report_applies_the_rewrite_too(
    rewritten_project: tuple[Path, Path], *, capsys: pytest.CaptureFixture[str]
) -> None:
    """A scaffold rewrite is not a local edit."""
    path_project, path_bx = rewritten_project

    drift.main(["--root", str(path_project), "--blueprintx-root", str(path_bx)])

    assert "template changed since scaffold: src/m.py" in capsys.readouterr().out


def test_a_rewrite_uses_the_real_package_name(tmp_path: Path) -> None:
    """The dry run names the placeholder package; the project's own name is put in."""
    str_src = f"{_COMMON}/m.py"
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={str_src: "import utils.x\none\n"},
        dict_theirs={str_src: "import utils.x\ntwo\n"},
        dict_ours={"src/pkg/__init__.py": "", "src/pkg/m.py": "import pkg._internal.x\none\n"},
        list_script=[
            _line(str_src, str_dst="src/project/m.py"),
            "echo -e 'SED\\tsrc/project\\ts|utils|project._internal|g'",
        ],
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert _read(path_project / "src/pkg/m.py") == "import pkg._internal.x\ntwo\n"


_UNCOMPARED = {
    "templates/python-common/optional/email/factory.py": "one\n",
    f"templates/{_TIER}/pyproject.toml": "one\n",
    "bin/ci/check_x.sh": "one\n",
    "templates/python-common/ruff/overlay.toml": "one\n",
    _A: "one\n",
}


@pytest.fixture
def uncompared_run(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> tuple[Path, Path, str]:
    """Apply an update that changes template files no comparison covers.

    Returns
    -------
    tuple of (pathlib.Path, pathlib.Path, str)
        The project root, the checkout root and what the updater printed.
    """
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base=_UNCOMPARED,
        dict_theirs=dict.fromkeys(_UNCOMPARED, "two\n"),
        dict_ours={
            "src/utils/email/factory.py": "one\n",
            "pyproject.toml": "rendered\n",
            "bin/check_x.sh": "one\n",
            "ruff.toml": "one\n",
            "a.txt": "one\n",
        },
        list_script=[
            _line(_A, str_dst="a.txt"),
            _line("bin/ci/check_x.sh", str_dst="bin/check_x.sh"),
            "echo -e 'APPEND\\ttemplates/python-common/ruff/overlay.toml\\truff.toml'",
        ],
    )
    _update(path_project, "--apply", path_bx=path_bx)
    return path_project, path_bx, capsys.readouterr().out


@pytest.mark.parametrize(
    "str_rel",
    ["src/utils/email/factory.py", "pyproject.toml", "bin/check_x.sh", "ruff.toml"],
    ids=["same-place", "rendered", "outside-the-policed-roots", "appended"],
)
def test_a_changed_file_that_is_not_compared_is_listed(
    uncompared_run: tuple[Path, Path, str], *, str_rel: str
) -> None:
    """Nothing the template changed stays old without a line saying so."""
    assert f"not compared: {str_rel} (template: " in uncompared_run[2]


def test_a_file_that_is_not_compared_does_not_hold_the_stamp(
    uncompared_run: tuple[Path, Path, str],
) -> None:
    """The update could never clear it, so it must not block every later stamp."""
    assert drift.read_commit(uncompared_run[0]) == _git(uncompared_run[1], "rev-parse", "HEAD")


@pytest.fixture
def pruned_run(tmp_path: Path, *, capsys: pytest.CaptureFixture[str]) -> tuple[Path, str]:
    """Update a project that deleted a file its scaffold delivered.

    Returns
    -------
    tuple of (pathlib.Path, str)
        The project root and what the updater printed.
    """
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "one\n"},
        dict_theirs={_A: "two\n"},
        dict_ours={},
        list_script=[_line(_A, str_dst="a.txt")],
    )
    _update(path_project, "--apply", path_bx=path_bx)
    return path_project, capsys.readouterr().out


def test_a_file_the_project_deleted_is_not_added_back(pruned_run: tuple[Path, str]) -> None:
    """An example module or an opted-out file stays removed."""
    assert not (pruned_run[0] / "a.txt").exists()


def test_a_deleted_file_the_template_changed_is_listed(pruned_run: tuple[Path, str]) -> None:
    """The change is still named."""
    assert "not added back: a.txt" in pruned_run[1]


def test_a_resume_over_restored_files_warns(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """The stamp moves with nothing applied, so the run says so."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    _update(path_project, "--apply", path_bx=path_bx)
    _git(path_project, "checkout", "-q", "--", ".")
    capsys.readouterr()

    _update(path_project, "--apply", path_bx=path_bx)

    assert "back to its original content" in capsys.readouterr().out


def test_a_resume_over_a_kept_update_does_not_warn(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """A resolution that is not the old text is not a restore."""
    path_project, path_bx, _ = _conflict_then_resolve(tmp_path)
    capsys.readouterr()

    _update(path_project, "--apply", path_bx=path_bx)

    assert "WARNING" not in capsys.readouterr().out


def test_a_lock_file_that_cannot_be_opened_is_an_error_line(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory in the lock file's place ends in ``ERROR:``, not a traceback."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    (path_project / _STR_LOCK).mkdir()

    int_status = _update(path_project, "--apply", path_bx=path_bx)

    assert (int_status, "ERROR: cannot lock" in capsys.readouterr().out) == (1, True)


def test_a_dry_run_works_without_sqlite(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only ``--apply`` takes the lock, so only it may need ``sqlite3``."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    monkeypatch.setitem(sys.modules, "sqlite3", None)
    monkeypatch.setitem(sys.modules, "template_update", updater)
    cls_module = _load("template_update")

    cls_module.main(["--root", str(path_project), "--blueprintx-root", str(path_bx)])

    assert "fast-forward: a.txt" in capsys.readouterr().out


def test_an_unnamed_package_reports_only_the_changed_placeholder_files(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """A placeholder file the template left alone needs no hand work."""
    path_project, path_bx, _ = _scenario(
        tmp_path,
        dict_base={"src/project/same.py": "s\n", "src/project/mod.py": "old\n", **_BASE},
        dict_ours={"README.md": "x\n"},
        dict_theirs={"src/project/same.py": "s\n", "src/project/mod.py": "new\n", **_BASE},
    )

    _update(path_project, path_bx=path_bx)

    assert "same.py" not in capsys.readouterr().out


def test_a_fresh_clone_of_an_up_to_date_update_branch_exits_zero(tmp_path: Path) -> None:
    """A clone has no merge record, and with nothing to write it needs none."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    _update(path_project, "--apply", path_bx=path_bx)
    _commit_all(path_project, str_message="update")
    _git(tmp_path, "clone", "-q", str(path_project), "clone")

    assert _update(tmp_path / "clone", "--apply", path_bx=path_bx) == 0


@pytest.mark.parametrize("str_name", ["a;w x", "my-pkg"])
def test_a_folder_that_is_not_an_identifier_is_not_the_package(
    tmp_path: Path, *, str_name: str
) -> None:
    """The name goes into ``sed`` expressions, so only an identifier is accepted."""
    _write_all(tmp_path, dict_files={f"src/{str_name}/__init__.py": ""})

    assert drift.real_package(tmp_path) is None


@pytest.mark.parametrize("str_tier", ["../python-common", f"{_TIER}/..", "..", "absent"])
def test_a_tier_that_is_not_a_template_directory_skips(tmp_path: Path, *, str_tier: str) -> None:
    """The stamp's tier is joined into a path, so it must name a directory of ``templates/``."""
    path_project, path_bx = _tier_scenario(
        tmp_path, dict_base={_A: "a\n"}, dict_theirs={_A: "b\n"}, dict_ours={}, list_script=[]
    )
    _write(path_project, str_rel=drift._PROVENANCE_FILENAME, str_text=f"tier: {str_tier}\n")

    str_skip = drift.managed_sources(path_project, path_blueprintx=path_bx)[2]

    assert str_skip.startswith("SKIPPED: the stamped tier")


def test_a_scaffold_entry_outside_bin_scaffold_is_not_run(tmp_path: Path) -> None:
    """``scaffold=`` names a script that gets executed, so it stays inside ``bin/scaffold``."""
    _, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "a\n"},
        dict_theirs={
            f"templates/{_TIER}/skeleton.meta": "scaffold=bin/scaffold/../outside.sh\n",
            "bin/outside.sh": "# --list-copies\n" + _line(_A, str_dst="a.txt") + "\n",
        },
        dict_ours={},
        list_script=[],
    )

    assert drift.required_sources(path_bx, str_tier=_TIER) == {}


def test_a_deleted_file_alone_still_moves_the_stamp(tmp_path: Path) -> None:
    """With nothing to write, ``--apply`` records the commit whose changes it listed."""
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "one\n"},
        dict_theirs={_A: "two\n"},
        dict_ours={},
        list_script=[_line(_A, str_dst="a.txt")],
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert drift.read_commit(path_project) == _git(path_bx, "rev-parse", "HEAD")


def test_a_dry_run_that_listed_changes_does_not_say_up_to_date(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """An uncompared change is still a change."""
    str_src = f"templates/{_TIER}/pyproject.toml"
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "a\n", str_src: "one\n"},
        dict_theirs={str_src: "two\n"},
        dict_ours={"a.txt": "a\n", "pyproject.toml": "rendered\n"},
        list_script=[_line(_A, str_dst="a.txt")],
    )

    _update(path_project, path_bx=path_bx)

    assert "up to date" not in capsys.readouterr().out


def test_a_file_a_later_update_delivered_stays_deleted(tmp_path: Path) -> None:
    """The list at ``blueprintx_commit`` covers what arrived after the scaffold."""
    str_new = f"{_COMMON}/b.txt"
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "a\n"},
        dict_theirs={
            str_new: "one\n",
            "bin/scaffold/tier.sh": "# --list-copies\n"
            + _line(_A, str_dst="a.txt")
            + "\n"
            + _line(str_new, str_dst="b.txt")
            + "\n",
        },
        dict_ours={"a.txt": "a\n"},
        list_script=[_line(_A, str_dst="a.txt")],
    )
    str_then = drift.read_commit(path_project)
    path_stamp = path_project / drift._PROVENANCE_FILENAME
    str_stamp = _read(path_stamp).replace(
        f"blueprintx_commit: {str_then}",
        f"blueprintx_commit: {_git(path_bx, 'rev-parse', 'HEAD')}",
    )
    path_stamp.write_text(str_stamp, encoding="utf-8")
    _write(path_bx, str_rel=str_new, str_text="two\n")
    _commit_all(path_bx, str_message="template moves again")

    _update(path_project, "--apply", path_bx=path_bx)

    assert not (path_project / "b.txt").exists()


def test_unknown_deletions_are_said_out_loud(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """When no commit can list its copies, missing files are added, with a line saying so."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours={}, dict_theirs={"a.txt": "new\n"}
    )

    _update(path_project, path_bx=path_bx)

    assert "cannot tell which files you deleted" in capsys.readouterr().out


def test_apply_without_sqlite_is_an_error_line(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--apply`` needs the lock; a Python built without ``sqlite3`` is told so."""
    path_project, path_bx, _ = _scenario(
        tmp_path, dict_base=_BASE, dict_ours=_BASE, dict_theirs={"a.txt": "new\n"}
    )
    monkeypatch.setitem(sys.modules, "sqlite3", None)

    int_status = _update(path_project, "--apply", path_bx=path_bx)

    assert (int_status, "ERROR: --apply needs sqlite3" in capsys.readouterr().out) == (1, True)


def test_a_rewrite_sed_refuses_is_an_error_line(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed comparison ends in ``ERROR:``, not a traceback."""
    str_src = f"{_COMMON}/m.py"
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={str_src: "one\n"},
        dict_theirs={str_src: "two\n"},
        dict_ours={"src/m.py": "one\n"},
        list_script=[
            _line(str_src, str_dst="src/m.py"),
            "echo -e 'SED\\tsrc\\ts|(|x'",
        ],
    )

    int_status = _update(path_project, path_bx=path_bx)

    assert (
        int_status,
        "ERROR: cannot compare with the template: sed" in capsys.readouterr().out,
    ) == (1, True)


def test_a_roster_enabled_after_the_scaffold_gets_its_file(tmp_path: Path) -> None:
    """A file only the roster choice delivers was never received by a project that declined."""
    str_other = f"{_COMMON}/b.txt"
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "one\n", str_other: "b\n"},
        dict_theirs={_A: "two\n"},
        dict_ours={"b.txt": "b\n"},
        list_script=[
            '[[ "$*" == *"--roster true"* ]] && ' + _line(_A, str_dst="a.txt"),
            _line(str_other, str_dst="b.txt"),
        ],
    )
    path_stamp = path_project / drift._PROVENANCE_FILENAME
    path_stamp.write_text(_read(path_stamp) + "review_bot_roster: true\n", encoding="utf-8")
    _commit_all(path_project, str_message="opt in")

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / "a.txt").exists()


def test_a_github_file_is_added_even_when_an_old_commit_listed_it(tmp_path: Path) -> None:
    """A project scaffolded offline never received ``.github/``, and may be online now."""
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "one\n"},
        dict_theirs={_A: "two\n"},
        dict_ours={},
        list_script=[_line(_A, str_dst=".github/w.yml")],
    )

    _update(path_project, "--apply", path_bx=path_bx)

    assert (path_project / ".github/w.yml").exists()


def test_a_rewrite_sed_refuses_leaves_the_drift_report_at_exit_zero(
    tmp_path: Path, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """The report says nothing was proven instead of ending in a traceback."""
    str_src = f"{_COMMON}/m.py"
    path_project, path_bx = _tier_scenario(
        tmp_path,
        dict_base={str_src: "one\n"},
        dict_theirs={str_src: "two\n"},
        dict_ours={"src/m.py": "one\n"},
        list_script=[
            _line(str_src, str_dst="src/m.py"),
            "echo -e 'SED\\tsrc\\ts|(|x'",
        ],
    )

    int_status = drift.main(["--root", str(path_project), "--blueprintx-root", str(path_bx)])

    assert (int_status, "SKIPPED content drift: sed" in capsys.readouterr().out) == (0, True)


def test_a_placeholder_source_missing_from_the_checkout_is_skipped(tmp_path: Path) -> None:
    """A listed file deleted from the working tree cannot be read, and must not raise."""
    _, path_bx = _tier_scenario(
        tmp_path,
        dict_base={_A: "one\n"},
        dict_theirs={_A: "two\n"},
        dict_ours={},
        list_script=[_line(f"{_COMMON}/gone.py", str_dst="src/project/gone.py")],
    )

    list_unmapped = drift.unmapped_relpaths(
        tmp_path, path_blueprintx=path_bx, str_tier=_TIER, str_commit="HEAD"
    )

    assert list_unmapped == []
