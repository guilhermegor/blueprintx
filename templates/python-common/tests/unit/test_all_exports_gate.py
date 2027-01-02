"""Unit tests for the ``__all__`` completeness gate (``bin/check_all_exports.py``).

The should-PASS cases carry as much weight as the should-fail ones. A gate exercised only on
what it rejects has been shown to reject, not to discriminate — and this one rests on two
distinctions a blunter rule would flatten: a package **without** ``__all__`` is out of scope,
and a name a submodule merely **imported** is not a name it defines.
"""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

import pytest


def _load_gate() -> ModuleType:
    """Import ``bin/check_all_exports.py`` as a module.

    Returns
    -------
    ModuleType
        The loaded gate module.
    """
    path_gate = Path(__file__).resolve().parents[2] / "bin" / "check_all_exports.py"
    cls_spec = importlib.util.spec_from_file_location("_check_all_exports", path_gate)
    assert cls_spec is not None
    assert cls_spec.loader is not None
    cls_module = importlib.util.module_from_spec(cls_spec)
    cls_spec.loader.exec_module(cls_module)
    return cls_module


def _package(tmp_path: Path, *, str_init: str, str_member: str) -> Path:
    """Write a two-file package and return its ``__init__.py``.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Directory to build in.
    str_init : str
        Source of ``__init__.py``.
    str_member : str
        Source of the sibling submodule ``member.py``.

    Returns
    -------
    pathlib.Path
        Path to the written ``__init__.py``.
    """
    path_pkg = tmp_path / "pkg"
    path_pkg.mkdir(exist_ok=True)
    path_init = path_pkg / "__init__.py"
    path_init.write_text(str_init, encoding="utf-8")
    (path_pkg / "member.py").write_text(str_member, encoding="utf-8")
    return path_init


def _sole(list_problems: list[str]) -> str:
    """Return the one problem reported, asserting there is exactly one.

    The count is a precondition of the content claim (blueprintx#544), not a second
    behaviour: indexing ``[0]`` of an empty list raises an ``IndexError`` naming neither
    the gate nor the package.

    Parameters
    ----------
    list_problems : list of str
        Whatever the gate reported.

    Returns
    -------
    str
        The single problem.
    """
    assert len(list_problems) == 1, list_problems
    return list_problems[0]


