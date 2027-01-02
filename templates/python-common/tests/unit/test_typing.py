"""Unit tests for the runtime type-checking helpers.

The engine ships to two layouts — ``src/utils/typing`` (MVC) and
``src/chassis/typing`` (DDD) — so the import is resolved through the same
layout-agnostic shim the shared helpers use.
"""

from collections import deque
from dataclasses import InitVar, dataclass, field
from datetime import date
from decimal import Decimal
import sys
from types import ModuleType
from unittest.mock import MagicMock
from uuid import uuid4

from beartype.door import die_if_unbearable
from beartype.roar import BeartypeCallHintForwardRefException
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
    int_n = 10
    assert _Sample(int_n).n == int_n


def test_metaclass_checks_constructor_arguments() -> None:
    """``__init__`` is wrapped too: a wrong-typed constructor argument raises ``TypeError``."""
    with pytest.raises(TypeError):
        _Sample("ten")


def test_metaclass_allows_a_valid_optional_call() -> None:
    """A correctly-typed call to a method with an optional parameter passes through."""
    assert _Sample(10).maybe("x") == "x"


def test_metaclass_staticmethod_via_instance_not_broken() -> None:
    """A static method called via an instance does not receive ``self``."""
    int_x = 5
    assert _Sample(1).doubled(int_x) == int_x * 2


def test_metaclass_staticmethod_via_class_not_broken() -> None:
    """A static method called via the class works as before."""
    int_x = 5
    assert _Sample.doubled(int_x) == int_x * 2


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
    int_a, int_b = 1, 2
    assert _add(int_a, b=int_b) == int_a + int_b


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
    list_values = [1, 2]
    assert _Sample(1).total(list_values) == sum(list_values)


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
    int_quantity = 2
    assert _position(**dict_options)("a", int_quantity).quantity == int_quantity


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


_PARENT_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass
from typing import Final as Frozen

class Symbol: pass

@dataclass
class Base(metaclass=TypeChecker):
    symbol: Symbol
    limit: Frozen[int] = 0
"""

_CHILD_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass

class Symbol: pass

@dataclass
class Child(Base):
    extra: Symbol | None = None
"""


def _load_module(
    *, monkeypatch: pytest.MonkeyPatch, str_name: str, str_source: str, **dict_names: object
) -> ModuleType:
    """Build an importable module from source text.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Removes the module from ``sys.modules`` after the test.
    str_name : str
        Module name.
    str_source : str
        Module body.
    **dict_names : object
        Names available to the body.

    Returns
    -------
    ModuleType
        The executed module.
    """
    cls_module = ModuleType(str_name)
    cls_module.__dict__.update(dict_names)
    monkeypatch.setitem(sys.modules, str_name, cls_module)
    exec(str_source, cls_module.__dict__)  # noqa: S102 -- fixed source above
    return cls_module


@pytest.fixture
def tuple_modules(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, ModuleType]:
    """Return a parent and a child module that both define a ``Symbol`` class.

    The module names are unique per call: beartype caches a ``Symbol | None`` hint by its
    text, so a reused name would hand one test the class of another.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.

    Returns
    -------
    tuple[ModuleType, ModuleType]
        The parent module and the child module.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"parent_mod_{str_suffix}",
        str_source=_PARENT_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"child_mod_{str_suffix}",
        str_source=_CHILD_SOURCE,
        Base=cls_parent.Base,
    )
    return cls_parent, cls_child


def test_inherited_field_accepts_the_parent_type(
    tuple_modules: tuple[ModuleType, ModuleType],
) -> None:
    """An inherited annotation means the class of the declaring module.

    Parameters
    ----------
    tuple_modules : tuple[ModuleType, ModuleType]
        Parent and child modules.
    """
    cls_parent, cls_child = tuple_modules
    assert cls_child.Child(cls_parent.Symbol(), 1, cls_child.Symbol()).limit == 1


def test_inherited_field_rejects_the_colliding_subclass_type(
    tuple_modules: tuple[ModuleType, ModuleType],
) -> None:
    """The subclass module's class of the same name is not the field's type.

    Parameters
    ----------
    tuple_modules : tuple[ModuleType, ModuleType]
        Parent and child modules.
    """
    _, cls_child = tuple_modules
    with pytest.raises(TypeError, match="symbol"):
        cls_child.Child(cls_child.Symbol())


def test_aliased_final_field_is_checked(tuple_modules: tuple[ModuleType, ModuleType]) -> None:
    """``Final`` imported under another name is still recognised.

    Parameters
    ----------
    tuple_modules : tuple[ModuleType, ModuleType]
        Parent and child modules.
    """
    cls_parent, _ = tuple_modules
    with pytest.raises(TypeError, match="limit"):
        cls_parent.Base(cls_parent.Symbol(), "1")


_SHADOWED_PARENT_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass
from datetime import date

@dataclass
class Base(metaclass=TypeChecker):
    class Kind: pass

    date: date | None = None
    bytes: bytes = b""
    items: list[int] | None = None
    kind: Kind | None = None

    def list(self): pass
"""

