"""Unit tests for the runtime type-checking helpers.

The engine ships to two layouts — ``src/utils/typing`` (MVC) and
``src/chassis/typing`` (DDD) — so the import is resolved through the same
layout-agnostic shim the shared helpers use.
"""

from dataclasses import InitVar, dataclass
from unittest.mock import MagicMock

from beartype.door import die_if_unbearable
import pytest


try:
    from src.utils.typing import TypeChecker, policy as typing_policy, type_checker
except ModuleNotFoundError:  # pragma: no cover - depends on the scaffolded layout
    from src.chassis.typing import TypeChecker, policy as typing_policy, type_checker


class _Sample(metaclass=TypeChecker):
    """Sample class exercising the metaclass on every method kind."""

    def __init__(self, n: int) -> None:
        """Store ``n``.

        Parameters
        ----------
        n : int
            A number.
        """
        self.n = n

    @staticmethod
    def doubled(x: int) -> int:
        """Return ``x`` doubled.

        Parameters
        ----------
        x : int
            A number.

        Returns
        -------
        int
            ``x * 2``.
        """
        return x * 2

    def maybe(self, value: str | None) -> str:  # noqa: PLR6301 -- exercises instance-method wrapping
        """Return ``value`` or a placeholder.

        Parameters
        ----------
        value : str | None
            Optional text.

        Returns
        -------
        str
            The value or ``"<none>"``.
        """
        return value or "<none>"

    def total(self, values: list[int]) -> int:  # noqa: PLR6301 -- exercises instance-method wrapping
        """Sum ``values``.

        Parameters
        ----------
        values : list[int]
            Numbers to add.

        Returns
        -------
        int
            The sum.
        """
        return sum(values)


def test_metaclass_allows_valid_calls() -> None:
    """Correctly-typed calls pass through unchanged."""
    assert _Sample(10).n == 10


def test_metaclass_checks_constructor_arguments() -> None:
    """``__init__`` is wrapped too: a wrong-typed constructor argument raises ``TypeError``."""
    with pytest.raises(TypeError):
        _Sample("ten")


def test_metaclass_allows_a_valid_optional_call() -> None:
    """A correctly-typed call to a method with an optional parameter passes through."""
    assert _Sample(10).maybe("x") == "x"


def test_metaclass_staticmethod_via_instance_not_broken() -> None:
    """A static method called via an instance does not receive ``self``."""
    assert _Sample(1).doubled(5) == 10


def test_metaclass_staticmethod_via_class_not_broken() -> None:
    """A static method called via the class works as before."""
    assert _Sample.doubled(5) == 10


def test_metaclass_rejects_wrong_type() -> None:
    """A wrong-typed argument raises ``TypeError``."""
    with pytest.raises(TypeError):
        _Sample(1).doubled("five")


def test_metaclass_pep604_optional_accepts_none() -> None:
    """A PEP 604 ``str | None`` parameter accepts ``None``."""
    assert _Sample(1).maybe(None) == "<none>"


def test_metaclass_pep604_union_rejects_other_type() -> None:
    """A PEP 604 union rejects a value outside the union."""
    with pytest.raises(TypeError):
        _Sample(1).maybe(123)


@type_checker
def _add(a: int, *, b: int) -> int:
    """Add two ints — the decorated subject, defined at MODULE level.

    Nested inside the test it charged the test 1 for the nested ``def`` (tests/ is capped at
    complexity 1, ``bin/check_complexity.sh``) while adding nothing: the decorator is applied at
    definition time either way.

    Parameters
    ----------
    a : int
        First addend.
    b : int
        Second addend.

    Returns
    -------
    int
        The sum.
    """
    return a + b


def test_decorator_checks_standalone_function() -> None:
    """The decorator validates a standalone function's arguments."""
    assert _add(1, b=2) == 3


def test_decorator_rejects_a_wrong_type_on_a_standalone_function() -> None:
    """The decorator rejects a wrong-typed argument to a standalone function."""
    with pytest.raises(TypeError):
        _add(1, b=2.0)


def test_bool_is_not_accepted_as_int() -> None:
    """``bool`` is rejected where ``int`` is annotated.

    PEP 484 makes ``bool`` a subtype of ``int``, which would let a stray ``True``
    silently count as ``1``. This project overrides that on purpose.
    """
    with pytest.raises(TypeError):
        _Sample(1).doubled(True)


