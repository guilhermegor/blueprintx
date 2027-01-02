"""Unit tests for the docstring-sections gate (offline; runs the script as a subprocess).

Each rule has one should-fail case: a missing ``Parameters``, ``Returns`` or ``Yields``
section, or a missing docstring, in ``src/`` or ``bin/`` is a hard error (exit 1). ``tests/``
stays soft. The edge-case tests pin the measured decisions: ``-> None``, a missing return
annotation, ``@overload``, ``@property``, dunders, nested functions and generators.
"""

from pathlib import Path
import subprocess
import sys

import pytest


_GATE = Path(__file__).resolve().parents[2] / "bin" / "check_docstrings.py"

_ONE_PARAM = '''"""M."""


def f(n: int) -> None:
    """Do a thing."""
'''

_RETURNS_MISSING = '''"""M."""


def f() -> int:
    """Do a thing."""
    return 1
'''

_YIELDS_MISSING = '''"""M."""
from collections.abc import Iterator


def g() -> Iterator[int]:
    """Do a thing."""
    yield 1
'''

_ASYNC_YIELDS_MISSING = '''"""M."""
from collections.abc import AsyncIterator


async def g() -> AsyncIterator[int]:
    """Do a thing."""
    yield 1
'''

_NO_DOCSTRING = '''"""M."""


def f() -> None:
    return None
'''

_PRIVATE_NO_DOCSTRING = '''"""M."""


def _f() -> None:
    return None
'''

_INIT_NO_DOCSTRING = '''"""M."""


class A:
    """A."""

    def __init__(self) -> None:
        self.n = 1
'''

_BARE_HEADING = '''"""M."""


def f() -> int:
    """Do a thing.

    Returns
    """
    return 1
'''

_EMPTY_SECTION = '''"""M."""


def f(n: int) -> None:
    """Do a thing.

    Parameters
    ----------

    Notes
    -----
    Nothing.
    """
'''

_ADJACENT_HEADING = '''"""M."""


def f(n: int) -> int:
    """Do a thing.

    Parameters
    ----------
    Returns
    -------
    int
        The number.
    """
    return n
'''

_BLANK_LINE_BEFORE_TEXT = '''"""M."""


def f() -> int:
    """Do a thing.

    Returns
    -------

    int
        The number.
    """
    return 1
'''

_SETTER = '''"""M."""


class A:
    """A."""

    @property
    def n(self) -> int:
        """The number."""
        return 1

    @n.setter
    def n(self, value: int) -> None:
        """Set the number."""
'''

_QUOTED_NONE_RETURN = '''"""M."""


def f() -> "None":
    """Do a thing."""
'''

_COMPLETE = '''"""M."""
from collections.abc import Iterator


def f(n: int) -> int:
    """Do a thing.

    Parameters
    ----------
    n : int
        A number.

    Returns
    -------
    int
        The number.
    """
    return n


def g(*, n: int) -> Iterator[int]:
    """Yield a thing.

    Parameters
    ----------
    n : int
        A number.

    Yields
    ------
    int
        The number.
    """
    yield n
'''

_NONE_RETURN = '''"""M."""


def f() -> None:
    """Do a thing."""
'''

_NO_ANNOTATION = '''"""M."""


def f():
    """Do a thing."""
    return 1
'''

_SELF_ONLY = '''"""M."""


class A:
    """A."""

    def f(self) -> None:
        """Do a thing."""

    @classmethod
    def g(cls) -> None:
        """Do a thing."""
'''

_OVERLOAD = '''"""M."""
from typing import overload


@overload
def f(n: int) -> int: ...


@overload
def f(n: str) -> str: ...


def f(n: int | str) -> int | str:
    """Do a thing.

    Parameters
    ----------
    n : int or str
        A value.

    Returns
    -------
    int or str
        The value.
    """
    return n
'''

_PROPERTY = '''"""M."""


class A:
    """A."""

    @property
    def n(self) -> int:
        """The number."""
        return 1
'''

_DUNDER = '''"""M."""


class A:
    """A."""

    def __repr__(self) -> str:
        return "A"
'''

_NESTED = '''"""M."""


def f() -> None:
    """Do a thing."""

    def inner(n: int) -> int:
        return n

    inner(1)
'''

_GENERATOR_WITH_NESTED_RETURN = '''"""M."""


def f() -> int:
    """Do a thing.

    Returns
    -------
    int
        The number.
    """

    def inner():
        yield 1

    return len(list(inner()))
'''

_VARARGS = '''"""M."""


def f(*args: int, **kwargs: int) -> None:
    """Do a thing."""
'''