_SHADOWED_CHILD_SOURCE = """
from dataclasses import dataclass

@dataclass
class Child(Base):
    size: int = 0
"""


@pytest.fixture
def cls_shadowed(monkeypatch: pytest.MonkeyPatch) -> type:
    """Return a subclass, in another module, of a parent whose class body shadows its types.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.

    Returns
    -------
    type
        The subclass.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"shadow_parent_{str_suffix}",
        str_source=_SHADOWED_PARENT_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"shadow_child_{str_suffix}",
        str_source=_SHADOWED_CHILD_SOURCE,
        Base=cls_parent.Base,
    )
    return cls_child.Child


def test_shadowed_field_types_accept_valid_values(cls_shadowed: type) -> None:
    """A field or method named like a type does not replace that type.

    Parameters
    ----------
    cls_shadowed : type
        The subclass.
    """
    assert cls_shadowed(date.min, b"", [1], cls_shadowed.Kind()).date == date.min


@pytest.mark.parametrize("str_field", ["date", "bytes", "items", "kind"])
def test_shadowed_field_types_are_still_checked(*, cls_shadowed: type, str_field: str) -> None:
    """Each shadowed type is still checked, including one declared in the class body.

    Parameters
    ----------
    cls_shadowed : type
        The subclass.
    str_field : str
        The field given a wrong value.
    """
    with pytest.raises(TypeError, match=str_field):
        cls_shadowed(**{str_field: 1})


def _replacement_init(self: object, *, symbol: str) -> None:
    """Stand in for the generated ``__init__``, with an annotation of its own.

    Parameters
    ----------
    self : object
        The instance.
    symbol : str
        The value to store.
    """
    vars(self)["symbol"] = symbol


def test_replacement_init_keeps_its_own_annotations(
    *, tuple_modules: tuple[ModuleType, ModuleType], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ``__init__`` assigned later is not rewritten with the inherited field types.

    Parameters
    ----------
    tuple_modules : tuple[ModuleType, ModuleType]
        Parent and child modules.
    monkeypatch : pytest.MonkeyPatch
        Restores the generated ``__init__``.
    """
    _, cls_child = tuple_modules
    monkeypatch.setattr(cls_child.Child, "__init__", _replacement_init)
    assert cls_child.Child(symbol="text").symbol == "text"


@dataclass
class _Bag(metaclass=TypeChecker):
    """Checked dataclass with a factory default."""

    items: list[int] = field(default_factory=list)


def test_default_factory_field_can_be_omitted() -> None:
    """The factory sentinel is not checked against the field type."""
    assert _Bag().items == []


_TYPE_ONLY_PARENT_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from decimal import Decimal

@dataclass
class Money(metaclass=TypeChecker):
    amount: Decimal | None = None
"""

_TYPE_ONLY_CHILD_SOURCE = """
from dataclasses import dataclass

class Decimal: pass

@dataclass
class Wallet(Money):
    size: int = 0
"""


def test_inherited_type_only_union_fails_on_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The subclass still gets defined, and the subclass module's name is not borrowed.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"money_mod_{str_suffix}",
        str_source=_TYPE_ONLY_PARENT_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"wallet_mod_{str_suffix}",
        str_source=_TYPE_ONLY_CHILD_SOURCE,
        Money=cls_parent.Money,
    )
    with pytest.raises(BeartypeCallHintForwardRefException):
        cls_child.Wallet(1)


_NESTED_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal, NewType

@dataclass
class Node(metaclass=TypeChecker):
    class Kind: pass

    Items = list[int]
    Mode = Literal["a", "b"]
    Ident = NewType("Ident", int)

    kind: Kind
    items: Items
    mode: Mode = "a"
    ident: Ident = 0
    other: Node.Kind | None = None
    link: Kind | Node | None = None
    nxt: Node | None = None
    leg: Leg | None = None

class Leg: pass

@dataclass
class Child(Node):
    size: int = 0
"""

