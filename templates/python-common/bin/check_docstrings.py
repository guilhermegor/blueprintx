"""Check NumPy docstrings against signatures (params, returns, raises).

Verifies, for every function in the ``src``, ``bin`` and ``tests`` packages, that
the docstring's documented parameter types and return type match the annotations,
and that the ``Raises`` section agrees with the exceptions actually raised. Type
mismatches are hard errors (exit 1).

In ``src/`` and ``bin/`` the required sections are hard errors too (blueprintx#1406):
no docstring; no ``Parameters`` section when there are arguments besides
``self``/``cls``; no ``Returns`` section when the return annotation is not ``None``;
no ``Yields`` section on a generator. A section counts only with its underline and some
text; a parameter left out of a filled section stays a warning. Private functions are
included. Exempt: dunders other than ``__init__``, ``@overload`` stubs, functions nested
inside another function, ``@property`` (``Returns`` only), its setter (``Parameters``
only), ``-> None``/``NoReturn`` and a missing return annotation. ``tests/`` stays soft,
since test functions take fixture arguments.
"""

import ast
from collections.abc import Iterator
import pathlib
import re
import sys
from typing import Any


_SECTION_RE = re.compile(
    r"^(Args|Arguments|Parameters|Returns|Yields|Notes|Examples"
    r"|Attributes|See Also|References|Raises)(:)?$",
    re.IGNORECASE,
)

_NON_RAISES_SECTIONS_RE = re.compile(
    r"^(Args|Arguments|Parameters|Returns|Yields|Notes|Examples"
    r"|Attributes|See Also|References)(:)?$",
    re.IGNORECASE,
)

_PARAM_DEF_RE = re.compile(r"^\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:\s*\S")


def _param_names(line: str) -> list:
    """Return the parameter names declared on a NumPy param-definition line.

    Recognises both ``name : type`` and the combined ``name1, name2 : type``
    form. Prose and non-definition lines yield an empty list.

    Parameters
    ----------
    line : str
        A single docstring line.

    Returns
    -------
    list
        Declared parameter names (empty when the line is not a definition).
    """
    match = _PARAM_DEF_RE.match(line)
    if not match:
        return []
    return [name.strip() for name in match.group(1).split(",")]


_FILLER_TOKENS = {"or", "of", "optional", "...", "ellipsis"}

_TOKEN_EQUIVALENCES = {
    "sequence": "list",
    "mapping": "dict",
    "ndarray": "ndarray",
    "np": "",
    "numpy": "",
}


def _canonical_type_tokens(text: str) -> list:
    """Reduce a type hint or docstring type to a sorted multiset of tokens.

    Both sides are lower-cased; punctuation that only structures a generic
    (``| , [ ] ( ) { }``) is treated as a separator; filler words (``or``,
    ``of``, ``optional``, ``...``) are dropped; module qualifiers are stripped to
    the last dotted component (``pathlib.path`` -> ``path``); and container
    synonyms are collapsed (``sequence`` -> ``list``).

    The bracketed wrapper ``Optional[X]`` is special-cased to contribute a
    ``none`` token (so it matches the prose ``X or None`` and the PEP 604
    ``X | None``). The bare word ``optional`` — the NumPy "this parameter has a
    default" marker in ``str, optional`` — stays a dropped filler word, since it
    carries no type identity there.

    Parameters
    ----------
    text : str
        A type annotation string (from ``ast.unparse``) or a docstring type.

    Returns
    -------
    list
        Sorted token multiset suitable for equality comparison.
    """
    text = str(text).replace("typing.", "").lower()
    bool_optional_wrapper = re.search(r"\boptional\s*\[", text) is not None
    for str_sep in ("|", ",", "[", "]", "(", ")", "{", "}", ":"):
        text = text.replace(str_sep, " ")
    list_tokens = []
    if bool_optional_wrapper:
        list_tokens.append("none")
    for str_raw in text.split():
        if str_raw in _FILLER_TOKENS:
            continue
        str_tok = str_raw.split(".")[-1]
        str_tok = _TOKEN_EQUIVALENCES.get(str_tok, str_tok)
        if str_tok:
            list_tokens.append(str_tok)
    return sorted(list_tokens)