def _run(tmp_path: Path, *, str_dir: str, str_source: str) -> subprocess.CompletedProcess:
    """Run the gate in a tree holding one module.

    Parameters
    ----------
    tmp_path : pathlib.Path
        The scratch tree, used as the gate's cwd.
    str_dir : str
        Directory under the tree that holds the module (``src``, ``bin`` or ``tests``).
    str_source : str
        Source text of the module.

    Returns
    -------
    subprocess.CompletedProcess
        The completed run, stdout and stderr captured as text.
    """
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "ok.py").write_text(
        '"""Clean module, so a bin/ or tests/ run is not a zero-discovery exit."""\n',
        encoding="utf-8",
    )
    path_module = tmp_path / str_dir / "m.py"
    path_module.parent.mkdir(parents=True, exist_ok=True)
    path_module.write_text(str_source, encoding="utf-8")
    return subprocess.run(  # noqa: S603
        [sys.executable, str(_GATE)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _reports(cls_run: subprocess.CompletedProcess, *, str_message: str) -> bool:
    """Return whether the run failed for the expected reason, not from a crash.

    Parameters
    ----------
    cls_run : subprocess.CompletedProcess
        The completed gate run.
    str_message : str
        Text the gate must print for the finding.

    Returns
    -------
    bool
        True when the exit code is 1 and the message is in stdout.
    """
    return cls_run.returncode == 1 and str_message in cls_run.stdout


@pytest.mark.parametrize("str_dir", ["src", "bin"])
def test_missing_parameters_section_fails(*, tmp_path: Path, str_dir: str) -> None:
    """A parameter with no ``Parameters`` section is a hard error in ``src/`` and ``bin/``."""
    cls_run = _run(tmp_path, str_dir=str_dir, str_source=_ONE_PARAM)
    assert _reports(cls_run, str_message="Parameters section in f()")


def test_varargs_count_as_parameters(*, tmp_path: Path) -> None:
    """``*args`` and ``**kwargs`` are arguments, so they need a ``Parameters`` section too."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_VARARGS)
    assert _reports(cls_run, str_message="Parameters section in f()")


def test_missing_returns_section_fails(*, tmp_path: Path) -> None:
    """A non-``None`` return annotation with no ``Returns`` section is a hard error."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_RETURNS_MISSING)
    assert _reports(cls_run, str_message="Returns section in f()")


def test_missing_yields_section_fails(*, tmp_path: Path) -> None:
    """A generator with no ``Yields`` section is a hard error."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_YIELDS_MISSING)
    assert _reports(cls_run, str_message="Yields section in g()")


def test_missing_yields_section_fails_for_async_generators(*, tmp_path: Path) -> None:
    """An async generator needs ``Yields`` just as a sync one does."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_ASYNC_YIELDS_MISSING)
    assert _reports(cls_run, str_message="Yields section in g()")


@pytest.mark.parametrize("str_dir", ["src", "bin"])
def test_missing_docstring_fails(*, tmp_path: Path, str_dir: str) -> None:
    """A public function with no docstring is a hard error in ``src/`` and ``bin/``."""
    cls_run = _run(tmp_path, str_dir=str_dir, str_source=_NO_DOCSTRING)
    assert _reports(cls_run, str_message="❌ Missing docstring in f()")


def test_missing_docstring_fails_for_private_functions(*, tmp_path: Path) -> None:
    """A ``_private`` function is not exempt, unlike under ruff's ``D1xx``."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_PRIVATE_NO_DOCSTRING)
    assert _reports(cls_run, str_message="❌ Missing docstring in _f()")


def test_missing_docstring_fails_for_init(*, tmp_path: Path) -> None:
    """``__init__`` is the one dunder that still needs a docstring."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_INIT_NO_DOCSTRING)
    assert _reports(cls_run, str_message="❌ Missing docstring in __init__()")


@pytest.mark.parametrize(
    ("str_source", "str_message"),
    [
        pytest.param(_BARE_HEADING, "Returns section in f()", id="no-underline"),
        pytest.param(_EMPTY_SECTION, "Parameters section in f()", id="no-text"),
        pytest.param(_ADJACENT_HEADING, "Parameters section in f()", id="next-heading"),
    ],
)
def test_an_empty_section_fails(*, tmp_path: Path, str_source: str, str_message: str) -> None:
    """A heading with no underline or no text documents nothing."""
    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)
    assert _reports(cls_run, str_message=str_message)


def test_a_tree_without_src_fails(*, tmp_path: Path) -> None:
    """The gate lives in ``bin/``, so files there must not hide a missing ``src/``."""
    path_module = tmp_path / "bin" / "m.py"
    path_module.parent.mkdir()
    path_module.write_text(_COMPLETE, encoding="utf-8")
    cls_run = subprocess.run(  # noqa: S603
        [sys.executable, str(_GATE)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert _reports(cls_run, str_message="refusing to report success")


def test_tests_tree_stays_soft(*, tmp_path: Path) -> None:
    """Test functions take fixture args, so ``tests/`` keeps warning instead of failing."""
    assert _run(tmp_path, str_dir="tests", str_source=_ONE_PARAM).returncode == 0


def test_complete_docstrings_pass(*, tmp_path: Path) -> None:
    """The positive control: every required section present exits 0."""
    assert _run(tmp_path, str_dir="src", str_source=_COMPLETE).returncode == 0


@pytest.mark.parametrize(
    "str_source",
    [
        _NONE_RETURN,
        _QUOTED_NONE_RETURN,
        _NO_ANNOTATION,
        _SELF_ONLY,
        _OVERLOAD,
        _PROPERTY,
        _SETTER,
        _BLANK_LINE_BEFORE_TEXT,
        _DUNDER,
        _NESTED,
    ],
    ids=[
        "none-return",
        "quoted-none-return",
        "no-annotation",
        "self-cls-only",
        "overload",
        "property",
        "setter",
        "blank-line-before-text",
        "dunder",
        "nested",
    ],
)
def test_exempt_shapes_pass(*, tmp_path: Path, str_source: str) -> None:
    """Shapes the rules deliberately exempt must not fail."""
    assert _run(tmp_path, str_dir="src", str_source=str_source).returncode == 0


def test_yield_inside_a_nested_function_does_not_make_the_outer_a_generator(
    *, tmp_path: Path
) -> None:
    """Only the function's own ``yield`` counts; a nested generator does not."""
    assert _run(tmp_path, str_dir="src", str_source=_GENERATOR_WITH_NESTED_RETURN).returncode == 0


def test_a_decorator_that_only_shares_the_overload_name_exempts_nothing(*, tmp_path: Path) -> None:
    """Without the ``typing`` import, ``@overload`` is an ordinary decorator."""
    str_source = '"""M."""\n\n\n@overload\ndef f() -> int:\n    return 1\n'

    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)

    assert _reports(cls_run, str_message="Missing docstring in f()")


def test_an_overload_name_bound_again_after_the_import_exempts_nothing(*, tmp_path: Path) -> None:
    """A local ``def overload`` replaces the ``typing`` one, so its stubs are ordinary."""
    str_source = (
        '"""M."""\nfrom typing import overload\n\n\ndef overload(fn):\n    """D.\n\n'
        '    Parameters\n    ----------\n    fn : object\n        F.\n    """\n    return fn\n\n\n'
        "@overload\ndef f() -> int:\n    return 1\n"
    )

    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)

    assert _reports(cls_run, str_message="Missing docstring in f()")


def test_an_overload_reached_through_a_module_alias_is_exempt(*, tmp_path: Path) -> None:
    """``import typing as t`` and ``@t.overload`` mark a stub like the bare name does."""
    str_source = _OVERLOAD.replace("from typing import overload", "import typing as t").replace(
        "@overload", "@t.overload"
    )

    assert _run(tmp_path, str_dir="src", str_source=str_source).returncode == 0


@pytest.mark.parametrize("str_name", ["setter", "getter", "deleter"])
def test_a_decorator_that_only_shares_an_accessor_name_exempts_nothing(
    *, tmp_path: Path, str_name: str
) -> None:
    """An ordinary function under ``@setter`` still documents what it returns."""
    str_source = f'"""M."""\n\n\n@{str_name}\ndef f() -> int:\n    """Do."""\n    return 1\n'

    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)

    assert _reports(cls_run, str_message="Missing or empty Returns section in f()")