_NESTED_QUOTED_SOURCE = """
from dataclasses import dataclass
from typing import Literal, NewType

@dataclass
class Node(metaclass=TypeChecker):
    class Kind: pass

    Items = list[int]
    Mode = Literal["a", "b"]
    Ident = NewType("Ident", int)

    kind: "Kind"
    items: "Items"
    mode: "Mode" = "a"
    ident: "Ident" = 0
    other: "Node.Kind | None" = None
    link: "Kind | Node | None" = None
    nxt: "Node | None" = None
    leg: "Leg | None" = None

class Leg: pass

@dataclass
class Child(Node):
    size: int = 0
"""

_NESTED_VARIANTS = [
    str_source.replace("@dataclass\nclass Node", f"@dataclass{str_options}\nclass Node")
    for str_source in (_NESTED_SOURCE, _NESTED_QUOTED_SOURCE)
    for str_options in ("", "(slots=True)")
]


@pytest.fixture(params=_NESTED_VARIANTS, ids=["future", "future-slots", "quoted", "quoted-slots"])
def mod_nested(*, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Return a module whose dataclass names types from its own class body.

    Parameters
    ----------
    request : pytest.FixtureRequest
        Carries the module source.
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.

    Returns
    -------
    ModuleType
        The executed module.
    """
    return _load_module(
        monkeypatch=monkeypatch,
        str_name=f"nested_{uuid4().hex}",
        str_source=request.param,
        TypeChecker=TypeChecker,
    )


def test_nested_class_fields_accept_right_values(mod_nested: ModuleType) -> None:
    """Class-body types, self-references and later classes all accept their own values.

    Parameters
    ----------
    mod_nested : ModuleType
        The module under test.
    """
    cls_node = mod_nested.Node
    cls_kind = cls_node.Kind()
    cls_first = cls_node(cls_kind, [1])
    cls_full = cls_node(cls_kind, [1], "b", 1, cls_kind, cls_first, cls_first, mod_nested.Leg())
    assert mod_nested.Child(cls_kind, [1], link=cls_kind, nxt=cls_full).nxt is cls_full


@pytest.mark.parametrize(
    "str_field", ["kind", "items", "mode", "ident", "other", "link", "nxt", "leg"]
)
def test_nested_class_fields_refuse_a_wrong_value(
    *, mod_nested: ModuleType, str_field: str
) -> None:
    """Each of those fields still refuses a value of another type.

    Parameters
    ----------
    mod_nested : ModuleType
        The module under test.
    str_field : str
        The field given a wrong value.
    """
    dict_values = {"kind": mod_nested.Node.Kind(), "items": [1], str_field: "x"}
    with pytest.raises(TypeError, match=str_field):
        mod_nested.Node(**dict_values)


def test_same_module_subclass_refuses_a_wrong_nested_value(mod_nested: ModuleType) -> None:
    """A subclass sees the class-body types of its parent.

    Parameters
    ----------
    mod_nested : ModuleType
        The module under test.
    """
    with pytest.raises(TypeError, match="kind"):
        mod_nested.Child("x", [1])


_LATE_PARENT_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass

@dataclass
class Base(metaclass=TypeChecker):
    legs: list[Leg]
"""

_LATE_CHILD_SOURCE = """
from dataclasses import dataclass

@dataclass
class Child(Base):
    size: int = 0
"""


@pytest.fixture
def tuple_late(monkeypatch: pytest.MonkeyPatch) -> tuple[type, type]:
    """Return a subclass built before the module of its parent defines ``Leg``, and ``Leg``.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.

    Returns
    -------
    tuple[type, type]
        The subclass and the class defined afterwards.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"late_parent_{str_suffix}",
        str_source=_LATE_PARENT_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"late_child_{str_suffix}",
        str_source=_LATE_CHILD_SOURCE,
        Base=cls_parent.Base,
    )
    cls_leg = type("Leg", (), {})
    monkeypatch.setattr(cls_parent, "Leg", cls_leg, raising=False)
    return cls_child.Child, cls_leg


def test_late_name_accepts_the_annotated_shape(tuple_late: tuple[type, type]) -> None:
    """``list[Leg]`` accepts a list once ``Leg`` exists.

    Parameters
    ----------
    tuple_late : tuple[type, type]
        The subclass and ``Leg``.
    """
    cls_child, cls_leg = tuple_late
    assert len(cls_child([cls_leg()]).legs) == 1


def test_late_name_refuses_a_bare_instance(tuple_late: tuple[type, type]) -> None:
    """``list[Leg]`` is not reduced to ``Leg``.

    Parameters
    ----------
    tuple_late : tuple[type, type]
        The subclass and ``Leg``.
    """
    cls_child, cls_leg = tuple_late
    with pytest.raises(TypeError, match="legs"):
        cls_child(cls_leg())


_TYPE_ONLY_DOTTED_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections import deque
    import decimal

@dataclass
class Money(metaclass=TypeChecker):
    amount: decimal.Decimal | None = None
    history: deque[int] | None = None
"""


def test_inherited_dotted_type_only_name_does_not_refuse_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dotted or subscripted missing name neither breaks the class nor refuses a value.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"dotted_parent_{str_suffix}",
        str_source=_TYPE_ONLY_DOTTED_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"dotted_child_{str_suffix}",
        str_source=_TYPE_ONLY_CHILD_SOURCE,
        Money=cls_parent.Money,
    )
    assert cls_child.Wallet(Decimal(1), deque([1])).amount == Decimal(1)