def compare_types(hint: object, *, doc: str) -> bool:
    """Check if a type hint matches a docstring type description.

    Comparison is NumPy-docstring aware: ``Path | None`` matches
    ``pathlib.Path or None``, ``list[dict]`` matches ``list of dict``, and
    ``str, optional`` matches ``str`` — by reducing both sides to a canonical
    token multiset (see :func:`_canonical_type_tokens`).

    Parameters
    ----------
    hint : object
        Parsed type annotation (already a string from ``ast.unparse``).
    doc : str
        Type string from the docstring.

    Returns
    -------
    bool
        True if types are considered equivalent.
    """
    if hint is Any or doc.lower().strip() == "any":
        return True
    set_hint = set(_canonical_type_tokens(hint))
    set_doc = set(_canonical_type_tokens(doc))
    if not set_doc:
        return False
    return set_doc <= set_hint


def parse_raises_section(docstring: str) -> dict[str, str]:
    """Parse the Raises section of a NumPy-style docstring.

    Parameters
    ----------
    docstring : str
        Full docstring text.

    Returns
    -------
    dict[str, str]
        Mapping of exception name to description.
    """
    dict_raises: dict[str, str] = {}
    for str_line in _raises_section_lines(docstring):
        tuple_entry = _parse_raises_entry(str_line)
        if tuple_entry is not None:
            dict_raises[tuple_entry[0]] = tuple_entry[1]
    return dict_raises


def _raises_section_lines(docstring: str) -> list[str]:
    """Return the non-blank lines that sit inside the docstring's ``Raises`` section.

    A small state machine over the lines: it opens on the ``Raises`` heading and closes on
    the next section heading. Blank lines inside are skipped rather than ending the section.

    Parameters
    ----------
    docstring : str
        The docstring to scan; may be empty.

    Returns
    -------
    list of str
        The stripped content lines of the section, in order.
    """
    if not docstring:
        return []
    list_section: list[str] = []
    bool_in_raises = False
    for str_raw in docstring.splitlines():
        str_line = str_raw.strip()
        if re.match(r"^(Raises|Raises:)$", str_line, re.IGNORECASE):
            bool_in_raises = True
            continue
        if not bool_in_raises or not str_line:
            continue
        if _NON_RAISES_SECTIONS_RE.match(str_line):
            break
        list_section.append(str_line)
    return list_section


def _parse_raises_entry(str_line: str) -> tuple[str, str] | None:
    """Parse one ``Raises`` line into ``(exception, description)``, or ``None`` if it is neither.

    Both NumPy forms are accepted: ``ValueError : reason`` and a bare ``ValueError`` on its
    own line, whose description is the (indented) prose that follows and is not read here.

    Parameters
    ----------
    str_line : str
        One stripped line from the section.

    Returns
    -------
    tuple of (str, str) or None
        The exception name and its inline description, or ``None`` for a continuation line.
    """
    cls_match = re.match(r"^([\w.]+)\s*:\s*(.*)", str_line)
    if cls_match is not None:
        str_exc, str_desc = cls_match.groups()
        return str_exc.strip(), str_desc.strip()
    cls_name_only = re.match(r"^([\w.]+)$", str_line)
    return (cls_name_only.group(1), "") if cls_name_only is not None else None


def get_actual_raises(node: ast.AST) -> set[str]:
    """Collect all exception names raised within an AST node.

    Parameters
    ----------
    node : ast.AST
        AST node representing a function definition.

    Returns
    -------
    set[str]
        Set of exception class names raised.
    """
    raises: set[str] = set()
    for n in ast.walk(node):
        if not isinstance(n, ast.Raise) or n.exc is None:
            continue
        if isinstance(n.exc, ast.Name):
            raises.add(n.exc.id)
        elif isinstance(n.exc, ast.Call) and isinstance(n.exc.func, ast.Name):
            raises.add(n.exc.func.id)
        elif isinstance(n.exc, ast.Attribute):
            raises.add(n.exc.attr)
        elif isinstance(n.exc, ast.Call) and hasattr(n.exc.func, "id"):
            raises.add(n.exc.func.id)
    return raises