def test_complete_export_list_passes(tmp_path: Path) -> None:
    """Every public member named in ``__all__`` → no problems."""
    path_init = _package(
        tmp_path,
        str_init='__all__ = ["THING", "helper"]\n',
        str_member="THING = 1\ndef helper():\n    pass\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_member_missing_from_all_is_flagged(tmp_path: Path) -> None:
    """A defined-but-unexported member is named in the failure.

    This is the exact hole an introspective test cannot see: discovering the family through the
    export list just yields one fewer item, so the suite passes by not looking.
    """
    path_init = _package(
        tmp_path, str_init='__all__ = ["THING"]\n', str_member="THING = 1\nOTHER = 2\n"
    )

    assert "OTHER" in _sole(_load_gate().check_package(path_init))


def test_a_tuple_all_is_read_like_a_list(tmp_path: Path) -> None:
    """``__all__`` may be a tuple; reading only the list form reports everything as missing."""
    path_init = _package(
        tmp_path,
        str_init='__all__ = ("THING", "helper")\n',
        str_member="THING = 1\ndef helper():\n    pass\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_package_without_all_is_out_of_scope(tmp_path: Path) -> None:
    """No ``__all__`` means no promise, so nothing to enforce."""
    path_init = _package(tmp_path, str_init="# no exports declared\n", str_member="THING = 1\n")
    assert _load_gate().check_package(path_init) == []


def test_an_imported_name_is_not_required_to_be_exported(tmp_path: Path) -> None:
    """A name the submodule imported belongs to whoever defined it.

    Requiring re-export of everything a module pulls in would force the package to publish its
    own dependencies as public API.
    """
    path_init = _package(
        tmp_path,
        str_init='__all__ = ["THING"]\n',
        str_member="from pathlib import Path\n\nTHING = 1\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_private_members_are_not_required_to_be_exported(tmp_path: Path) -> None:
    """An underscore-prefixed name is deliberately not public."""
    path_init = _package(
        tmp_path, str_init='__all__ = ["THING"]\n', str_member="THING = 1\n_INTERNAL = 2\n"
    )
    assert _load_gate().check_package(path_init) == []


def test_annotated_assignment_counts_as_a_definition(tmp_path: Path) -> None:
    """``NAME: int = 1`` defines a public name just as ``NAME = 1`` does."""
    path_init = _package(
        tmp_path, str_init='__all__ = ["THING"]\n', str_member="THING = 1\nOTHER: int = 2\n"
    )
    assert "OTHER" in _load_gate().check_package(path_init)[0]


def test_zero_discovery_fails_instead_of_reporting_success(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scanning nothing must exit non-zero, never green."""
    cls_gate = _load_gate()
    monkeypatch.setattr(cls_gate, "_SRC", tmp_path / "empty")
    (tmp_path / "empty").mkdir()
    assert cls_gate.main() == 1


_PATH_CONTRACTS_INIT = (
    Path(__file__).resolve().parents[2] / "src" / "config" / "contracts" / "__init__.py"
)


@pytest.mark.skipif(
    not _PATH_CONTRACTS_INIT.is_file(), reason="contracts package ships to service tiers only"
)
def test_the_shipped_contracts_package_passes_the_gate() -> None:
    """The template's own export list is complete.

    The gate enters green rather than with a debt to pay — a gate that ships already failing
    teaches its first reader to skip it.
    """
    assert _load_gate().check_package(_PATH_CONTRACTS_INIT) == []


def test_all_name_defined_under_internal_is_flagged(tmp_path: Path) -> None:
    """Re-exporting an ``_internal`` name through ``__all__`` breaks the underscore's promise."""
    path_init = _package(
        tmp_path,
        str_init='from pkg._internal.config.schemas import Doc\n\n__all__ = ["Doc"]\n',
        str_member="",
    )
    assert "is defined under _internal" in _sole(_load_gate().check_package(path_init))


def test_all_module_alias_of_internal_import_is_flagged(tmp_path: Path) -> None:
    """``import pkg._internal.x as schemas`` bound into ``__all__`` exposes an internal module."""
    path_init = _package(
        tmp_path,
        str_init='import pkg._internal.config.schemas as schemas\n\n__all__ = ["schemas"]\n',
        str_member="",
    )
    assert "is defined under _internal" in _sole(_load_gate().check_package(path_init))


def test_all_name_reexported_through_public_sibling_is_flagged(tmp_path: Path) -> None:
    """A name a public sibling took from ``_internal`` is still defined there."""
    path_init = _package(
        tmp_path,
        str_init='from .member import Doc\n\n__all__ = ["Doc"]\n',
        str_member="from pkg._internal.config.schemas import Doc\n",
    )
    assert "is defined under _internal" in _sole(_load_gate().check_package(path_init))


def test_function_local_internal_import_does_not_flag_public_name(tmp_path: Path) -> None:
    """An ``_internal`` import inside a function cannot shadow a public module-level name."""
    path_init = _package(
        tmp_path,
        str_init='from pkg.member import run\n\n__all__ = ["run"]\n\n\n'
        "def helper() -> None:\n    from pkg._internal.x import run\n",
        str_member="def run() -> None:\n    return None\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_all_name_from_public_module_is_not_flagged(tmp_path: Path) -> None:
    """A name imported from a public sibling is untouched by the ``_internal`` guard."""
    path_init = _package(
        tmp_path,
        str_init='from pkg.member import THING\n\n__all__ = ["THING"]\n',
        str_member="THING = 1\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_checkout_path_named_internal_does_not_disable_guard(tmp_path: Path) -> None:
    """A project checked out under a directory called ``_internal`` is still guarded."""
    (tmp_path / "_internal" / "proj").mkdir(parents=True)
    path_init = _package(
        tmp_path / "_internal" / "proj",
        str_init='from pkg._internal.config.schemas import Doc\n\n__all__ = ["Doc"]\n',
        str_member="",
    )
    assert "is defined under _internal" in _sole(_load_gate().check_package(path_init))


def test_internal_package_itself_is_out_of_scope(tmp_path: Path) -> None:
    """The ``_internal`` package's own ``__init__`` may export its own names."""
    path_dir = tmp_path / "pkg" / "_internal"
    path_dir.mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    path_init = path_dir / "__init__.py"
    path_init.write_text(
        'from pkg._internal.config.schemas import Doc\n\n__all__ = ["Doc"]\n', encoding="utf-8"
    )
    assert _load_gate().check_package(path_init) == []


def _tree(tmp_path: Path, *, str_init: str, dict_files: dict[str, str]) -> Path:
    """Write ``pkg/__init__.py`` plus arbitrary files below ``pkg`` and return the init.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Directory to build in.
    str_init : str
        Source of ``pkg/__init__.py``.
    dict_files : dict[str, str]
        Path below ``pkg`` mapped to its source.

    Returns
    -------
    pathlib.Path
        Path to the written ``__init__.py``.
    """
    path_pkg = tmp_path / "pkg"
    path_pkg.mkdir(exist_ok=True)
    path_init = path_pkg / "__init__.py"
    path_init.write_text(str_init, encoding="utf-8")
    tuple(
        map(
            lambda tuple_item: _write(path_pkg, str_rel=tuple_item[0], str_source=tuple_item[1]),
            dict_files.items(),
        )
    )
    return path_init


def _write(path_base: Path, *, str_rel: str, str_source: str) -> None:
    """Write one file below a base directory, creating its parents.

    Parameters
    ----------
    path_base : pathlib.Path
        Directory the relative path is resolved against.
    str_rel : str
        Path of the file below the base.
    str_source : str
        File content.
    """
    path_file = path_base / str_rel
    path_file.parent.mkdir(parents=True, exist_ok=True)
    path_file.write_text(str_source, encoding="utf-8")


_STR_LEAK = "from pkg._internal.config.schemas import Doc\n"
_STR_EXPORT_DOC = '__all__ = ["Doc"]\n'
_STR_FROM_MEMBER = "from .member import Doc\n" + _STR_EXPORT_DOC


@pytest.mark.parametrize(
    ("str_init", "dict_files"),
    [
        pytest.param(
            "from pkg.member import Doc\n" + _STR_EXPORT_DOC,
            {"member.py": _STR_LEAK},
            id="absolute-sibling",
        ),
        pytest.param(
            "from .a.b import Doc\n" + _STR_EXPORT_DOC,
            {"a/__init__.py": "", "a/b.py": _STR_LEAK},
            id="dotted-relative",
        ),
        pytest.param(
            "from pkg.a.b import Doc\n" + _STR_EXPORT_DOC,
            {"a/__init__.py": "", "a/b.py": _STR_LEAK},
            id="dotted-absolute",
        ),
        pytest.param(
            _STR_FROM_MEMBER,
            {"member/__init__.py": _STR_LEAK},
            id="sibling-package",
        ),
        pytest.param(
            _STR_FROM_MEMBER,
            {"member.py": "try:\n    " + _STR_LEAK + "except ImportError:\n    Doc = None\n"},
            id="followed-file-try",
        ),
        pytest.param(
            _STR_FROM_MEMBER,
            {
                "member.py": "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    "
                + _STR_LEAK
            },
            id="followed-file-type-checking",
        ),
        pytest.param(
            _STR_FROM_MEMBER,
            {"member.py": "import sys\n\nif sys.version_info >= (3, 11):\n    " + _STR_LEAK},
            id="followed-file-version-check",
        ),
        pytest.param(
            "try:\n    " + _STR_LEAK + "except ImportError:\n    Doc = None\n" + _STR_EXPORT_DOC,
            {},
            id="init-level-try",
        ),
        pytest.param(
            "import contextlib\n\nwith contextlib.suppress(ImportError):\n    "
            + _STR_LEAK
            + _STR_EXPORT_DOC,
            {},
            id="init-level-with",
        ),
        pytest.param(
            "from . import _internal as Doc\n" + _STR_EXPORT_DOC,
            {"_internal/__init__.py": ""},
            id="bare-relative-internal-package",
        ),
        pytest.param(
            "from .member import Doc\n" + _STR_EXPORT_DOC,
            {"member.py": "from . import _internal as Doc\n", "_internal/__init__.py": ""},
            id="bare-relative-internal-package-via-sibling",
        ),
        pytest.param(
            "from pkg._internal.config.schemas import *\n" + _STR_EXPORT_DOC,
            {},
            id="star-import-from-internal",
        ),
        pytest.param(
            "from .member import *\n" + _STR_EXPORT_DOC,
            {"member.py": _STR_LEAK},
            id="star-import-through-sibling",
        ),
        pytest.param(
            "from pkg import _internal as Doc\n" + _STR_EXPORT_DOC,
            {"_internal/__init__.py": ""},
            id="absolute-internal-package",
        ),
        pytest.param(
            "from .member import Doc\n" + _STR_EXPORT_DOC,
            {"member.py": "from pkg import _internal as Doc\n", "_internal/__init__.py": ""},
            id="absolute-internal-package-via-sibling",
        ),
    ],
)
def test_internal_leak_is_traced_through_every_import_shape(
    tmp_path: Path, *, str_init: str, dict_files: dict[str, str]
) -> None:
    """Every spelling of an ``_internal`` import that reaches ``__all__`` is a finding."""
    path_init = _tree(tmp_path, str_init=str_init, dict_files=dict_files)
    assert "is defined under _internal" in _sole(_load_gate().check_package(path_init))


def test_star_import_of_a_public_module_is_not_flagged(tmp_path: Path) -> None:
    """``from .member import *`` is clean when ``member`` defines the name itself."""
    path_init = _tree(
        tmp_path,
        str_init="from .member import *\n" + _STR_EXPORT_DOC,
        dict_files={"member.py": "Doc = 1\n"},
    )
    assert _load_gate().check_package(path_init) == []


@pytest.mark.parametrize(
    "str_import",
    [
        pytest.param("from .member import Doc\n", id="relative"),
        pytest.param("from vendor import Doc\n", id="third-party"),
        pytest.param("import vendor.Doc as Doc\n", id="aliased-module"),
    ],
)
def test_star_import_is_not_a_fallback_for_an_explicitly_imported_name(
    tmp_path: Path, *, str_import: str
) -> None:
    """A name some statement binds explicitly is never attributed to a later ``_internal`` star."""
    path_init = _tree(
        tmp_path,
        str_init=str_import + "from pkg._internal.config.schemas import *\n" + _STR_EXPORT_DOC,
        dict_files={"member.py": "Doc = 1\n"},
    )
    assert _load_gate().check_package(path_init) == []


def test_star_import_shadowed_by_a_local_definition_is_not_flagged(tmp_path: Path) -> None:
    """A name the module defines itself is not the star import's name."""
    path_init = _tree(
        tmp_path,
        str_init="from .member import *\n" + _STR_EXPORT_DOC,
        dict_files={
            "member.py": "from pkg._internal.config.schemas import *\n\n\nclass Doc:\n    pass\n"
        },
    )
    assert _load_gate().check_package(path_init) == []


def test_absolute_import_cycle_terminates_without_a_finding(tmp_path: Path) -> None:
    """Two siblings importing each other through absolute paths do not loop."""
    path_init = _tree(
        tmp_path,
        str_init="from pkg.a import Doc\n" + _STR_EXPORT_DOC,
        dict_files={"a.py": "from pkg.b import Doc\n", "b.py": "from pkg.a import Doc\n"},
    )
    assert _load_gate().check_package(path_init) == []


def test_absolute_import_of_another_top_package_is_not_followed(tmp_path: Path) -> None:
    """``from other.member import Doc`` never resolves into this package's tree."""
    path_init = _tree(
        tmp_path,
        str_init="from other.member import Doc\n" + _STR_EXPORT_DOC,
        dict_files={"member.py": _STR_LEAK},
    )
    assert _load_gate().check_package(path_init) == []


def test_followed_file_with_a_syntax_error_is_reported_not_raised(tmp_path: Path) -> None:
    """A broken sibling is a finding naming that file, not a traceback."""
    path_init = _tree(tmp_path, str_init=_STR_FROM_MEMBER, dict_files={"member.py": "def (:\n"})
    assert "member.py: could not parse" in _sole(_load_gate().check_package(path_init))


_STR_STAR_INTERNAL = "from .public import *\nfrom ._internal.config import *\n"


def test_public_and_internal_star_imports_do_not_flag_the_public_names(tmp_path: Path) -> None:
    """A public star import beside an ``_internal`` one keeps its names."""
    path_init = _tree(
        tmp_path,
        str_init=_STR_STAR_INTERNAL + '__all__ = ["Pub", "Priv"]\n',
        dict_files={
            "public.py": "class Pub:\n    pass\n",
            "_internal/__init__.py": "",
            "_internal/config.py": "class Priv:\n    pass\n",
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_nested_star_import_inside_internal_is_still_charged(tmp_path: Path) -> None:
    """A name an ``_internal`` module re-exports through its own star import still leaks."""
    path_init = _tree(
        tmp_path,
        str_init=_STR_STAR_INTERNAL + '__all__ = ["Pub", "Priv"]\n',
        dict_files={
            "public.py": "class Pub:\n    pass\n",
            "_internal/__init__.py": "",
            "_internal/config.py": "from .deeper import *\n",
            "_internal/deeper.py": "class Priv:\n    pass\n",
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_unresolvable_nested_star_inside_internal_fails_closed(tmp_path: Path) -> None:
    """A nested star import nobody can read is assumed to provide the name."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": "from otherlib import *\n",
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_internal_all_limits_what_its_star_import_is_charged(tmp_path: Path) -> None:
    """A name outside the ``_internal`` module's own ``__all__`` is not its star import's."""
    path_init = _tree(
        tmp_path,
        str_init=_STR_STAR_INTERNAL + '__all__ = ["Pub"]\n',
        dict_files={
            "public.py": "class Pub:\n    pass\n",
            "_internal/__init__.py": "",
            "_internal/config.py": (
                '__all__ = ["Other"]\n\n\nclass Other:\n    pass\n\n\nclass Pub:\n    pass\n'
            ),
        },
    )
    assert _load_gate().check_package(path_init) == []


def test_name_listed_in_internal_all_is_charged_even_when_unbound_visibly(
    tmp_path: Path,
) -> None:
    """A name in the ``_internal`` module's ``__all__`` is its star import's, bound or not."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": '__all__ = ["Priv"]\n',
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_internal_all_extended_after_assignment_is_not_trusted(tmp_path: Path) -> None:
    """A ``+=`` on ``__all__`` means the first assignment cannot exclude a name."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": (
                '__all__ = ["Other"]\n__all__ += ["Priv"]\n\n\nclass Other:\n    pass\n\n\n'
                "class Priv:\n    pass\n"
            ),
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_config",
    [
        "for Priv in range(1):\n    pass\n",
        "with open('x') as Priv:\n    pass\n",
        "Other, Priv = 1, 2\n",
        "(Priv := 1)\n",
        "[(Priv := x) for x in ()]\n",
        "try:\n    pass\nexcept ValueError as Priv:\n    pass\n",
        "globals()['Priv'] = 1\n",
        "locals()['Priv'] = 1\n",
        "exec('Priv = 1')\n",
        "import builtins\nsetattr(builtins, 'Priv', 1)\n",
        "match 1:\n    case Priv:\n        pass\n",
        "def f():\n    global Priv\n    Priv = 1\n",
    ],
    ids=[
        "for",
        "with",
        "unpack",
        "walrus",
        "walrus-in-comprehension",
        "except",
        "globals",
        "locals",
        "exec",
        "setattr",
        "match",
        "global",
    ],
)
def test_binding_form_without_all_is_still_charged(tmp_path: Path, *, str_config: str) -> None:
    """With no ``__all__``, any form that binds the name in an ``_internal`` target leaks it."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_tail",
    [
        '__all__ = __all__ + ["Priv"]\n',
        '__all__ = ["Other"]\n',
        '__all__.append("Priv")\n',
        '__all__.extend(["Priv"])\n',
        '__all__[:] = ["Priv"]\n',
    ],
    ids=["concat", "reassign", "append", "extend", "subscript"],
)
def test_internal_all_changed_after_assignment_is_not_trusted(
    tmp_path: Path, *, str_tail: str
) -> None:
    """Any later write to ``__all__`` means its first assignment cannot exclude a name."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": '__all__ = ["Other"]\n' + str_tail + "Priv = Other = 1\n",
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    ("str_config", "bool_charged"),
    [
        ('globals()["Priv"] = 1\n', True),
        ('def _i():\n    globals()["Priv"] = 1\n\n\n_i()\n', True),
        ('class A:\n    globals()["Priv"] = 1\n', True),
        ("(lambda: globals().update(Priv=1))()\n", True),
        ("def f(x=globals().update(Priv=1)):\n    pass\n", True),
        (
            "def d(f):\n    return f\n\n\n@d(globals().update(Priv=1))\ndef g():\n    pass\n",
            True,
        ),
        ('def _i():\n    exec("Priv = 1", globals())\n\n\n_i()\n', True),
        ('__all__ = ["Other"]\ndef _i():\n    globals()["__all__"].append("Priv")\n', True),
        ("import sys\nsetattr(sys.modules[__name__], 'Priv', 1)\n", True),
        ("def f():\n    setattr(sys.modules[__name__], 'Priv', 1)\n", True),
        ("(lambda self: setattr(self, 'Priv', 1))(sys.modules[__name__])\n", True),
        ("def f(cls=sys.modules[__name__]):\n    setattr(cls, 'Priv', 1)\nf()\n", True),
        ("eval('globals().update(Priv=1)')\n", True),
        ("import builtins\nbuiltins.exec('Priv = 1')\n", True),
        ("import sys\nsys.modules[__name__].Priv = 1\n", True),
        ("import os\nif os.environ.get('X'):\n    globals()['Priv'] = 1\n", True),
        ('class A:\n    def __init__(self):\n        setattr(self, "Priv", 1)\n', False),
        ("class A:\n    def d(self):\n        return self.modules\n", False),
        ("class A:\n    def d(self):\n        return self.vars\n", False),
        ("import sys as cls\ncls.modules[__name__].Priv = 1\n", True),
        ("import sys\nself = sys\nself.modules[__name__].Priv = 1\n", True),
        (
            "import sys\nclass A:\n    def d(self):\n        self = sys\n        self.modules\n",
            True,
        ),
        ("try:\n    __all__ = ['Other']\nexcept ImportError:\n    pass\n", True),
        ("if True:\n    __all__ = ['Other']\n", True),
        ("class A:\n    def d(self):\n        return vars(self)\n", False),
        ("class A:\n    async def d(self):\n        setattr(self, 'Priv', 1)\n", False),
        ("def f():\n    (Priv := 1)\n    return lambda: (Priv := 2)\n", False),
    ],
    ids=[
        "module",
        "def-called",
        "class-body",
        "lambda",
        "default-arg",
        "decorator",
        "exec-in-def",
        "all-append-in-def",
        "setattr-sys-modules",
        "setattr-sys-modules-in-def",
        "lambda-self",
        "def-cls-default",
        "eval",
        "builtins-attr",
        "sys-modules-store",
        "dynamic-in-if",
        "setattr-self",
        "self-modules-attr",
        "self-vars-attr",
        "module-alias-cls",
        "module-alias-self",
        "rebound-self",
        "all-store-in-try",
        "all-store-in-if",
        "vars-self",
        "async-setattr-self",
        "walrus-in-body",
    ],
)
def test_dynamic_write_anywhere_is_charged_except_on_self(
    tmp_path: Path, *, str_config: str, bool_charged: bool
) -> None:
    """Any dynamic write is assumed to provide the name; ``self``/``cls`` writes are exempt."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert bool(_load_gate().check_package(path_init)) is bool_charged


def test_opaque_all_provides_a_name_that_is_not_visibly_bound(tmp_path: Path) -> None:
    """An ``__all__`` the gate cannot read provides every name, bound or not."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": '__all__ = ["Priv"] + []\n',
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_internal_all_built_from_a_non_literal_is_not_trusted(tmp_path: Path) -> None:
    """``__all__ = [*other]`` hides names from the literal reader, so it excludes nothing."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": '__all__ = [*["Priv"]]\nPriv = 1\n',
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_missing_internal_star_target_is_still_charged(tmp_path: Path) -> None:
    """A star import from an ``_internal`` file that does not exist is attributed to it."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.missing import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": ""},
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_broken_internal_star_target_is_a_finding_not_a_traceback(tmp_path: Path) -> None:
    """A syntax error in the ``_internal`` star target is reported by file name."""
    path_init = _tree(
        tmp_path,
        str_init=_STR_STAR_INTERNAL + _STR_EXPORT_DOC,
        dict_files={
            "public.py": "Doc = 1\n",
            "_internal/__init__.py": "",
            "_internal/config.py": "def (:\n",
        },
    )
    assert "config.py: could not parse" in _sole(_load_gate().check_package(path_init))


def test_third_party_internal_package_is_not_charged(tmp_path: Path) -> None:
    """``from otherlib import _internal`` is not this package's ``_internal``."""
    path_init = _tree(
        tmp_path,
        str_init="from otherlib import _internal as Doc\n" + _STR_EXPORT_DOC,
        dict_files={},
    )
    assert _load_gate().check_package(path_init) == []


def test_relative_internal_package_in_a_namespace_directory_is_charged(tmp_path: Path) -> None:
    """A relative import is first-party even when its directory has no ``__init__.py``."""
    path_init = _tree(
        tmp_path,
        str_init="from .sub import _internal as Doc\n" + _STR_EXPORT_DOC,
        dict_files={"sub/_internal/__init__.py": ""},
    )
    assert "'Doc'" in _sole(_load_gate().check_package(path_init))


def test_relative_internal_package_keeps_its_leading_dot(tmp_path: Path) -> None:
    """The finding names ``.sub._internal``, the path as written."""
    path_init = _tree(
        tmp_path,
        str_init="from .sub import _internal as Doc\n" + _STR_EXPORT_DOC,
        dict_files={"sub/__init__.py": "", "sub/_internal/__init__.py": ""},
    )
    assert "(.sub._internal)" in _sole(_load_gate().check_package(path_init))


_STR_SELF_MODULE = "import pkg._internal.config as me\n"


@pytest.mark.parametrize(
    "str_config",
    [
        "from builtins import exec as run\nrun('Priv = 1')\n",
        "from builtins import globals as gl\ngl()['Priv'] = 1\n",
        "from sys import _getframe as g\ng(0).f_globals['Priv'] = 1\n",
        "from inspect import currentframe as c\nc().f_globals['Priv'] = 1\n",
        "def _f():\n    pass\n_f.__globals__['Priv'] = 1\n",
        "import inspect\ninspect.stack()[0].frame.f_locals['Priv'] = 1\n",
        "from sys import modules as m\nm[__name__].Priv = 1\n",
        _STR_SELF_MODULE
        + "class A:\n    def f(self):\n        self = me\n        setattr(self, 'Priv', 1)\n"
        + "A().f()\n",
        _STR_SELF_MODULE
        + "class A:\n    def f(self):\n        def inner(self):\n"
        + "            setattr(self, 'Priv', 1)\n        inner(me)\nA().f()\n",
        _STR_SELF_MODULE
        + "class A:\n    @staticmethod\n    def f(cls):\n        setattr(cls, 'Priv', 1)\n"
        + "A.f(me)\n",
        _STR_SELF_MODULE
        + "class A:\n    def f(self):\n        import pkg._internal.config as self\n"
        + "        setattr(self, 'Priv', 1)\nA().f()\n",
        _STR_SELF_MODULE
        + "class A:\n    def f(self):\n        match me:\n            case self:\n"
        + "                setattr(self, 'Priv', 1)\nA().f()\n",
        _STR_SELF_MODULE
        + "class A:\n    def f(self):\n        try:\n            pass\n"
        + "        except Exception as self:\n            pass\n        setattr(self, 'Priv', 1)\n"
        + "A().f()\n",
        _STR_SELF_MODULE
        + "class A:\n    def __new__(cls):\n        setattr(cls, 'Priv', 1)\nA.__new__(me)\n",
        "def f(x=(Priv := 1)):\n    pass\n",
        "def f(*, x=(Priv := 1)):\n    pass\n",
        "g = lambda x=(Priv := 1): x\n",
        "class B(metaclass=(Priv := type)):\n    pass\n",
        "async def f(x=(Priv := 1)):\n    pass\n",
        _STR_SELF_MODULE
        + "class A:\n    @builtins.staticmethod\n    def f(cls):\n"
        + "        setattr(cls, 'Priv', 1)\nA.f(me)\n",
        "def d(v):\n    return lambda f: f\n\n\n@d(Priv := 1)\ndef g():\n    pass\n",
        "class B((Priv := 1).__class__):\n    pass\n",
        "from mypkg import modules\nmodules.foo\n",
        "import pkg._internal.config as me\nclass A:\n    @(lambda fn: fn(me))\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "import pkg._internal.config as me\nclass M:\n    pass\nme.__class__ = M\n",
        "import pkg._internal.config as me\nclass M:\n    pass\nself = me\nself.__class__ = M\n",
        "import pkg._internal.config as me\nclass A:\n    def f(self):\n        self = me\n"
        + "        self.__class__ = A\n",
        "import pkg._internal.config as me\nclass A:\n    def f(self):\n        def g():\n"
        + "            global self\n"
        + "        setattr(self, 'Priv', 1)\nself = me\nA().f()\n",
        "import pkg._internal.config as me\nclass A:\n    def f(self):\n        def g():\n"
        + "            nonlocal self\n"
        + "        setattr(self, 'Priv', 1)\n",
        "import pkg._internal.config as me\nclass A:\n    def f(self):\n        def g():\n"
        + "            nonlocal self\n            self = me\n        g()\n"
        + "        setattr(self, 'Priv', 1)\nA().f()\n",
        "from ._compat import vars\nclass A:\n    def f(self):\n        vars(self)['Priv'] = 1\n",
        "def setattr(o, n, v):\n    pass\nclass A:\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self, vars=lambda _: 1):\n        vars(self)\n",
        "class A:\n    def f(self):\n        def setattr(*a):\n            pass\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    @evil.classmethod\n    def f(cls):\n        setattr(cls, 'Priv', 1)\n",
        "class A:\n    def f(self):\n        for self in ():\n            pass\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self):\n        with open('x') as self:\n            pass\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self):\n        del self\n" + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self):\n        (self := 1)\n" + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self, v):\n"
        + "        match v:\n            case {**self}:\n                pass\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self, v):\n"
        + "        match v:\n            case [*self]:\n                pass\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    @evil.setter\n    def f(self, v):\n        setattr(self, 'Priv', v)\n",
        "class A:\n    def f(self, w):\n        (lambda setattr: setattr(self, 'Priv', 1))(w)\n",
        "__all__ = ['Other']\ndel __all__\nPriv = 1\n",
        "import pkg._internal.config as me\nclass A:\n    def f(self=me):\n"
        + "        setattr(self, 'Priv', 1)\nA.f()\n",
        "def _install():\n    global vars\n    from ._compat import vars\n"
        + "class A:\n    def f(self):\n        vars(self)['Priv'] = 1\n",
        "def _install():\n    global setattr\nclass A:\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "def outer():\n    def setattr(*a):\n        pass\n    class A:\n"
        + "        def f(self):\n            setattr(self, 'Priv', 1)\n",
        "from ._compat import *\nclass A:\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class Outer:\n    def m(self):\n        from ._compat import setattr\n"
        + "        class Inner:\n            def f(self):\n"
        + "                setattr(self, 'Priv', 1)\n",
    ],
    ids=[
        "alias-exec",
        "alias-globals",
        "alias-getframe",
        "alias-currentframe",
        "function-globals",
        "frame-locals",
        "alias-sys-modules",
        "self-reassigned",
        "nested-def-self",
        "staticmethod-cls",
        "import-as-self",
        "match-capture-self",
        "except-as-self",
        "implicit-staticmethod-new",
        "walrus-default",
        "walrus-kwonly-default",
        "walrus-lambda-default",
        "walrus-class-keyword",
        "walrus-async-default",
        "staticmethod-attribute",
        "walrus-decorator",
        "walrus-class-base",
        "writer-name-used-from-first-party-module",
        "decorator-invokes-method",
        "module-class-swap",
        "class-swap-through-rebound-module-self",
        "class-swap-through-rebound-method-self",
        "global-self-in-nested-def",
        "nonlocal-self-in-nested-def",
        "nonlocal-self-rebound-and-called",
        "module-import-shadows-vars",
        "module-def-shadows-setattr",
        "param-shadows-vars",
        "nested-def-shadows-setattr",
        "attribute-decorator-unknown-receiver",
        "for-self",
        "with-as-self",
        "del-self",
        "walrus-self",
        "match-mapping-rest-self",
        "match-star-self",
        "accessor-on-foreign-receiver",
        "nested-lambda-parameter-shadows-setattr",
        "del-all",
        "self-has-default",
        "global-vars-in-function",
        "global-setattr-in-function",
        "enclosing-function-binds-setattr",
        "star-import-may-shadow-setattr",
        "enclosing-method-binds-setattr",
    ],
)
def test_dynamic_binding_shape_beyond_the_plain_forms_is_charged(
    tmp_path: Path, *, str_config: str
) -> None:
    """An aliased writer, a rebound ``self``, an outside walrus or ``del __all__`` is charged.

    Some ids pin a deliberate over-charge rather than a leak: ``global``/``nonlocal`` in a nested
    def that never rebinds, and ``del``/``except ... as``/walrus on ``self``. Narrowing
    ``_rebinds`` past them is a decision, so it has to turn these red first.
    """
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_config",
    [
        "class A:\n    def f(self):\n        self.x = 1\n        setattr(self, 'Priv', 1)\n",
        "class A:\n    @classmethod\n    def f(cls):\n        setattr(cls, 'Priv', 1)\n",
        "from builtins import print as p\np('Priv')\n",
        "from mypkg import modules\n",
        "class A:\n    def f(self, ks):\n        list(map(lambda k: setattr(self, k, 1), ks))\n",
        "class A:\n    def f(self):\n        def helper():\n            setattr(self, 'Priv', 1)\n"
        + "        helper()\n",
        "from .sys import modules\n",
        "class A:\n    def f(self):\n        def g(x=setattr(self, 'Priv', 1)):\n"
        + "            pass\n",
        "class A:\n    def f(self):\n        @setattr(self, 'Priv', 1)\n        def g():\n"
        + "            pass\n",
        "class A:\n    def f(self, /):\n        setattr(self, 'Priv', 1)\n",
        "class A:\n    @property\n    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "import abc\nclass A:\n    @abc.abstractmethod\n"
        + "    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "class A:\n    @f.setter\n    def f(self, v):\n        setattr(self, 'Priv', v)\n",
        "class A:\n    @f.getter\n    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "class A:\n    @f.deleter\n    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "class A:\n    def vars(self):\n        setattr(self, 'Priv', 1)\n",
        "class A:\n    def f(self):\n        self.__class__ = A\n",
        "import typing\nclass A:\n    @typing.final\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "from typing import overload\nclass A:\n    @overload\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "import builtins\nclass A:\n    @builtins.classmethod\n"
        + "    def f(cls):\n        setattr(cls, 'Priv', 1)\n",
        "from typing import override\nclass A:\n    @override\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "import typing_extensions\nclass A:\n    @typing_extensions.override\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "import functools\nclass A:\n    @functools.cached_property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "from functools import cached_property\nfrom typing import final, override\nclass A:\n"
        + "    @cached_property\n    def f(self):\n        setattr(self, 'Priv', 1)\n"
        + "    @final\n    @override\n    def g(self):\n        setattr(self, 'Priv', 1)\n",
        "import abc\ndef g(abc):\n    return abc\nclass A:\n    @abc.abstractmethod\n"
        + "    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "class B:\n    def final(self):\n        return 1\nclass A:\n    @property\n"
        + "    def f(self):\n        setattr(self, 'Priv', 1)\n",
    ],
    ids=[
        "attribute-store-on-self",
        "classmethod-cls",
        "unrelated-builtins-alias",
        "writer-name-imported-only-from-first-party-module",
        "lambda-closure-over-self",
        "def-closure-over-self",
        "writer-name-from-relative-sys-module",
        "own-self-in-nested-default",
        "own-self-in-nested-decorator",
        "positional-only-self",
        "property-decorator",
        "abstractmethod-decorator",
        "setter-decorator",
        "getter-decorator",
        "deleter-decorator",
        "method-named-vars",
        "class-store-on-self",
        "final-decorator",
        "overload-decorator",
        "builtins-classmethod",
        "override-decorator",
        "typing-extensions-override-decorator",
        "cached-property-decorator",
        "several-imported-safe-decorators",
        "function-parameter-named-like-a-safe-decorator",
        "method-named-like-a-safe-decorator",
    ],
)
def test_dynamic_binding_exemption_still_holds_for_the_plain_forms(
    tmp_path: Path, *, str_config: str
) -> None:
    """A method writing its own ``self``/``cls``, or a harmless builtin alias, stays clean."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert _load_gate().check_package(path_init) == []


@pytest.mark.parametrize(
    "str_config",
    [
        "def property(fn):\n    return fn\n\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "import abc\nabc = object()\nclass A:\n    @abc.abstractmethod\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "classmethod = lambda fn: fn\nclass A:\n    @classmethod\n    def f(cls):\n"
        + "        setattr(cls, 'Priv', 1)\n",
        "class property:\n    pass\n\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "async def property(fn):\n    return fn\n\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "with open('x') as property:\n    pass\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "(property := print)\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "def g():\n    global classmethod\n    classmethod = print\nclass A:\n"
        + "    @classmethod\n    def f(cls):\n        setattr(cls, 'Priv', 1)\n",
        "try:\n    pass\nexcept OSError as abc:\n    pass\nclass A:\n    @abc.abstractmethod\n"
        + "    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "for property in (print,):\n    pass\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "match 1:\n    case property:\n        pass\nclass A:\n    @property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "typing = object()\nclass A:\n    @typing.final\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "typing_extensions = object()\nclass A:\n    @typing_extensions.override\n"
        + "    def f(self):\n        setattr(self, 'Priv', 1)\n",
        "functools = object()\nclass A:\n    @functools.cached_property\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "builtins = object()\nclass A:\n    @builtins.classmethod\n    def f(cls):\n"
        + "        setattr(cls, 'Priv', 1)\n",
    ],
    ids=[
        "local-property-def",
        "rebound-abc-module",
        "local-classmethod-assign",
        "local-property-class",
        "local-property-async-def",
        "with-target-property",
        "walrus-property",
        "global-classmethod",
        "except-target-abc",
        "for-target-property",
        "match-capture-property",
        "rebound-typing-module",
        "rebound-typing-extensions-module",
        "rebound-functools-module",
        "rebound-builtins-module",
    ],
)
def test_decorator_rebound_in_the_module_is_not_the_builtin(
    tmp_path: Path, *, str_config: str
) -> None:
    """A safe decorator name the module defines itself no longer earns the exemption."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_config",
    [
        "from ._compat import classmethod\nclass A:\n    @classmethod\n    def f(cls):\n"
        + "        setattr(cls, 'Priv', 1)\n",
        "import mylib as abc\nclass A:\n    @abc.abstractmethod\n    def f(self):\n"
        + "        setattr(self, 'Priv', 1)\n",
        "class A:\n    def property(fn):\n        return fn\n\n    @property\n"
        + "    def f(self):\n        setattr(self, 'Priv', 1)\n",
    ],
    ids=["import-alias-classmethod", "import-alias-abc-module", "class-body-property"],
)
def test_documented_rebinding_limits_keep_the_exemption(
    tmp_path: Path, *, str_config: str
) -> None:
    """The import-alias and class-body forms are documented limits; this pins them."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert _load_gate().check_package(path_init) == []


@pytest.mark.skipif(sys.version_info < (3, 12), reason="type statement needs 3.12")
def test_type_alias_rebinding_self_is_charged(tmp_path: Path) -> None:
    """``type self = int`` rebinds the name, so the method gets no exemption."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": _STR_SELF_MODULE
            + "class A:\n    def f(self):\n        type self = int\n"
            + "        setattr(self, 'Priv', 1)\nA().f()\n",
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_config",
    ["def f(x: (Priv := 1)):\n    pass\n", "def f() -> (Priv := 1):\n    pass\n"],
    ids=["walrus-param-annotation", "walrus-return-annotation"],
)
def test_walrus_in_an_annotation_is_charged_where_it_is_legal(
    tmp_path: Path, *, str_config: str
) -> None:
    """The name is charged on every version, including 3.14 where only ``compile`` refuses it."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": str_config},
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_comprehension_target_in_the_package_does_not_provide_the_name(tmp_path: Path) -> None:
    """A comprehension variable is local to it, so it must not hide an ``_internal`` leak."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n[Priv for Priv in ()]\n__all__ = ["Priv"]\n',
        dict_files={"_internal/__init__.py": "", "_internal/config.py": "Priv = 1\n"},
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_annotated_all_is_read_not_opted_out(tmp_path: Path) -> None:
    """Item 2 of #1258: ``__all__: list[str] = [...]`` is a declaration."""
    path_init = _package(tmp_path, str_init="__all__: list[str] = []\n", str_member="")
    assert _load_gate().declared_all(path_init) == []


def test_annotated_all_still_enforces_completeness(tmp_path: Path) -> None:
    """Item 2 of #1258: an annotated ``__all__`` must not silently opt the package out."""
    path_init = _package(tmp_path, str_init="__all__: list[str] = []\n", str_member="THING = 1\n")
    assert "'THING'" in _sole(_load_gate().check_package(path_init))


def test_last_plain_assignment_of_all_wins(tmp_path: Path) -> None:
    """Python keeps the final ``__all__ = [...]``, so the gate must too."""
    path_init = _package(tmp_path, str_init="__all__ = ['a']\n__all__ = ['b']\n", str_member="")
    assert _load_gate().declared_all(path_init) == ["b"]


def test_bare_annotation_does_not_declare_all(tmp_path: Path) -> None:
    """``__all__: list[str]`` binds nothing at runtime, so the package stays out of scope."""
    path_init = _package(tmp_path, str_init="__all__: list[str]\n", str_member="THING = 1\n")
    assert _load_gate().declared_all(path_init) is None


def test_guarded_import_fallback_is_not_a_public_definition(tmp_path: Path) -> None:
    """``try: import x`` / ``except ImportError: x = None`` binds a dependency, not API."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="try:\n    import pyodbc\nexcept ImportError:\n    pyodbc = None\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_syntax_error_in_init_is_a_finding_not_a_traceback(tmp_path: Path) -> None:
    """Item 2 of #1258: an unparseable ``__init__.py`` is reported."""
    path_init = _package(tmp_path, str_init="__all__ = [\n", str_member="")
    assert "could not parse" in _sole(_load_gate().check_package(path_init))


def test_main_survives_a_syntax_error_in_init(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 2 of #1258: ``main`` exits 1 on an unparseable ``__init__.py`` instead of raising."""
    gate = _load_gate()
    path_init = tmp_path / "src" / "pkg" / "__init__.py"
    path_init.parent.mkdir(parents=True)
    path_init.write_text("__all__ = [\n", encoding="utf-8")
    monkeypatch.setattr(gate, "_SRC", tmp_path / "src")
    assert gate.main() == 1


@pytest.mark.parametrize(
    "str_extension",
    ["__all__ += ['b']\n", "__all__.extend(['b'])\n", "__all__.append('b')\n"],
)
def test_extended_all_names_are_read(tmp_path: Path, *, str_extension: str) -> None:
    """Item 3 of #1258: names added by ``+=``/``.extend``/``.append`` count as exported."""
    path_init = _package(tmp_path, str_init=f"__all__ = ['a']\n{str_extension}", str_member="")
    assert _load_gate().declared_all(path_init) == ["a", "b"]


def test_extended_name_is_not_reported_missing(tmp_path: Path) -> None:
    """Item 3 of #1258: the false positive itself."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ += ['b']\n",
        str_member="a = 1\nb = 2\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_public_def_under_a_module_level_if_is_required(tmp_path: Path) -> None:
    """Item 4 of #1258: a guarded public definition is still module-level API."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="if True:\n    def helper():\n        pass\n",
    )
    assert "'helper'" in _sole(_load_gate().check_package(path_init))


def test_public_class_under_a_module_level_try_is_required(tmp_path: Path) -> None:
    """Item 4 of #1258: same for ``try``."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="try:\n    class Thing:\n        pass\nexcept ImportError:\n    pass\n",
    )
    assert "'Thing'" in _sole(_load_gate().check_package(path_init))


def test_type_checking_stub_is_not_a_public_definition(tmp_path: Path) -> None:
    """Item 4 of #1258: a type-only stub under ``if TYPE_CHECKING:`` is not runtime API."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    def helper():\n        pass\n"
            "else:\n    from other import helper\n"
        ),
    )
    assert _load_gate().check_package(path_init) == []


def test_type_checking_stub_alone_is_not_a_public_definition(tmp_path: Path) -> None:
    """Non-vacuous variant: no runtime import rescues the stub, only the guard skip does."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    def helper():\n        pass\n"
        ),
    )
    assert _load_gate().check_package(path_init) == []


def test_computed_reassignment_keeps_the_declared_names(tmp_path: Path) -> None:
    """A later non-literal ``__all__ = __all__ + [...]`` must not reset the list to empty."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ = __all__ + ['b']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a", "b"]


def test_starred_foreign_list_keeps_the_declared_names(tmp_path: Path) -> None:
    """``[*_a.__all__, 'x']`` is as unreadable as ``_a.__all__ + ['x']``; both keep and add."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ = [*_a.__all__, 'x']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a", "x"]


def test_starred_reassignment_keeps_the_declared_names(tmp_path: Path) -> None:
    """``__all__ = [*__all__, 'b']`` extends the list; it must not drop ``'a'``."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ = [*__all__, 'b']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a", "b"]


def test_an_empty_literal_sum_replaces_the_declared_names(tmp_path: Path) -> None:
    """``__all__ = [] + []`` is a known empty value, so it must not keep the earlier ``'a'``."""
    path_init = _package(
        tmp_path, str_init="__all__ = ['a']\n__all__ = [] + []\n", str_member="a = 1\n"
    )
    assert _load_gate().declared_all(path_init) == []


def test_a_starred_plain_name_extends_like_a_plain_name_sum(tmp_path: Path) -> None:
    """``[*_names, 'x']`` is unreadable, so it keeps ``'a'`` as ``_names + ['x']`` does."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n_names = ['a']\n__all__ = [*_names, 'x']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a", "x"]


def test_an_annotated_computed_all_in_a_private_module_may_provide_any_name(
    tmp_path: Path,
) -> None:
    """``__all__: list[str] = EXPORTS`` is opaque, so a star import from it may provide ``Doc``."""
    path_pkg = tmp_path / "pkg"
    (path_pkg / "_internal").mkdir(parents=True)
    (path_pkg / "_internal" / "__init__.py").write_text("", encoding="utf-8")
    str_impl = "EXPORTS = ['Doc']\n__all__: list[str] = EXPORTS\nclass Doc: ...\n"
    (path_pkg / "_internal" / "impl.py").write_text(str_impl, encoding="utf-8")
    path_init = path_pkg / "__init__.py"
    str_init = "from ._internal.impl import *\n__all__ = ['Doc']\n"
    path_init.write_text(str_init, encoding="utf-8")
    assert "'Doc' in __all__" in _sole(_load_gate().check_package(path_init))


def test_a_not_main_guard_body_is_still_importable_api(tmp_path: Path) -> None:
    """``if __name__ != "__main__":`` runs on import, so its definitions are public."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="if __name__ != '__main__':\n    def helper(): ...\n",
    )
    assert "'helper'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_member",
    [
        "if __name__ == '__main__':\n    app = make()\n",
        "for str_key in range(3):\n    pass\n",
        "with open('f') as fh:\n    pass\n",
    ],
)
def test_script_guard_and_loop_or_with_targets_are_not_public_definitions(
    tmp_path: Path, *, str_member: str
) -> None:
    """A ``__main__`` body binds names only as a script; loop and ``with`` targets are no API."""
    path_init = _package(tmp_path, str_init="__all__ = []\n", str_member=str_member)
    assert _load_gate().check_package(path_init) == []


