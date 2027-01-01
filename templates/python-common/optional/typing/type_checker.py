"""Metaclass that applies runtime type checking to every method in a class.

``staticmethod``, ``classmethod`` and ``property`` descriptors are preserved (the
underlying function is wrapped and re-wrapped in the same descriptor) so a checked
static method called via an instance no longer receives ``self`` as its first
argument. ``@dataclass`` assigns ``__init__`` after the class exists, so that assignment
is wrapped too.
"""

from __future__ import annotations

import builtins
import sys
from types import FunctionType
from typing import ForwardRef, get_type_hints

from chassis.typing.validate import (
    create_type_checked_method,
)


class TypeChecker(type):
    """Metaclass for automatic runtime type checking of all public methods.

    Apply as ``metaclass=TypeChecker`` to enforce annotated argument types on
    every call, including ``__init__``. Dunder methods (except ``__init__``) are
    left untouched to avoid interfering with Python internals.

    Examples
    --------
    >>> class Calculator(metaclass=TypeChecker):
    ...     def add(self, x: int, y: int) -> int:
    ...         return x + y
    >>> Calculator().add(1, "two")  # raises TypeError
    """

    def __new__(  # complexity-ok: metaclass machinery  # noqa: PLR0917 -- type.__new__ signature
        cls: type[TypeChecker],
        str_name: str,
        tuple_bases: tuple[type, ...],
        dict_attrs: dict[str, object],
    ) -> TypeChecker:
        """Wrap public methods with type checking before the class is created.

        Parameters
        ----------
        cls : type[TypeChecker]
            The metaclass.
        str_name : str
            Name of the class being created.
        tuple_bases : tuple[type, ...]
            Base classes.
        dict_attrs : dict[str, object]
            Class namespace dictionary.

        Returns
        -------
        TypeChecker
            New class with type-checked methods.
        """
        for str_attr, attr_value in dict_attrs.items():
            if str_attr.startswith("__"):
                continue
            dict_attrs[str_attr] = _wrap_attribute(attr_value)
        if "__init__" in dict_attrs:
            dict_attrs["__init__"] = _wrap_attribute(dict_attrs["__init__"])
        return super().__new__(cls, str_name, tuple_bases, dict_attrs)

    def __setattr__(  # complexity-ok: metaclass machinery  # noqa: PLR0917 -- type signature
        cls: TypeChecker, str_name: str, attr_value: object
    ) -> None:
        """Wrap the ``__init__`` that ``@dataclass`` assigns after class creation.

        Parameters
        ----------
        cls : TypeChecker
            The class being assigned to.
        str_name : str
            Attribute name.
        attr_value : object
            Attribute value.
        """
        if (
            str_name == "__init__"
            and "__dataclass_fields__" in cls.__dict__
            and isinstance(attr_value, FunctionType)
        ):
            _bind_field_modules(cls=cls, fn_init=attr_value)
            attr_value = _wrap_attribute(attr_value)
        super().__setattr__(str_name, attr_value)


def _wrap_attribute(attr_value: object) -> object:  # complexity-ok: metaclass machinery
    """Wrap a class attribute with type checking, preserving its descriptor.

    Parameters
    ----------
    attr_value : object
        The class-body attribute (function, staticmethod, classmethod, property,
        or a non-callable).

    Returns
    -------
    object
        The wrapped attribute (descriptor preserved), or the attribute unchanged
        when it is not a checkable callable.
    """
    if isinstance(attr_value, staticmethod):
        return staticmethod(create_type_checked_method(attr_value.__func__))
    if isinstance(attr_value, classmethod):
        return classmethod(create_type_checked_method(attr_value.__func__))
    if isinstance(attr_value, property):
        return attr_value
    if callable(attr_value):
        return create_type_checked_method(attr_value)
    return attr_value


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
        The resolved annotation; when a name exists only under ``TYPE_CHECKING``, a
        ``ForwardRef`` to it in the declaring module, which fails on construction.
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
    except NameError as err:
        return ForwardRef(str(err.name), module=cls_owner.__module__)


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