def normalize_exception_name(name: str) -> str:
    """Strip module prefix from a qualified exception name.

    Parameters
    ----------
    name : str
        Possibly qualified exception name (e.g., ``builtins.ValueError``).

    Returns
    -------
    str
        Unqualified exception name.
    """
    return name.rsplit(".", 1)[-1]


def _is_checkable(node: ast.AST) -> bool:
    """Return whether a function node should be checked at all.

    Skips ``__init__`` (NumPy documents constructor params in the class
    docstring) and functions with neither a return annotation nor ``@property``.

    Parameters
    ----------
    node : ast.AST
        A function-definition node.

    Returns
    -------
    bool
        True when the node is in scope for the consistency checks.
    """
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    if node.name == "__init__":
        return False
    is_property = any(isinstance(d, ast.Name) and d.id == "property" for d in node.decorator_list)
    return node.returns is not None or is_property


def _extract_documented_return(doc_lines: list) -> str | None:
    """Return the documented return type from a NumPy ``Returns`` section.

    Parameters
    ----------
    doc_lines : list
        The docstring split into right-stripped lines.

    Returns
    -------
    str or None
        The joined type text, or ``None`` when no ``Returns`` body is present.
    """
    for i, line in enumerate(doc_lines):
        if line.strip().lower() != "returns":
            continue
        j = i + 1
        while j < len(doc_lines) and set(doc_lines[j].strip()) <= {"-", " "}:
            j += 1
        while j < len(doc_lines):
            candidate = doc_lines[j].strip()
            if candidate:
                type_lines = [candidate]
                base_indent = len(doc_lines[j]) - len(doc_lines[j].lstrip())
                k = j + 1
                while k < len(doc_lines):
                    nxt_strip = doc_lines[k].strip()
                    nxt_indent = len(doc_lines[k]) - len(doc_lines[k].lstrip())
                    if not nxt_strip or nxt_indent > base_indent or _SECTION_RE.match(nxt_strip):
                        break
                    type_lines.append(nxt_strip)
                    k += 1
                return " ".join(type_lines)
            j += 1
        return None
    return None


def _check_return_type(node: ast.AST, *, docstring: str, filepath: str) -> tuple:
    """Check the documented return type against the annotation.

    Parameters
    ----------
    node : ast.AST
        Function node (must have a return annotation).
    docstring : str
        The function docstring.
    filepath : str
        Source file (for messages).

    Returns
    -------
    tuple
        ``(errors, warnings)`` counts.
    """
    doc_lines = [ln.rstrip() for ln in docstring.split("\n")]
    if not any(line.strip().lower() == "returns" for line in doc_lines):
        return 0, 0
    returns = ast.unparse(node.returns)
    doc_type = _extract_documented_return(doc_lines)
    if doc_type is None:
        print(
            f"⚠️  Return type documented but no type found in"
            f" {node.name}() at line {node.lineno} ({filepath})"
        )
        return 0, 1
    if not compare_types(returns, doc=doc_type):
        print(f"❌ Return type mismatch in {node.name}() at line {node.lineno} ({filepath}):")
        print(f"   Type hint: {returns}")
        print(f"   Docstring: {doc_type}")
        return 1, 0
    return 0, 0


def _documented_param_type(arg_name: str, *, param_lines: list) -> str | None:
    """Return the documented type for a parameter, or ``None`` if undocumented.

    Recognises the combined NumPy form (``a, b : type``) and joins multi-line
    type continuations.

    Parameters
    ----------
    arg_name : str
        The parameter name to find.
    param_lines : list
        The docstring split into lines.

    Returns
    -------
    str or None
        The documented type text, or ``None`` when the parameter is absent.
    """
    for li, line in enumerate(param_lines):
        if arg_name not in _param_names(line):
            continue
        type_part = line.split(":", 1)[1].strip()
        line_indent = len(line) - len(line.lstrip())
        k = li + 1
        while k < len(param_lines):
            nxt = param_lines[k]
            nxt_strip = nxt.strip()
            nxt_indent = len(nxt) - len(nxt.lstrip())
            if not nxt_strip or nxt_indent > line_indent:
                break
            if _param_names(nxt) or _SECTION_RE.match(nxt_strip):
                break
            type_part += " " + nxt_strip
            k += 1
        return type_part
    return None