@pytest.mark.parametrize(
    ("str_member", "str_name"),
    [
        ("try:\n    from x import f\nexcept ImportError:\n    def f():\n        pass\n", "'f'"),
        ("from base import Thing\nclass Thing(Thing):\n    pass\n", "'Thing'"),
    ],
)
def test_a_def_or_class_over_an_import_is_still_a_definition(
    tmp_path: Path, *, str_member: str, str_name: str
) -> None:
    """Only an ``= None`` style fallback is the dependency's; a def or class is real API."""
    path_init = _package(tmp_path, str_init="__all__ = []\n", str_member=str_member)
    assert str_name in _sole(_load_gate().check_package(path_init))


def test_a_later_literal_sum_replaces_the_declared_names(tmp_path: Path) -> None:
    """``__all__ = ['b'] + ['c']`` after ``['a']`` is the last assignment and wins."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ = ['b'] + ['c']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["b", "c"]


@pytest.mark.parametrize(
    "str_member",
    [
        "from .defaults import TIMEOUT\nTIMEOUT = 30\n",
        "from ._impl import helper\nhelper = wrap(helper)\n",
        "from .defaults import TIMEOUT\nTIMEOUT = DEFAULT_TIMEOUT\n",
        "from .x import settings\nsettings = None\n",
    ],
)
def test_a_real_override_of_an_imported_name_is_still_public(
    tmp_path: Path, *, str_member: str
) -> None:
    """Only a fallback inside ``except``/``TYPE_CHECKING`` else is the dependency's name."""
    path_init = _package(tmp_path, str_init="__all__ = []\n", str_member=str_member)
    str_name = str_member.splitlines()[1].split()[0]
    assert f"'{str_name}'" in _sole(_load_gate().check_package(path_init))