@pytest.mark.parametrize("str_annotation", ["t.NoReturn", '"t.Never"'])
def test_a_qualified_no_return_needs_no_returns(*, tmp_path: Path, str_annotation: str) -> None:
    """``NoReturn``/``Never`` promise no value however the module is imported."""
    str_source = (
        f'"""M."""\nimport typing as t\n\n\ndef f() -> {str_annotation}:\n'
        '    """Do."""\n    raise ValueError\n'
    )

    assert _run(tmp_path, str_dir="src", str_source=str_source).returncode == 0


_UNION_WITH_NEVER = '''"""M."""
import typing


def f() -> int | typing.Never:
    """Do."""
    return 1
'''


@pytest.mark.parametrize(
    "str_source",
    [
        _OVERLOAD.replace(
            "from typing import overload",
            "from typing import overload as checked\nfrom mylib import checked",
        ).replace("@overload", "@checked"),
        _OVERLOAD.replace("from typing import", "from .typing import"),
        _OVERLOAD.replace(
            "from typing import overload\n",
            'if FLAG:\n    def g() -> None:\n        """G."""\n'
            "        from typing import overload\n",
        ),
        _OVERLOAD.replace(
            "from typing import overload\n",
            "if FLAG:\n    from typing import overload\nelse:\n    from mylib import overload\n",
        ),
        _OVERLOAD.replace(
            "from typing import overload\n",
            "if FLAG:\n    overload = None\nelse:\n    from typing import overload\n",
        ),
    ],
    ids=[
        "imported-again",
        "relative-import",
        "function-body-import-in-a-block",
        "other-module-in-the-else",
        "other-binding-in-the-if",
    ],
)
def test_a_name_that_is_not_typing_overload_exempts_nothing(
    *, tmp_path: Path, str_source: str
) -> None:
    """Only ``typing``'s own ``overload``, still bound to that name, marks a stub."""
    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)

    assert _reports(cls_run, str_message="Missing docstring in f()")