def _check_parameters(node: ast.AST, *, docstring: str, filepath: str) -> tuple:
    """Check each annotated parameter's documented type against its annotation.

    Parameters
    ----------
    node : ast.AST
        Function node.
    docstring : str
        The function docstring.
    filepath : str
        Source file (for messages).

    Returns
    -------
    tuple
        ``(errors, warnings)`` counts.
    """
    errors = 0
    warnings = 0
    param_lines = docstring.split("\n")
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        if arg.arg == "self" or not arg.annotation:
            continue
        hint = ast.unparse(arg.annotation)
        doc_type = _documented_param_type(arg.arg, param_lines=param_lines)
        if doc_type is None:
            print(
                f"⚠️  Missing docstring for parameter {arg.arg}"
                f" in {node.name}() at line {node.lineno} ({filepath})"
            )
            warnings += 1
            continue
        if not compare_types(hint, doc=doc_type):
            print(
                f"❌ Parameter type mismatch in {node.name}({arg.arg})"
                f" at line {node.lineno} ({filepath}):"
            )
            print(f"   Type hint: {hint}")
            print(f"   Docstring: {doc_type}")
            errors += 1
    return errors, warnings


def _check_raises(node: ast.AST, *, docstring: str, filepath: str) -> int:
    """Compare the documented Raises section against exceptions actually raised.

    Convention enforced: a ``Raises`` section documents **only** exceptions the
    function raises directly (a literal ``raise`` in its own body) — never
    exceptions merely propagated from a callee or a library. Both directions are
    therefore strict: documenting a propagated exception ("documented but not
    raised") and leaving a direct raise undocumented ("raised but not documented")
    are both flagged. This keeps the check deterministic.

    Parameters
    ----------
    node : ast.AST
        Function node.
    docstring : str
        The function docstring.
    filepath : str
        Source file (for messages).

    Returns
    -------
    int
        Number of warnings (raises drift is never a hard error).
    """
    doc_exceptions = {normalize_exception_name(e) for e in parse_raises_section(docstring)}
    actual_exceptions = {normalize_exception_name(e) for e in get_actual_raises(node)}
    warnings = 0
    for exc in doc_exceptions - actual_exceptions:
        print(
            f"⚠️  Documented but not raised exception {exc}"
            f" in {node.name}() at line {node.lineno} ({filepath})"
        )
        warnings += 1
    for exc in actual_exceptions - doc_exceptions:
        print(
            f"⚠️  Raised but not documented exception {exc}"
            f" in {node.name}() at line {node.lineno} ({filepath})"
        )
        warnings += 1
    return warnings


_FUNC_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)

_NO_VALUE_RETURNS = {"None", "NoReturn", "Never"}

_ACCESSORS = {"setter", "getter", "deleter"}
_ATTRIBUTE_DECORATORS = {"property", "cached_property", *_ACCESSORS}


def _nested_function_ids(tree: ast.AST) -> set[int]:
    """Return the ids of functions defined inside another function.

    Parameters
    ----------
    tree : ast.AST
        The parsed module.

    Returns
    -------
    set[int]
        ``id()`` of every function node that has a function among its ancestors.
    """
    set_ids: set[int] = set()
    for outer in ast.walk(tree):
        if not isinstance(outer, _FUNC_TYPES):
            continue
        for inner in ast.walk(outer):
            if inner is not outer and isinstance(inner, _FUNC_TYPES):
                set_ids.add(id(inner))
    return set_ids


def _is_generator(node: ast.AST) -> bool:
    """Return whether the function's own body yields (nested functions do not count).

    Parameters
    ----------
    node : ast.AST
        A function-definition node.

    Returns
    -------
    bool
        True when a ``yield`` or ``yield from`` belongs to this function itself.
    """
    list_stack = list(node.body)
    while list_stack:
        cur = list_stack.pop()
        if isinstance(cur, ast.Yield | ast.YieldFrom):
            return True
        if isinstance(cur, (*_FUNC_TYPES, ast.Lambda, ast.ClassDef)):
            continue
        list_stack.extend(ast.iter_child_nodes(cur))
    return False


