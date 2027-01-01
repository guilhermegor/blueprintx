"""Every poe task must declare a working directory that survives a network share.

Without one, poe takes the project's own path, which it cannot read back when the project is on a
network share. See docs/troubleshooting.md in BlueprintX.
"""

import pathlib
import re
import tomllib

import pytest


_PATH_ROOT = pathlib.Path(__file__).resolve().parents[2]
_RE_FOLDER_WITHOUT_BACKSLASH = re.compile(r"[^\\]+")


def read_cwd(obj_task: object) -> str:
    """Return the working directory a task declares.

    Parameters
    ----------
    obj_task : object
        One task as read from TOML: a table, or a shorthand string or list.

    Returns
    -------
    str
        The declared ``cwd``, or an empty string when the task has none.
    """
    return obj_task.get("cwd", "") if isinstance(obj_task, dict) else ""


_LIST_TASKS = [
    pytest.param(obj_task, id=str_name)
    for path_file in sorted(_PATH_ROOT.glob("poe_tasks*.toml"))
    for str_name, obj_task in tomllib.loads(path_file.read_text(encoding="utf-8"))
    .get("tool", {})
    .get("poe", {})
    .get("tasks", {})
    .items()
]


@pytest.mark.parametrize("obj_task", _LIST_TASKS)
def test_task_declares_a_cwd_without_a_backslash(obj_task: object) -> None:
    """A task without its own folder fails to start from a network share.

    Parameters
    ----------
    obj_task : object
        One task read from a ``poe_tasks*.toml`` file.
    """
    assert _RE_FOLDER_WITHOUT_BACKSLASH.fullmatch(read_cwd(obj_task)), (
        'no cwd, or a cwd with a backslash: write the task as a table with cwd = "." '
        "(a shorthand or list-form task has no cwd)"
    )


def test_the_task_files_hold_tasks() -> None:
    """An empty glob would skip the parametrized test and report nothing wrong."""
    assert _LIST_TASKS
