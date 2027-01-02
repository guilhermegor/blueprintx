"""Unit tests for the post-install import verifier (blueprintx#127).

`bin/lib/pip_fallback.sh` used to treat "`pip install` returned 0" as the last word on
whether a pip-fallback bootstrap succeeded. That is exactly the probe blueprintx#127 calls
out as a lie: a blocked corporate index can report a requirement "already satisfied"
without ever contacting it, or a batch install can fail in a way the caller never checked,
leaving an empty `.venv` behind a green exit. These tests pin the SHOULD-FAIL behaviour —
a requirement that is not actually importable must be reported and must fail the run — so
a regression back to "did pip exit 0" is caught here rather than the first time someone
hits a real blocked proxy.
"""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest


_LIB = Path(__file__).resolve().parents[2] / "bin" / "lib"


def _load() -> ModuleType:
    """Load ``bin/lib/verify_venv_imports.py`` by path (``bin/lib/`` is not a package).

    Returns
    -------
    ModuleType
        The imported module.
    """
    cls_spec = importlib.util.spec_from_file_location(
        "verify_venv_imports", _LIB / "verify_venv_imports.py"
    )
    cls_module = importlib.util.module_from_spec(cls_spec)
    sys.modules["verify_venv_imports"] = cls_module
    cls_spec.loader.exec_module(cls_module)
    return cls_module


MODULE = _load()


@pytest.mark.parametrize(
    ("str_line", "str_name"),
    [
        ("httpx[http2]>=0.27 ; python_version >= '3.11'", "httpx"),
        ("pytest  # dev group", "pytest"),
    ],
    ids=["extras-and-marker", "trailing-comment"],
)
def test_requirement_name_strips_extras_markers_and_comments(
    str_line: str, *, str_name: str
) -> None:
    """A real requirement line reduces to its bare distribution name.

    Parameters
    ----------
    str_line : str
        A requirement line.
    str_name : str
        The bare distribution name it reduces to.
    """
    assert MODULE.requirement_name(str_line) == str_name


@pytest.mark.parametrize("str_line", ["", "   ", "# a comment"], ids=["empty", "blank", "comment"])
def test_requirement_name_blank_and_comment_lines_are_none(str_line: str) -> None:
    """Blank lines and full-line comments carry no distribution to check.

    Parameters
    ----------
    str_line : str
        A line with no distribution on it.
    """
    assert MODULE.requirement_name(str_line) is None


def test_check_requirement_real_installed_package_passes() -> None:
    """A distribution that is genuinely installed and importable reports no problem.

    ``pytest`` is a dev-dependency of this very project, so it is always present in the
    interpreter running this test — the positive control for the probe.
    """
    assert MODULE.check_requirement("pytest>=8.0") is None


def test_check_requirement_one_importable_top_level_name_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A distribution whose ``top_level.txt`` lists one unimportable name still passes."""
    monkeypatch.setattr(
        MODULE, "top_level_imports", lambda _name: ["PyISAPI_loader_xyz", "pytest"]
    )
    assert MODULE.check_requirement("pywin32") is None


def test_check_requirement_no_top_level_name_imports_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SHOULD-FAIL WITNESS: when no listed name imports, the distribution is rejected."""
    monkeypatch.setattr(MODULE, "top_level_imports", lambda _name: ["nope_xyz_1", "nope_xyz_2"])
    assert "nope_xyz_2" in MODULE.check_requirement("pywin32")


def test_check_requirement_missing_package_is_reported() -> None:
    """SHOULD-FAIL WITNESS: a declared-but-absent package must be named, not waved through.

    This is the exact shape of the defect blueprintx#127 reports: a package pip claims (or
    pyproject declares) as installed that is not actually there. A silent ``None`` here
    would reintroduce the "empty .venv reported as success" failure this file exists to
    catch.
    """
    str_problem = MODULE.check_requirement("definitely-not-a-real-package-xyz-127")
    assert "definitely-not-a-real-package-xyz-127" in str_problem