def _decorator_names(node: ast.AST) -> set[str]:
    """Return the last dotted component of each decorator name on a function.

    Parameters
    ----------
    node : ast.AST
        A function-definition node.

    Returns
    -------
    set[str]
        Decorator names, e.g. ``{"overload", "setter"}``. A bare ``setter``, ``getter`` or
        ``deleter`` is left out, since an accessor is always reached through its property.
    """
    set_names: set[str] = set()
    for deco in node.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        str_name = getattr(target, "attr", getattr(target, "id", ""))
        if str_name not in _ACCESSORS or isinstance(target, ast.Attribute):
            set_names.add(str_name)
    return set_names


def _has_section(docstring: str, *, name: str) -> bool:
    """Return whether the docstring has a filled NumPy section of that name.

    Parameters
    ----------
    docstring : str
        The cleaned docstring.
    name : str
        Section name, e.g. ``Parameters``.

    Returns
    -------
    bool
        True when the heading (case-insensitive) is underlined and followed by text that is
        not the next heading.
    """
    str_heading = rf"^[ \t]*{name}[ \t]*\n[ \t]*-{{3,}}[ \t]*\n(?:[ \t]*\n)*"
    str_text = r"(?![^\n]+\n[ \t]*-{3,}[ \t]*$)[ \t]*\S"
    return re.search(str_heading + str_text, docstring, re.IGNORECASE | re.MULTILINE) is not None


def _typing_modules(tree: ast.Module) -> set[str]:
    """Return every name the module imports ``typing`` or ``typing_extensions`` under.

    Order is ignored: an annotation was evaluated where it stands, not after later rebindings.

    Parameters
    ----------
    tree : ast.Module
        The parsed module.

    Returns
    -------
    set[str]
        E.g. ``{"typing", "t"}``.
    """
    return {
        str_bound
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for str_bound, str_origin in _bindings(node)
        if str_origin in {"typing", "typing_extensions"}
    }


def _returns_value(node: ast.AST, *, modules: set[str]) -> bool:
    """Return whether the return annotation promises a value.

    Parameters
    ----------
    node : ast.AST
        A function-definition node.
    modules : set[str]
        Output of :func:`_typing_modules`.

    Returns
    -------
    bool
        False without an annotation and for ``None``/``NoReturn``/``Never``, quoted or not.
    """
    if node.returns is None:
        return False
    str_annotation = ast.unparse(node.returns).strip("'\"")
    str_prefix, _, str_name = str_annotation.rpartition(".")
    if str_prefix and str_prefix not in modules:
        return True
    return str_name not in _NO_VALUE_RETURNS


def _required_sections(node: ast.AST, *, modules: set[str]) -> list[str]:
    """Return the section names the function's signature obliges it to document.

    Parameters
    ----------
    node : ast.AST
        A function-definition node.
    modules : set[str]
        Output of :func:`_typing_modules`.

    Returns
    -------
    list[str]
        Any of ``Parameters``, ``Returns`` or ``Yields``, in that order. A generator
        needs ``Yields`` instead of ``Returns``; a property needs no ``Returns`` and its
        setter no ``Parameters``, since the getter documents the value.
    """
    args = node.args
    list_args = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    list_real = [a for a in list_args if a is not None and a.arg not in {"self", "cls"}]
    set_decorators = _decorator_names(node)
    list_required = ["Parameters"] if list_real and "setter" not in set_decorators else []
    if _is_generator(node):
        return [*list_required, "Yields"]
    if _returns_value(node, modules=modules) and not set_decorators & _ATTRIBUTE_DECORATORS:
        list_required.append("Returns")
    return list_required


def _check_required(
    node: ast.AST, *, docstring: str | None, filepath: str, modules: set[str]
) -> int:
    """Count the hard errors for a missing docstring or required section.

    Parameters
    ----------
    node : ast.AST
        A function-definition node that is in scope for the strict rules.
    docstring : str or None
        The function's cleaned docstring, ``None`` when it has none.
    filepath : str
        Source file (for messages).
    modules : set[str]
        Output of :func:`_typing_modules`.

    Returns
    -------
    int
        Number of hard errors reported.
    """
    if not docstring:
        print(f"❌ Missing docstring in {node.name}() at line {node.lineno} ({filepath})")
        return 1
    errors = 0
    for str_name in _required_sections(node, modules=modules):
        if not _has_section(docstring, name=str_name):
            print(
                f"❌ Missing or empty {str_name} section in {node.name}()"
                f" at line {node.lineno} ({filepath})"
            )
            errors += 1
    return errors