def test_a_type_checking_import_with_an_else_fallback_is_not_public(tmp_path: Path) -> None:
    """``if TYPE_CHECKING: from x import N`` / ``else: N = Any`` is the dependency's name."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "from typing import TYPE_CHECKING, Any\n"
            "if TYPE_CHECKING:\n    from numpy.typing import NDArray\n"
            "else:\n    NDArray = Any\n"
        ),
    )
    assert _load_gate().check_package(path_init) == []


def test_a_non_literal_sum_after_a_literal_keeps_the_declared_names(tmp_path: Path) -> None:
    """``__all__ = _a.__all__ + _b.__all__`` is unreadable; it must not empty the list."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ = _a.__all__ + _b.__all__\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a"]


def test_a_partly_literal_sum_keeps_the_known_names(tmp_path: Path) -> None:
    """``__all__ = _a.__all__ + ['x']`` adds ``'x'`` and keeps what was declared."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ = _a.__all__ + ['x']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a", "x"]


def test_an_unrelated_handler_does_not_exempt_an_import(tmp_path: Path) -> None:
    """The fallback must sit in the handler of the ``try`` that imported the name."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "from .defaults import TIMEOUT\n"
            "try:\n    load()\nexcept KeyError:\n    TIMEOUT = None\n"
        ),
    )
    assert "'TIMEOUT'" in _sole(_load_gate().check_package(path_init))