def test_check_requirement_missing_package_says_not_installed() -> None:
    """The finding for an absent package says it is not installed."""
    str_problem = MODULE.check_requirement("definitely-not-a-real-package-xyz-127")
    assert "not installed" in str_problem


def test_main_empty_requirements_file_passes(tmp_path: Path) -> None:
    """A group with genuinely zero requirements is not a failure — nothing to verify."""
    path_req = tmp_path / "requirements.txt"
    path_req.write_text("", encoding="utf-8")

    int_exit = _run_main(path_req)
    assert int_exit == 0


def test_main_unimportable_requirement_fails_loud(tmp_path: Path) -> None:
    """SHOULD-FAIL WITNESS: the CLI entrypoint refuses when a requirement cannot import.

    This is what ``pip_fallback.sh`` actually shells out to. A regression that makes this
    return 0 on a broken venv is the regression that reopens blueprintx#127.
    """
    path_req = tmp_path / "requirements.txt"
    path_req.write_text("definitely-not-a-real-package-xyz-127>=1.0\n", encoding="utf-8")

    int_exit = _run_main(path_req)
    assert int_exit == 1


def _run_main(path_req: Path) -> int:
    """Invoke ``MODULE.main()`` with argv patched to point at ``path_req``.

    Parameters
    ----------
    path_req : pathlib.Path
        The requirements file to verify.

    Returns
    -------
    int
        ``main()``'s own return code.
    """
    list_argv_saved = sys.argv[:]
    sys.argv = ["verify_venv_imports.py", str(path_req)]
    try:
        return MODULE.main()
    finally:
        sys.argv = list_argv_saved


def test_marker_is_evaluated_with_the_copy_pip_ships(monkeypatch: pytest.MonkeyPatch) -> None:
    """An offline venv has pip but not ``packaging``, and its markers still count."""
    cls_pip_copy = SimpleNamespace(Marker=lambda _s: SimpleNamespace(evaluate=lambda: False))
    monkeypatch.setitem(sys.modules, "packaging.markers", None)
    monkeypatch.setitem(sys.modules, "pip._vendor.packaging.markers", cls_pip_copy)
    assert not MODULE.requirement_is_active("pywin32>=306 ; sys_platform == 'no-such-os'")


def test_unevaluable_marker_is_verified_not_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no marker library a marked requirement is still checked, never silently dropped."""
    monkeypatch.setitem(sys.modules, "packaging.markers", None)
    monkeypatch.setitem(sys.modules, "pip._vendor.packaging.markers", None)
    assert MODULE.requirement_is_active('foo; python_version < "3.0"') is True


def test_check_requirement_empty_exception_message_is_reported(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """SHOULD-FAIL WITNESS: an import raising ``RuntimeError()`` (empty text) is a failure."""
    (tmp_path / "empty_msg_xyz.py").write_text("raise RuntimeError()\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(MODULE, "top_level_imports", lambda _name: ["empty_msg_xyz"])
    assert "RuntimeError" in MODULE.check_requirement("pywin32")


def test_check_requirement_with_no_modules_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """An installed distribution whose ``top_level.txt`` is blank has nothing to import."""
    monkeypatch.setattr(MODULE, "top_level_imports", lambda _name: [])
    assert MODULE.check_requirement("some-metapackage") is None


if __name__ == "__main__":
    pytest.main([__file__])


def test_a_broken_module_beside_a_working_one_is_named(
    monkeypatch: pytest.MonkeyPatch, *, capsys: pytest.CaptureFixture[str]
) -> None:
    """The failing module is printed, so a needed one is not discovered only at runtime.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replaces the metadata lookup.
    capsys : pytest.CaptureFixture[str]
        Captures the warning.
    """
    monkeypatch.setattr(
        MODULE, "top_level_imports", lambda _: ["json", "module_that_does_not_exist"]
    )

    MODULE.check_requirement("pytest>=8")

    assert "module_that_does_not_exist" in capsys.readouterr().err
