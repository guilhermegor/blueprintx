"""Metaclass that applies runtime type checking to every method in a class.

``staticmethod``, ``classmethod`` and ``property`` descriptors are preserved (the
underlying function is wrapped and re-wrapped in the same descriptor) so a checked
static method called via an instance no longer receives ``self`` as its first
argument. ``@dataclass`` assigns ``__init__`` after the class exists, so that assignment
is wrapped too.
"""

from __future__ import annotations

import builtins
import contextlib
import inspect
import re
import sys
from types import FunctionType
from typing import ForwardRef, NewType, get_origin, get_type_hints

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
        when it is a type alias or not a checkable callable.
    """
    if isinstance(attr_value, staticmethod):
        return staticmethod(create_type_checked_method(attr_value.__func__))
    if isinstance(attr_value, classmethod):
        return classmethod(create_type_checked_method(attr_value.__func__))
    if isinstance(attr_value, (property, NewType)) or get_origin(attr_value) is not None:
        return attr_value
    if callable(attr_value):
        return create_type_checked_method(attr_value)
    return attr_value


def _class_body(*, cls_owner: type) -> dict[str, object]:
    """Return what the class body of a dataclass defines besides its fields.

    Parameters
    ----------
    cls_owner : type
        The dataclass.

    Returns
    -------
    dict[str, object]
        Nested classes, aliases, methods and other class attributes by name.
    """
    return {
        str_name: value
        for str_name, value in vars(cls_owner).items()
        if str_name not in cls_owner.__dict__["__dataclass_fields__"]
    }


def _own_annotations(*, cls_owner: type) -> dict[str, object]:
    """Return the annotations the class body itself declares, without evaluating them.

    Python 3.14 evaluates annotations when they are read, and no longer keeps them in the
    class ``__dict__``. The ``FORWARDREF`` format gives a reference instead of raising for a
    name that exists only under ``TYPE_CHECKING``.

    Parameters
    ----------
    cls_owner : type
        The class.

    Returns
    -------
    dict[str, object]
        Annotation per name; inherited names are not included.
    """
    if sys.version_info >= (3, 14):
        return inspect.get_annotations(
            cls_owner,
            format=inspect.Format.FORWARDREF,  # type: ignore[attr-defined]
        )
    return cls_owner.__dict__.get("__annotations__", {})


def _read_annotation(*, cls_owner: type, str_field: str) -> object:
    """Return a field annotation with the class's own name dropped from dotted paths.

    ``Node.Kind`` written inside ``Node`` means ``Kind``, and ``Node`` is not bound yet. An
    inherited ``Kind`` keeps its prefix: the class body lacks it, and the module has ``Node``
    by the time a subclass needs it.
    ``Literal[...]`` is kept as written: its strings are values, not paths.

    Parameters
    ----------
    cls_owner : type
        The dataclass declaring the field.
    str_field : str
        Field name.

    Returns
    -------
    object
        The annotation, shortened when it is a string naming the class before one of its
        own class-body names.
    """
    annotation = _own_annotations(cls_owner=cls_owner)[str_field]
    annotation = getattr(annotation, "__forward_arg__", annotation)
    if not isinstance(annotation, str):
        return annotation
    return re.sub(
        rf"(Literal\[[^\]]*\])|(?<![\w.]){cls_owner.__name__}\.(?=(\w+))",
        lambda match: "" if match.group(2) in cls_owner.__dict__ else match.group(0),
        annotation,
    )


def _evaluate_field(
    *, cls_stub: type, str_field: str, str_module: str, dict_names: dict[str, object]
) -> object:
    """Evaluate a field annotation, standing a ``ForwardRef`` in for each missing name.

    The ``ForwardRef`` keeps the annotation's shape, so ``list[Later]`` stays a list of
    ``Later``. A dotted or subscripted missing name cannot be stood in for, and checking
    against a part of it would refuse right values, so the annotation is left unchecked.

    Parameters
    ----------
    cls_stub : type
        A class holding only this annotation.
    str_field : str
        Field name.
    str_module : str
        Module of the class that declares the field.
    dict_names : dict[str, object]
        Names the annotation may use.

    Returns
    -------
    object
        The evaluated annotation.
    """
    try:
        return get_type_hints(
            cls_stub,
            globalns=getattr(sys.modules.get(str_module), "__dict__", {}),
            localns=dict_names,
            include_extras=True,
        )[str_field]
    except NameError as err:
        str_missing = str(err.name)
        cls_ref = ForwardRef(str_missing, module=str_module)
        with contextlib.suppress(AttributeError, TypeError):
            return _evaluate_field(
                cls_stub=cls_stub,
                str_field=str_field,
                str_module=str_module,
                dict_names={**dict_names, str_missing: cls_ref},
            )
        return object


def _resolve_field(*, cls_owner: type, str_field: str) -> object:
    """Resolve a field annotation in the namespace of the class that declares it.

    A class, ``NewType`` or type alias of the class body wins over the module and the
    builtins, as in Python's own scoping. The rest of the class body loses to them, since a
    default or a method is never a type: in ``date: date | None = None`` the type is the
    imported ``date``.

    Parameters
    ----------
    cls_owner : type
        The dataclass declaring the field.
    str_field : str
        Field name.

    Returns
    -------
    object
        The resolved annotation; a name that does not exist yet stays a ``ForwardRef`` to
        the declaring module.
    """
    annotation = _read_annotation(cls_owner=cls_owner, str_field=str_field)
    module = sys.modules.get(cls_owner.__module__)
    dict_body = _class_body(cls_owner=cls_owner)
    return _evaluate_field(
        cls_stub=type("_Field", (), {"__annotations__": {str_field: annotation}}),
        str_field=str_field,
        str_module=cls_owner.__module__,
        dict_names={
            **dict_body,
            **vars(builtins),
            **getattr(module, "__dict__", {}),
            **{
                str_name: value
                for str_name, value in dict_body.items()
                if isinstance(value, (type, NewType)) or get_origin(value) is not None
            },
        },
    )


def _needs_binding(*, cls: type, cls_owner: type, str_field: str) -> bool:
    """Tell whether the module of ``cls`` would get a field's annotation wrong.

    True for a field inherited from another module, for one that names something the class
    body defines, and for one that Python 3.14 could only read as a ``ForwardRef``. Every
    other annotation is left as written, so a forward reference still resolves on use.

    Parameters
    ----------
    cls : type
        The dataclass being built.
    cls_owner : type
        The dataclass declaring the field.
    str_field : str
        Field name.

    Returns
    -------
    bool
        ``True`` when the annotation has to be resolved now.
    """
    str_annotation = str(_read_annotation(cls_owner=cls_owner, str_field=str_field))
    set_words = set(re.findall(r"(?<![\w.])\w+", str_annotation))
    is_unevaluated = hasattr(_own_annotations(cls_owner=cls_owner)[str_field], "__forward_arg__")
    return (
        is_unevaluated
        or cls_owner.__module__ != cls.__module__
        or not set_words.isdisjoint(_class_body(cls_owner=cls_owner))
    )


def _bind_field_modules(*, cls: type, fn_init: FunctionType) -> None:
    """Resolve, in a generated ``__init__``, the annotations its module would get wrong.

    ``@dataclass`` looks names up in the module of the class being built, where an inherited
    field's type can be missing or mean another class, and where nothing from a class body
    is visible. It assigns ``__init__`` only while the class has none, so a later
    replacement keeps its own annotations.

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
        for str_field in _own_annotations(cls_owner=base)
    }
    fn_init.__annotations__.update(
        {
            str_field: _resolve_field(cls_owner=cls_owner, str_field=str_field)
            for str_field, cls_owner in dict_owners.items()
            if str_field in fn_init.__annotations__
            and _needs_binding(cls=cls, cls_owner=cls_owner, str_field=str_field)
        }
    )
