r"""Every poe task must keep its working directory when the project is on a network share.

poe reads the working directory with its own template parser, which takes ``\\`` for an escaped
backslash and so breaks a share path. See docs/troubleshooting.md in BlueprintX.
"""

import importlib
import importlib.util
import tomllib
from pathlib import Path, PureWindowsPath

import pytest

_PATH_ROOT = Path(__file__).resolve().parents[2]
_STR_SHARE = r"\\server\share\team\project"
_SKIP_OLD_POE = pytest.mark.skipif(
    importlib.util.find_spec("poethepoet.env.template") is not None,
    reason="poethepoet below 0.46 reads a share path correctly",
)


def working_dir_on_share(str_cwd: str) -> PureWindowsPath:
    """Resolve a task's working directory the way poe does, for a project on a share.

    Parameters
    ----------
    str_cwd : str
        The task's ``cwd`` option, or the share path itself when the task has none.

    Returns
    -------
    PureWindowsPath
        The directory poe would run the task in.
    """
    cls_parser = importlib.import_module("poethepoet.helpers.parse")
    str_resolved = cls_parser.parse_template(str_cwd).resolve({})
    return PureWindowsPath(_STR_SHARE).joinpath(str_resolved)


_LIST_TASKS = [
    pytest.param(dict_task, id=str_name)
    for path_file in sorted(_PATH_ROOT.glob("poe_tasks*.toml"))
    for str_name, dict_task in tomllib.loads(path_file.read_text(encoding="utf-8"))["tool"]["poe"][
        "tasks"
    ].items()
]


@_SKIP_OLD_POE
@pytest.mark.parametrize("dict_task", _LIST_TASKS)
def test_task_runs_inside_a_project_on_a_network_share(dict_task: dict) -> None:
    """A task must not lose the project folder when the project path is a share path.

    Parameters
    ----------
    dict_task : dict
        One task table read from a ``poe_tasks*.toml`` file.
    """
    path_cwd = working_dir_on_share(dict_task.get("cwd", _STR_SHARE))
    assert path_cwd.is_relative_to(_STR_SHARE)


@_SKIP_OLD_POE
def test_a_share_path_read_by_poe_leaves_the_project() -> None:
    """Should-fail witness: the default (the share path itself) is what poe breaks."""
    assert not working_dir_on_share(_STR_SHARE).is_relative_to(_STR_SHARE)


def test_the_task_files_were_found() -> None:
    """An empty glob would skip the parametrized test and report nothing wrong."""
    assert _LIST_TASKS
