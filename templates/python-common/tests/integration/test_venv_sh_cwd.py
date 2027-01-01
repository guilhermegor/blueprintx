"""Integration tests for ``bin/venv.sh`` working-directory handling (blueprintx#1405)."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


PATH_VENV_SH = Path(__file__).resolve().parents[2] / "bin" / "venv.sh"
STR_BASH = shutil.which("bash") or "bash"
STR_BOOTSTRAP_STUB = (
    'bootstrap_init() { PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"; PYTHON=python3; }\n'
    "ensure_python_version() { :; }\n"
    "wire_corporate_ca() { :; }\n"
    'run_poetry() { pwd -P >> "$CWD_LOG"; }\n'
)
STR_PIP_FALLBACK_STUB = (
    "pip_fallback_ensure_project_poetry() { return 0; }\n"
    "pip_fallback_poetry_env_is_local() { return 0; }\n"
)


def write_stub(path_file: Path, str_body: str) -> None:
    """Write one stub file, creating its parent directories.

    Parameters
    ----------
    path_file : Path
        Destination of the stub.
    str_body : str
        Shell source to write.

    Returns
    -------
    None
    """
    path_file.parent.mkdir(parents=True, exist_ok=True)
    path_file.write_text(str_body)


def test_venv_sh_runs_from_project_root_not_callers_cwd(tmp_path: Path) -> None:
    """Every Poetry-adjacent step must run in PROJECT_ROOT, whatever the caller's cwd.

    ``venv.sh`` is run by absolute path from a second directory; the stubbed steps
    record their cwd, which must be the project root, never the caller's directory.

    Parameters
    ----------
    tmp_path : Path
        Pytest-provided temporary directory.

    Returns
    -------
    None
    """
    path_project = tmp_path / "project"
    path_other = tmp_path / "other_poetry_project"
    path_other.mkdir()
    write_stub(path_project / "bin" / "ensure_env.sh", "")
    write_stub(path_project / "bin" / "lib" / "common.sh", "print_status() { :; }\n")
    write_stub(path_project / "bin" / "lib" / "pip_fallback.sh", STR_PIP_FALLBACK_STUB)
    write_stub(path_project / "bin" / "lib" / "bootstrap.sh", STR_BOOTSTRAP_STUB)
    shutil.copy(PATH_VENV_SH, path_project / "bin" / "venv.sh")
    path_log = tmp_path / "cwd.log"

    cls_proc = subprocess.run(  # noqa: S603
        [STR_BASH, str(path_project / "bin" / "venv.sh")],
        cwd=path_other,
        env={**os.environ, "CWD_LOG": str(path_log)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert cls_proc.returncode == 0, cls_proc.stderr
    assert set(path_log.read_text().splitlines()) == {str(path_project.resolve())}


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_venv_sh_never_trusts_a_folder_owned_by_someone_else(tmp_path: Path) -> None:
    """Environment setup must not write ``safe.directory``: only ``poe precommit`` may.

    Parameters
    ----------
    tmp_path : Path
        Holds the project, a git repository and a fake home.

    Returns
    -------
    None
    """
    path_bin = tmp_path / "project" / "bin"
    path_bin.parent.mkdir()
    shutil.copytree(PATH_VENV_SH.parent, path_bin)
    path_script = path_bin / "venv.sh"
    str_text = path_script.read_text(encoding="utf-8")
    path_script.write_text(str_text.replace('\nmain "$@"\n', "\n"), encoding="utf-8")
    path_config = tmp_path / "gitconfig"
    dict_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(  # noqa: S603
        [str(shutil.which("git")), "init", "-q", str(path_bin.parent)], check=True, env=dict_env
    )

    subprocess.run(  # noqa: S603
        [STR_BASH, "-c", 'source "$1"; install_git_hooks', "_", path_script.as_posix()],
        capture_output=True,
        check=True,
        cwd=path_bin.parent,
        env={
            **dict_env,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1",
            "GIT_CONFIG_GLOBAL": str(path_config),
            "HOME": str(tmp_path),
        },
    )

    assert not path_config.exists()
