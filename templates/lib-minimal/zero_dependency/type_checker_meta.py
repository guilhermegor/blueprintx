"""Standard-library metaclass that applies ``type_checker`` to a class's public methods."""

from __future__ import annotations

import builtins
import contextlib
import inspect
import re
import sys
from types import FunctionType
from typing import ForwardRef, NewType, get_origin, get_type_hints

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

    Dunders other than ``__init__``, nested classes, type aliases, properties and
    already-decorated functions come back unchanged.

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
        or isinstance(obj_value, (type, NewType))
        or get_origin(obj_value) is not None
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


@type_checker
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


@type_checker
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


@type_checker
def _evaluate_field(
    *, cls_stub: type, str_field: str, str_module: str, dict_names: dict[str, object]
) -> object:
    """Evaluate a field annotation, standing a ``ForwardRef`` in for each missing name.

    The ``ForwardRef`` keeps the annotation's shape, so ``list[Later]`` stays a list of
    ``Later``. A dotted or subscripted missing name cannot be stood in for, and checking
    against a part of it would refuse right values, so the annotation is left unchecked.
    From Python 3.14 the stand-in is ``object``: ``get_type_hints`` would resolve a
    ``ForwardRef`` in the subclass module.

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
        cls_ref = (
            object if sys.version_info >= (3, 14) else ForwardRef(str_missing, module=str_module)
        )
        with contextlib.suppress(AttributeError, TypeError):
            return _evaluate_field(
                cls_stub=cls_stub,
                str_field=str_field,
                str_module=str_module,
                dict_names={**dict_names, str_missing: cls_ref},
            )
        return object


@type_checker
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


@type_checker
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


@type_checker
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