def test_a_later_real_assignment_of_a_fallback_name_is_public(tmp_path: Path) -> None:
    """``except ImportError: x = None`` is the dependency's, but a later ``x = build()`` is not."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="try:\n    import x\nexcept ImportError:\n    x = None\nx = build()\n",
    )
    assert "'x'" in _sole(_load_gate().check_package(path_init))


def test_a_real_fallback_implementation_is_public(tmp_path: Path) -> None:
    """``except ImportError: parse = slow_parse`` is code the package ships, not a placeholder."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "try:\n    from fast import parse\nexcept ImportError:\n    parse = slow_parse\n"
        ),
    )
    assert "'parse'" in _sole(_load_gate().check_package(path_init))


@pytest.mark.parametrize(
    "str_fallback",
    ["x: Any = None", "x = typing.Any"],
)
def test_annotated_and_attribute_placeholders_are_the_dependencys(
    tmp_path: Path, *, str_fallback: str
) -> None:
    """``x: Any = None`` and ``x = typing.Any`` in the handler are placeholders too."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=f"try:\n    import x\nexcept ImportError:\n    {str_fallback}\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_a_subtracting_augmented_assignment_does_not_add_names(tmp_path: Path) -> None:
    """``__all__ -= ['x']`` is not an extension; it must not put ``'x'`` in the export set."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\n__all__ -= ['x']\n",
        str_member="a = 1\n",
    )
    assert _load_gate().declared_all(path_init) == ["a"]


