"""Unit tests for ``bin/venv.sh`` working-directory handling (blueprintx#1405)."""

import os
from pathlib import Path
import shutil
import subprocess


_PATH_VENV_SH = Path(__file__).resolve().parents[2] / "bin" / "venv.sh"
_STR_BASH = shutil.which("bash") or "bash"

_DICT_STUBS = {
    "bin/ensure_env.sh": "",
    "bin/lib/common.sh": "print_status() { :; }\n",
    "bin/lib/pip_fallback.sh": (
        "pip_fallback_ensure_project_poetry() { return 0; }\n"
        "pip_fallback_poetry_env_is_local() { return 0; }\n"
    ),
    "bin/lib/bootstrap.sh": (
        'bootstrap_init() { PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"; PYTHON=python3; }\n'
        "ensure_python_version() { :; }\n"
        "wire_corporate_ca() { :; }\n"
        # fake Poetry: records the cwd every call would act on
        'run_poetry() { pwd -P >> "$CWD_LOG"; }\n'
    ),
}


def _clean_git_env() -> dict[str, str]:
    """Return the process environment without inherited ``GIT_*`` variables.

    Returns
    -------
    dict[str, str]
        Sanitised environment copy.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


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
    for str_rel, str_body in _DICT_STUBS.items():
        path_file = path_project / str_rel
        path_file.parent.mkdir(parents=True, exist_ok=True)
        path_file.write_text(str_body)
    shutil.copy(_PATH_VENV_SH, path_project / "bin" / "venv.sh")
    path_log = tmp_path / "cwd.log"
    dict_env = {**_clean_git_env(), "CWD_LOG": str(path_log)}

    cls_proc = subprocess.run(  # noqa: S603
        [_STR_BASH, str(path_project / "bin" / "venv.sh")],
        cwd=path_other,
        env=dict_env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert cls_proc.returncode == 0, cls_proc.stderr
    set_cwds = set(path_log.read_text().splitlines())
    assert set_cwds == {str(path_project.resolve())}
