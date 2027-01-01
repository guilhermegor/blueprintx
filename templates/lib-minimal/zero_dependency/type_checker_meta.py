"""Standard-library metaclass that applies ``type_checker`` to a class's public methods."""

from __future__ import annotations

import builtins
import sys
from types import FunctionType
from typing import get_type_hints

from .type_checker import type_checker


@type_checker
def _is_skipped_dunder(*, str_attr: str) -> bool:
    """Return whether ``str_attr`` is a dunder the metaclass leaves untouched.

    Parameters
    ----------
    str_attr : str
        The attribute name in the class body.

    Returns
    -------
    bool
        ``True`` for every ``__dunder__`` name except ``__init__``.
    """
    return str_attr != "__init__" and str_attr.startswith("__") and str_attr.endswith("__")


@type_checker
def _wrap_function(*, str_attr: str, obj_value: object) -> object:
    """Return ``obj_value`` wrapped in ``type_checker`` when it is a public, undecorated function.

    Dunders other than ``__init__``, nested classes, properties and already-decorated
    functions come back unchanged.

    Parameters
    ----------
    str_attr : str
        The attribute name in the class body.
    obj_value : object
        The attribute value.

    Returns
    -------
    object
        The wrapped function, or ``obj_value`` itself.
    """
    if (
        not callable(obj_value)
        or isinstance(obj_value, type)
        or _is_skipped_dunder(str_attr=str_attr)
        or hasattr(obj_value, "__wrapped__")
    ):
        return obj_value
    return type_checker(obj_value)


@type_checker
def _wrap_attribute(*, str_attr: str, obj_value: object) -> object:
    """Return ``obj_value`` with its underlying function wrapped, keeping the descriptor kind.

    ``staticmethod`` and ``classmethod`` objects are unwrapped to ``__func__``, wrapped, and
    rebuilt as the same descriptor type.

    Parameters
    ----------
    str_attr : str
        The attribute name in the class body.
    obj_value : object
        The attribute value.

    Returns
    -------
    object
        The wrapped attribute, or ``obj_value`` itself.
    """
    if isinstance(obj_value, (staticmethod, classmethod)):
        fn_wrapped = _wrap_function(str_attr=str_attr, obj_value=obj_value.__func__)
        return type(obj_value)(fn_wrapped)  # type: ignore[arg-type]
    return _wrap_function(str_attr=str_attr, obj_value=obj_value)


@type_checker
def _resolve_field(*, cls_owner: type, str_field: str) -> object:
    """Resolve a field annotation in the namespace of the class that declares it.

    The declaring module and the builtins win over the class body, where a field name is never
    a type: in ``date: date | None = None`` the type is the imported ``date``.

    Parameters
    ----------
    cls_owner : type
        The dataclass declaring the field.
    str_field : str
        Field name.

    Returns
    -------
    object
        The resolved annotation; ``object`` (unchecked) when a name exists only under
        ``TYPE_CHECKING``.
    """
    annotation = cls_owner.__annotations__[str_field]
    cls_stub = type("_Field", (), {"__annotations__": {str_field: annotation}})
    module = sys.modules.get(cls_owner.__module__)
    dict_module = getattr(module, "__dict__", {})
    dict_body = {
        str_name: value
        for str_name, value in vars(cls_owner).items()
        if str_name not in cls_owner.__dict__["__dataclass_fields__"]
    }
    try:
        return get_type_hints(
            cls_stub,
            globalns=dict_module,
            localns={**dict_body, **vars(builtins), **dict_module},
            include_extras=True,
        )[str_field]
    except NameError:
        return object


@type_checker
def _bind_field_modules(*, cls: type, fn_init: FunctionType) -> None:
    """Resolve the inherited annotations of a generated ``__init__`` in place.

    ``@dataclass`` looks names up in the subclass module, where an inherited field's type
    can be missing or mean another class. It assigns ``__init__`` only while the class has
    none, so a later replacement keeps its own annotations.

    Parameters
    ----------
    cls : type
        The dataclass being built.
    fn_init : FunctionType
        The ``__init__`` that ``@dataclass`` generated for it.

    Returns
    -------
    None
        Nothing.
    """
    if "__init__" in cls.__dict__:
        return
    dict_owners = {
        str_field: base
        for base in reversed(cls.__mro__)
        if "__dataclass_fields__" in base.__dict__
        for str_field in base.__dict__.get("__annotations__", {})
    }
    fn_init.__annotations__.update(
        {
            str_field: _resolve_field(cls_owner=cls_owner, str_field=str_field)
            for str_field, cls_owner in dict_owners.items()
            if str_field in fn_init.__annotations__ and cls_owner.__module__ != cls.__module__
        }
    )


class TypeChecker(type):
    """Wrap every public method and ``__init__`` of the class in ``type_checker``.

    Mirrors the third-party-backed ``TypeChecker`` the other BlueprintX tiers ship, so the
    ``check_typing`` gate holds in zero-dependency mode too.
    """

    def __new__(  # noqa: PLR0917 - type.__new__ fixes this positional signature
        mcs, str_name: str, tuple_bases: tuple[type, ...], dict_namespace: dict[str, object]
    ) -> TypeChecker:
        """Build the class with its public methods wrapped.

        Parameters
        ----------
        str_name : str
            The class name.
        tuple_bases : tuple[type, ...]
            The base classes.
        dict_namespace : dict[str, object]
            The class body namespace.

        Returns
        -------
        TypeChecker
            The new class.
        """
        dict_wrapped = {
            str_attr: _wrap_attribute(str_attr=str_attr, obj_value=obj_value)
            for str_attr, obj_value in dict_namespace.items()
        }
        return super().__new__(mcs, str_name, tuple_bases, dict_wrapped)

    def __setattr__(  # noqa: PLR0917 - type.__setattr__ signature
        cls, str_name: str, obj_value: object
    ) -> None:
        """Wrap the ``__init__`` that ``@dataclass`` assigns after class creation.

        Parameters
        ----------
        str_name : str
            Attribute name.
        obj_value : object
            Attribute value.
        """
        if (
            str_name == "__init__"
            and "__dataclass_fields__" in cls.__dict__
            and isinstance(obj_value, FunctionType)
        ):
            _bind_field_modules(cls=cls, fn_init=obj_value)
            obj_value = _wrap_function(str_attr=str_name, obj_value=obj_value)
        super().__setattr__(str_name, obj_value)