def test_main_reports_the_parse_error_finding(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``main`` names the unparseable ``__init__.py`` on stderr."""
    gate = _load_gate()
    path_init = tmp_path / "src" / "pkg" / "__init__.py"
    path_init.parent.mkdir(parents=True)
    path_init.write_text("__all__ = [\n", encoding="utf-8")
    monkeypatch.setattr(gate, "_SRC", tmp_path / "src")
    gate.main()
    assert "could not parse" in capsys.readouterr().err


@pytest.mark.parametrize(
    "str_later",
    ["__all__ = [NAME_A, NAME_B]\n", "__all__ = ['b', NAME_B]\n", "__all__ = NAMES\n"],
)
def test_a_later_unreadable_assignment_keeps_the_declared_names(
    tmp_path: Path, *, str_later: str
) -> None:
    """A later ``__all__`` the gate cannot read must not reset the literal list to ``[]``."""
    path_init = _package(tmp_path, str_init=f"__all__ = ['a']\n{str_later}", str_member="")
    assert "a" in (_load_gate().declared_all(path_init) or [])


def test_insert_adds_the_inserted_name(tmp_path: Path) -> None:
    """``__all__.insert(0, 'b')`` exports ``'b'``."""
    path_init = _package(
        tmp_path, str_init="__all__ = ['a']\n__all__.insert(0, 'b')\n", str_member=""
    )
    assert sorted(_load_gate().declared_all(path_init) or []) == ["a", "b"]


@pytest.mark.parametrize(
    ("str_later", "list_expected"),
    [
        ("__all__ = [*('x',), 'y']\n", ["x", "y"]),
        ("__all__ = ['y', *('x',)]\n", ["y", "x"]),
    ],
)
def test_a_later_literal_with_a_starred_literal_replaces_the_names(
    tmp_path: Path, *, str_later: str, list_expected: list[str]
) -> None:
    """``[*('x',), 'y']`` is a literal, so it replaces ``['old']`` instead of adding to it."""
    path_init = _package(tmp_path, str_init=f"__all__ = ['old']\n{str_later}", str_member="")
    assert _load_gate().declared_all(path_init) == list_expected


@pytest.mark.parametrize(
    "str_mutation",
    ["__all__.append('b')\n", "__all__.insert(0, 'b')\n", "__all__.extend(['b'])\n"],
)
def test_an_addition_without_a_declaration_keeps_no_all(
    tmp_path: Path, *, str_mutation: str
) -> None:
    """An addition after an imported ``__all__`` must stay "no ``__all__``", not ``['b']``."""
    path_init = _package(
        tmp_path, str_init=f"from ._impl import __all__\n{str_mutation}", str_member=""
    )
    assert _load_gate().declared_all(path_init) is None


def test_main_fails_on_an_unparseable_init(
    tmp_path: Path, *, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A package whose ``__init__.py`` does not parse makes ``main`` return ``1``."""
    gate = _load_gate()
    path_init = tmp_path / "src" / "pkg" / "__init__.py"
    path_init.parent.mkdir(parents=True)
    path_init.write_text("__all__ = [\n", encoding="utf-8")
    monkeypatch.setattr(gate, "_SRC", tmp_path / "src")
    assert gate.main() == 1


@pytest.mark.parametrize("str_removal", ["__all__.remove('x')\n", "__all__ -= ['x']\n"])
def test_a_removal_without_a_declaration_keeps_no_all(tmp_path: Path, *, str_removal: str) -> None:
    """``from ._impl import __all__`` then a removal must stay "no ``__all__``", not ``[]``."""
    path_init = _package(
        tmp_path, str_init=f"from ._impl import __all__\n{str_removal}", str_member=""
    )
    assert _load_gate().declared_all(path_init) is None


@pytest.mark.parametrize(
    "str_removal",
    ["__all__.remove('b')\n", "__all__ -= ['b']\n"],
)
def test_removal_drops_the_removed_name(tmp_path: Path, *, str_removal: str) -> None:
    """``.remove('b')`` and ``-= ['b']`` take ``'b'`` out of the export set."""
    path_init = _package(tmp_path, str_init=f"__all__ = ['a', 'b']\n{str_removal}", str_member="")
    assert _load_gate().declared_all(path_init) == ["a"]


def test_remove_takes_out_only_the_first_occurrence(tmp_path: Path) -> None:
    """``__all__.remove('a')`` on a list holding ``'a'`` twice leaves one."""
    path_init = _package(
        tmp_path, str_init="__all__ = ['a', 'a']\n__all__.remove('a')\n", str_member=""
    )
    assert _load_gate().declared_all(path_init) == ["a"]


def test_a_conditional_removal_keeps_the_name_exported(tmp_path: Path) -> None:
    """``if enabled: __all__.remove('a')`` may not run, so ``'a'`` stays exported."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = ['a']\nif ENABLED:\n    __all__.remove('a')\n",
        str_member="",
    )
    assert _load_gate().declared_all(path_init) == ["a"]


@pytest.mark.parametrize(
    "str_guard",
    [
        "if TYPE_CHECKING:\n    __all__ = ['real']\n",
        "if __name__ == '__main__':\n    __all__ = ['real']\n",
    ],
)
def test_an_all_declared_in_a_non_runtime_block_is_ignored(
    tmp_path: Path, *, str_guard: str
) -> None:
    """A type-only or script-only ``__all__`` assignment does not change the runtime list."""
    path_init = _package(tmp_path, str_init=f"__all__ = []\n{str_guard}", str_member="")
    assert _load_gate().declared_all(path_init) == []


def test_a_valueless_annotation_does_not_cancel_a_placeholder(tmp_path: Path) -> None:
    """``parse: object`` binds nothing, so the import's ``None`` fallback stays exempt."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "try:\n    from fast import parse\nexcept ImportError:\n    parse = None\n"
            "if COND:\n    parse: object\n"
        ),
    )
    assert _load_gate().check_package(path_init) == []