@pytest.mark.parametrize(
    "str_source",
    [
        _OVERLOAD + '\n\ndef g() -> None:\n    """G."""\n    overload = 1\n',
        _SETTER.replace("@n.setter", "@Base.n.setter"),
        _SETTER.replace("def n(self, value", "def m(self, value"),
        _OVERLOAD + "\n\nREGISTRY = {}\nREGISTRY[overload] = 1\n",
        _OVERLOAD.replace(
            "from typing import overload\n",
            "from typing import overload\nif FLAG:\n    overload: object\n",
        ),
        _OVERLOAD.replace(
            "from typing import overload\n",
            "if FLAG:\n    from typing import overload\n"
            "else:\n    from typing_extensions import overload\n",
        ),
        _OVERLOAD.replace("from typing", "overload = None\nfrom typing"),
        _OVERLOAD.replace(
            "from typing import overload\n",
            "try:\n    from typing import overload\nexcept ImportError:\n\n"
            "    def overload() -> None:\n"
            '        """D."""\n',
        ),
    ],
    ids=[
        "function-local-name",
        "setter-through-the-base-class",
        "setter-under-another-name",
        "name-read-in-a-subscript-target",
        "annotation-without-a-value",
        "typing-in-both-branches",
        "bound-before-the-import",
        "import-with-a-fallback",
    ],
)
def test_a_shape_that_changes_no_module_name_stays_exempt(
    *, tmp_path: Path, str_source: str
) -> None:
    """A local variable rebinds nothing, and a base-class setter is still a setter."""
    assert _run(tmp_path, str_dir="src", str_source=str_source).returncode == 0


def test_a_union_with_never_still_needs_returns(*, tmp_path: Path) -> None:
    """``int | typing.Never`` returns a value, unlike ``typing.Never`` alone."""
    cls_run = _run(tmp_path, str_dir="src", str_source=_UNION_WITH_NEVER)

    assert _reports(cls_run, str_message="Missing or empty Returns section")


def test_a_no_return_of_another_module_still_needs_returns(*, tmp_path: Path) -> None:
    """``Models.NoReturn`` is a value type that only shares the name."""
    str_source = '"""M."""\n\n\ndef f() -> Models.NoReturn:\n    """Do."""\n    return 1\n'

    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)

    assert _reports(cls_run, str_message="Missing or empty Returns section")


def test_a_no_return_of_an_unrelated_module_named_t_still_needs_returns(*, tmp_path: Path) -> None:
    """``t`` is a ``typing`` prefix only where the module imports ``typing`` under it."""
    str_source = (
        '"""M."""\nimport mylib as t\n\n\ndef f() -> t.NoReturn:\n    """Do."""\n    return 1\n'
    )

    cls_run = _run(tmp_path, str_dir="src", str_source=str_source)

    assert _reports(cls_run, str_message="Missing or empty Returns section in f()")


def test_a_no_return_alias_rebound_later_still_needs_no_returns(*, tmp_path: Path) -> None:
    """The annotation was evaluated while ``t`` was ``typing``, so a later rebinding is moot."""
    str_source = (
        '"""M."""\nimport typing as t\n\n\ndef f() -> t.NoReturn:\n'
        '    """Do."""\n    raise ValueError\n\n\nt = object()\n'
    )

    assert _run(tmp_path, str_dir="src", str_source=str_source).returncode == 0