def _bindings(node: ast.AST) -> list[tuple[str, str]]:
    """Return the names a statement binds, each with the dotted origin of an import.

    Parameters
    ----------
    node : ast.AST
        Any AST node.

    Returns
    -------
    list[tuple[str, str]]
        ``(bound name, origin)``; the origin is empty for anything but an import, and starts
        with a dot for a relative one.
    """
    if isinstance(node, ast.ImportFrom):
        str_module = "." * node.level + (node.module or "")
        return [(a.asname or a.name, f"{str_module}.{a.name}") for a in node.names]
    if isinstance(node, ast.Import):
        return [(a.asname or a.name.split(".")[0], a.name) for a in node.names]
    if isinstance(node, (*_FUNC_TYPES, ast.ClassDef)):
        return [(node.name, "")]
    if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
        list_targets = getattr(node, "targets", None) or [node.target]
        return [
            (n.id, "")
            for t in list_targets
            for n in ast.walk(t)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        ]
    return []


def _module_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Yield a node and its descendants that run in the module's own scope.

    Parameters
    ----------
    node : ast.AST
        A module-level statement.

    Yields
    ------
    ast.AST
        The node and everything under it, without entering a function or class body.
    """
    yield node
    if isinstance(node, (*_FUNC_TYPES, ast.ClassDef)):
        return
    for child in ast.iter_child_nodes(node):
        yield from _module_nodes(child)


def _bound_spellings(list_statements: list[ast.stmt]) -> set[str]:
    """Return every spelling that some module statements could rebind.

    Parameters
    ----------
    list_statements : list[ast.stmt]
        Module-scope statements.

    Returns
    -------
    set[str]
        ``name`` and ``name.overload`` for each name bound in them.
    """
    return {
        str_spelling
        for statement in list_statements
        for node in _module_nodes(statement)
        for str_bound, _ in _bindings(node)
        for str_spelling in (str_bound, f"{str_bound}.overload")
    }


def _spellings_after_if(statement: ast.If, *, set_before: set[str]) -> set[str]:
    """Return the ``overload`` spellings that hold after an ``if``, whichever branch runs.

    Parameters
    ----------
    statement : ast.If
        A module-scope ``if``.
    set_before : set[str]
        The spellings that hold before it.

    Returns
    -------
    set[str]
        Those either branch leaves. A branch that binds a name to something else takes it
        away, whatever the other branch does.
    """
    set_kept: set[str] = set()
    set_lost: set[str] = set()
    for list_branch in (statement.body, statement.orelse):
        set_branch = _spellings_after(list_branch, set_before=set_before)
        set_kept |= set_branch
        set_lost |= _bound_spellings(list_branch) - set_branch
    return set_kept - set_lost


def _spellings_after(list_statements: list[ast.stmt], *, set_before: set[str]) -> set[str]:
    """Return the ``overload`` spellings that hold after running some module statements.

    Parameters
    ----------
    list_statements : list[ast.stmt]
        Module-scope statements, in order.
    set_before : set[str]
        The spellings that hold before them.

    Returns
    -------
    set[str]
        The spellings that hold after them.
    """
    set_modules = {"typing", "typing_extensions"}
    set_overloads = {f"{str_module}.overload" for str_module in set_modules}
    set_names = set(set_before)
    for statement in list_statements:
        if isinstance(statement, ast.If):
            set_names = _spellings_after_if(statement, set_before=set_names)
            continue
        for str_bound, _ in _bindings(statement):
            set_names -= {str_bound, f"{str_bound}.overload"}
        for node in _module_nodes(statement):
            for str_bound, str_origin in _bindings(node):
                if str_origin in set_overloads:
                    set_names.add(str_bound)
                elif str_origin in set_modules:
                    set_names.add(f"{str_bound}.overload")
    return set_names


def _overload_spellings(tree: ast.Module) -> set[str]:
    """Return how the module spells ``typing.overload``.

    The statements of the module body are read in order, so a later one that binds the name
    again takes the exemption away and a later import gives it back. An import inside an
    ``if`` or ``try`` counts, one inside a function or class body does not.

    Parameters
    ----------
    tree : ast.Module
        The parsed module.

    Returns
    -------
    set[str]
        E.g. ``{"overload", "t.overload"}``; empty when the module does not import it or the
        last statement that binds the name is not that import.
    """
    return _spellings_after(tree.body, set_before=set())


def _strict_applies(node: ast.AST, *, nested: set[int], overloads: set[str]) -> bool:
    """Return whether the strict required-section rules apply to a node.

    Parameters
    ----------
    node : ast.AST
        Any AST node.
    nested : set[int]
        Output of :func:`_nested_function_ids`.
    overloads : set[str]
        Output of :func:`_overload_spellings`.

    Returns
    -------
    bool
        False for non-functions, nested functions, ``@overload`` stubs and dunders
        other than ``__init__``.
    """
    if not isinstance(node, _FUNC_TYPES) or id(node) in nested:
        return False
    if any(ast.unparse(deco) in overloads for deco in node.decorator_list):
        return False
    is_dunder = node.name.startswith("__") and node.name.endswith("__")
    return not is_dunder or node.name == "__init__"


def check_file(filepath: str, *, strict: bool = False) -> int:
    """Check type, raises and (when strict) required-section rules for a Python file.

    Parameters
    ----------
    filepath : str
        Path to the Python source file.
    strict : bool, optional
        When True, a missing docstring or missing ``Parameters``/``Returns``/``Yields``
        section is a hard error. Used for ``src/`` and ``bin/``; ``tests/`` stays False.

    Returns
    -------
    int
        Number of hard errors found (type mismatches, plus missing docstrings and
        sections when ``strict``). Soft style warnings (missing docstrings outside
        strict mode, undocumented fixture params, exception-doc drift) are printed
        but do not count toward the failing total.
    """
    errors = 0
    warnings = 0
    with open(filepath, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=filepath)
    set_nested = _nested_function_ids(tree)
    set_overloads = _overload_spellings(tree)
    set_modules = _typing_modules(tree)
    for node in ast.walk(tree):
        bool_required = strict and _strict_applies(
            node, nested=set_nested, overloads=set_overloads
        )
        if bool_required:
            errors += _check_required(
                node,
                docstring=ast.get_docstring(node),
                filepath=filepath,
                modules=set_modules,
            )
        if not _is_checkable(node):
            continue
        docstring = ast.get_docstring(node)
        if not docstring:
            if not bool_required:
                print(f"⚠️  Missing docstring in {node.name}() at line {node.lineno} ({filepath})")
                warnings += 1
            continue
        if node.returns is not None:
            ret_errors, ret_warnings = _check_return_type(
                node, docstring=docstring, filepath=filepath
            )
            errors += ret_errors
            warnings += ret_warnings
        param_errors, param_warnings = _check_parameters(
            node, docstring=docstring, filepath=filepath
        )
        errors += param_errors
        warnings += param_warnings
        warnings += _check_raises(node, docstring=docstring, filepath=filepath)
    if warnings:
        print(f"   ({warnings} warning(s) in {filepath} — not counted as errors)")
    return errors


if __name__ == "__main__":
    for cls_stream in (sys.stdout, sys.stderr):
        if hasattr(cls_stream, "reconfigure"):
            cls_stream.reconfigure(encoding="utf-8", errors="replace")

    src_targets = list(pathlib.Path("src").rglob("*.py"))
    if not src_targets:
        print("❌ no Python files found under src/ — refusing to report success.")
        sys.exit(1)
    strict_targets = src_targets + list(pathlib.Path("bin").rglob("*.py"))
    soft_targets = list(pathlib.Path("tests").rglob("*.py"))
    targets = strict_targets + soft_targets

    total_errors = sum(check_file(str(p), strict=True) for p in strict_targets)
    total_errors += sum(check_file(str(p)) for p in soft_targets)
    if total_errors == 0:
        print(f"✅ docstring consistency OK ({len(targets)} file(s) checked)")
    sys.exit(1 if total_errors > 0 else 0)