def test_a_starred_literal_on_the_first_declaration_is_expanded(tmp_path: Path) -> None:
    """``[*('a', 'b'), 'c']`` exports all three names, not only ``'c'``."""
    path_init = _package(tmp_path, str_init="__all__ = [*('a', 'b'), 'c']\n", str_member="")
    assert _load_gate().declared_all(path_init) == ["a", "b", "c"]


def test_all_declared_inside_try_is_read(tmp_path: Path) -> None:
    """A package whose ``__all__`` sits under ``try:`` is in scope."""
    path_init = _package(
        tmp_path,
        str_init="try:\n    __all__ = ['a']\nexcept ImportError:\n    pass\n",
        str_member="",
    )
    assert _load_gate().declared_all(path_init) == ["a"]


def test_a_reversed_main_guard_is_script_only(tmp_path: Path) -> None:
    """``if '__main__' == __name__:`` hides its body like the usual spelling does."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="if '__main__' == __name__:\n    def tool():\n        pass\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_the_else_of_a_negated_type_checking_block_is_stubs(tmp_path: Path) -> None:
    """The ``else`` of ``if not TYPE_CHECKING:`` is type-only, so its stubs are not API."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="if not TYPE_CHECKING:\n    pass\nelse:\n    def stub():\n        pass\n",
    )
    assert _load_gate().check_package(path_init) == []