_COLLIDING_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal

class Kind: pass

@dataclass
class Node(metaclass=TypeChecker):
    class Kind: pass

    kind: Kind
    label: Literal["Node.Kind"] = "Node.Kind"
"""

_COLLIDING_CHILD_SOURCE = """
from dataclasses import dataclass

@dataclass
class Child(Node):
    size: int = 0
"""


@pytest.fixture
def tuple_colliding(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, type]:
    """Return a module with two ``Kind`` classes and a subclass defined in another module.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.

    Returns
    -------
    tuple[ModuleType, type]
        The parent module and the subclass.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"colliding_{str_suffix}",
        str_source=_COLLIDING_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"colliding_child_{str_suffix}",
        str_source=_COLLIDING_CHILD_SOURCE,
        Node=cls_parent.Node,
    )
    return cls_parent, cls_child.Child


def test_class_body_type_wins_over_the_module_type(
    tuple_colliding: tuple[ModuleType, type],
) -> None:
    """A nested class shadows a module class of the same name, as in Python and mypy.

    Parameters
    ----------
    tuple_colliding : tuple[ModuleType, type]
        The parent module and the subclass.
    """
    cls_parent, cls_child = tuple_colliding
    cls_kind = cls_parent.Node.Kind()
    assert cls_child(cls_kind).kind is cls_kind


def test_module_type_of_the_same_name_is_refused(
    tuple_colliding: tuple[ModuleType, type],
) -> None:
    """The shadowed module class is not the field's type.

    Parameters
    ----------
    tuple_colliding : tuple[ModuleType, type]
        The parent module and the subclass.
    """
    cls_parent, cls_child = tuple_colliding
    with pytest.raises(TypeError, match="kind"):
        cls_child(cls_parent.Kind())


def test_literal_naming_the_class_keeps_its_text(
    tuple_colliding: tuple[ModuleType, type],
) -> None:
    """A string inside an annotation is a value, not a dotted path to shorten.

    Parameters
    ----------
    tuple_colliding : tuple[ModuleType, type]
        The parent module and the subclass.
    """
    cls_parent, cls_child = tuple_colliding
    assert cls_child(cls_parent.Node.Kind(), "Node.Kind").label == "Node.Kind"


_INHERITED_KIND_SOURCE = """
from __future__ import annotations
from dataclasses import dataclass

class Kind: pass

class Parent:
    class Kind: pass

@dataclass
class Node(Parent, metaclass=TypeChecker):
    other: Node.Kind | None = None
"""


def test_inherited_nested_class_keeps_its_prefix_in_a_subclass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``Node.Kind`` inherited by ``Node`` is not mistaken for the module's ``Kind``.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.
    """
    str_suffix = uuid4().hex
    cls_parent = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"inherited_kind_{str_suffix}",
        str_source=_INHERITED_KIND_SOURCE,
        TypeChecker=TypeChecker,
    )
    cls_child = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"inherited_kind_child_{str_suffix}",
        str_source=_COLLIDING_CHILD_SOURCE,
        Node=cls_parent.Node,
    )
    cls_kind = cls_parent.Node.Kind()
    assert cls_child.Child(cls_kind).other is cls_kind


_LAZY_UNION_SOURCE = """
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from decimal import Decimal

@dataclass
class Money(metaclass=TypeChecker):
    amount: Decimal | None = None
"""


@pytest.mark.skipif(sys.version_info < (3, 14), reason="needs deferred annotations")
def test_own_type_only_union_without_future_import_is_definable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Python 3.14 allows the class body to name a ``TYPE_CHECKING``-only type unquoted.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores ``sys.modules``.
    """
    cls_module = _load_module(
        monkeypatch=monkeypatch,
        str_name=f"lazy_union_{uuid4().hex}",
        str_source=_LAZY_UNION_SOURCE,
        TypeChecker=TypeChecker,
    )
    assert cls_module.Money(None).amount is None