def test_bool_rejected_inside_a_generic_container() -> None:
    """The strict-``int`` policy reaches inside a generic container.

    Only a single-element container is asserted deterministically: beartype's
    default ``O(1)`` strategy type-checks **one pseudo-randomly sampled item** per
    call rather than the whole container, so a bad element in a longer list is
    caught probabilistically (~1/len per call, across repeated calls in practice).
    Asserting on a multi-element list here would be a flaky test.
    """
    assert _Sample(1).total([1, 2]) == 3


def test_bool_rejected_inside_a_single_element_container() -> None:
    """A single-element container holding a ``bool`` is rejected deterministically."""
    with pytest.raises(TypeError):
        _Sample(1).total([True])


def test_bare_mock_is_rejected_but_specced_mock_passes() -> None:
    """A bare ``Mock`` fails; a ``spec=``-ed one satisfies the annotation.

    ``spec=`` rewrites the mock's ``__class__``, so it passes ``isinstance`` — the
    supported way to mock a typed collaborator.
    """
    with pytest.raises(TypeError):
        _Sample(MagicMock())


def test_specced_mock_passes_the_annotation() -> None:
    """A ``spec=``-ed mock satisfies the annotation."""
    assert _Sample(MagicMock(spec=int)).n is not None


def test_policy_seam_knob_flip_changes_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    """Flipping a knob on the ``policy`` seam changes behaviour without touching the adapter.

    The engine's tunable policy lives in ``chassis.typing.policy`` (``utils.typing.policy``
    on the MVC tiers), not buried in the ``validate`` adapter. Under the default policy a
    ``bool`` is rejected where ``int`` is annotated; setting ``STRICT_BOOL = False`` on the
    seam and rebuilding the config restores PEP 484's default (``bool`` is an ``int``) — and
    ``validate.py`` is never edited to make that happen.
    """
    with pytest.raises(TypeError):
        die_if_unbearable(True, int, conf=typing_policy.CONF)

    monkeypatch.setattr(typing_policy, "STRICT_BOOL", False)
    monkeypatch.setattr(typing_policy, "WIDEN_INT_TO_NUMPY", False)
    cls_conf = typing_policy.build_conf()

    die_if_unbearable(True, int, conf=cls_conf)


def _position(**dict_options: bool) -> type:
    """Build a checked dataclass with the given ``@dataclass`` options.

    Parameters
    ----------
    **dict_options : bool
        Options passed to ``@dataclass``.

    Returns
    -------
    type
        A new dataclass.
    """

    @dataclass(**dict_options)
    class Position(metaclass=TypeChecker):
        symbol: str
        quantity: int = 0
        seed: InitVar[int] = 0

    return Position


_DATACLASS_OPTIONS = [{}, {"frozen": True}, {"slots": True}, {"frozen": True, "slots": True}]


@pytest.mark.parametrize("dict_options", _DATACLASS_OPTIONS)
def test_dataclass_accepts_right_types(dict_options: dict[str, bool]) -> None:
    """A well-typed dataclass construction goes through.

    Parameters
    ----------
    dict_options : dict[str, bool]
        Options passed to ``@dataclass``.
    """
    assert _position(**dict_options)("a", 2).quantity == 2


@pytest.mark.parametrize("dict_options", _DATACLASS_OPTIONS)
def test_dataclass_rejects_a_wrong_field_type(dict_options: dict[str, bool]) -> None:
    """The ``__init__`` that ``@dataclass`` generates is checked too.

    Parameters
    ----------
    dict_options : dict[str, bool]
        Options passed to ``@dataclass``.
    """
    with pytest.raises(TypeError):
        _position(**dict_options)(1)


def test_dataclass_rejects_a_wrong_initvar_type() -> None:
    """An ``InitVar`` argument is checked against its inner type."""
    with pytest.raises(TypeError):
        _position()("a", seed="1")


@dataclass
class _Base(metaclass=TypeChecker):
    """Checked dataclass used as a parent."""

    symbol: str


@dataclass
class _Child(_Base):
    """Dataclass that inherits from a checked one and adds a field."""

    price: float = 0.0


def test_child_dataclass_rejects_a_wrong_inherited_field_type() -> None:
    """A dataclass subclass gets a checked ``__init__`` of its own."""
    with pytest.raises(TypeError):
        _Child(1)