def test_the_body_of_a_negated_type_checking_block_is_runtime(tmp_path: Path) -> None:
    """The body of ``if not TYPE_CHECKING:`` runs at import, so what it defines is API."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member="if not TYPE_CHECKING:\n    def real():\n        pass\n",
    )
    assert "'real'" in _sole(_load_gate().check_package(path_init))


def test_a_placeholder_rebound_inside_a_later_block_is_a_definition(tmp_path: Path) -> None:
    """``if cond: x = build()`` after the guarded import makes ``x`` the module's own name."""
    path_init = _package(
        tmp_path,
        str_init="__all__ = []\n",
        str_member=(
            "try:\n    from fast import parse\nexcept ImportError:\n    parse = None\n"
            "if COND:\n    parse = build()\n"
        ),
    )
    assert "'parse'" in _sole(_load_gate().check_package(path_init))


def test_internal_all_inside_a_block_is_not_trusted(tmp_path: Path) -> None:
    """An ``__all__`` under an ``if`` may not exist, and the star import then brings all."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": "Priv = 1\nif False:\n    __all__ = []\n",
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_a_write_through_the_globals_of_self_is_dynamic(tmp_path: Path) -> None:
    """``self.__globals__`` reaches the module namespace when the method is called unbound."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": (
                "class W:\n    def write(self):\n        self.__globals__['Priv'] = 1\n\n\n"
                "W.write(lambda: None)\n"
            ),
        },
    )
    assert "'Priv'" in _sole(_load_gate().check_package(path_init))


def test_a_local_all_inside_a_block_is_not_the_module_one(tmp_path: Path) -> None:
    """A helper under ``if`` that names a local ``__all__`` leaves the star import alone."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\nfrom .member import *\n__all__ = ["Doc"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": "if True:\n    def _helper():\n        __all__ = []\n",
            "member.py": "class Doc:\n    pass\n",
        },
    )
    assert _load_gate().check_package(path_init) == []


@pytest.mark.parametrize(
    ("str_tail", "bool_charged"),
    [
        ('if FLAG:\n    __all__ = ["Other", "More"]\n', False),
        ('try:\n    __all__ = ["More"]\nexcept ImportError:\n    pass\n', False),
        ('if FLAG:\n    __all__ = ["Priv"]\n', True),
        ("if FLAG:\n    __all__ = names()\n", True),
        ('if FLAG:\n    __all__ += ["More"]\n', True),
        ('__all__ = ["More"]\n', True),
        ('def f():\n    global __all__\n    __all__ = ["Priv"]\n', True),
    ],
    ids=["if", "try", "lists-the-name", "computed", "augmented", "top-level-twice", "in-a-def"],
)
def test_a_conditional_all_after_a_literal_one_provides_only_what_it_lists(
    tmp_path: Path, *, str_tail: str, bool_charged: bool
) -> None:
    """``__all__`` always exists then, so a block can only swap one readable list for another."""
    path_init = _tree(
        tmp_path,
        str_init='from ._internal.config import *\n__all__ = ["Priv"]\n',
        dict_files={
            "_internal/__init__.py": "",
            "_internal/config.py": '__all__ = ["Other"]\n' + str_tail,
        },
    )
    assert bool(_load_gate().check_package(path_init)) is bool_charged
