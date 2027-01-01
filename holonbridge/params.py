"""Parameter binding primitives.

This module is a security boundary. Every caller-supplied value that reaches
a SPARQL string passes through :func:`render_term`, which emits a complete,
escaped SPARQL term or raises. Nothing is ever pasted in raw.

Datatypes come from the registry's parameter declarations, never from the
Python type of the supplied value — so a query's behaviour does not depend
on how a caller happened to type an argument.

CHANGED 2026-09-23: :class:`Parameter` grew four optional fields --
``allowed_values``, ``min_inclusive``, ``max_inclusive``, ``pattern`` --
sourced from an author-supplied SHACL shape (``sh:in``, ``sh:minInclusive``,
``sh:maxInclusive``, ``sh:pattern``) rather than the flat hb:/hquery:
declarations, which have no room for them. See
``named_queries._parse_author_shape_params`` for where these get populated,
and :func:`shacl_shape_for_query`'s module comment below for why this
extension point exists. :func:`render_term` checks them when a ``param`` is
passed, additively -- after, never instead of, the existing datatype/lexical
checks every parameter has always gone through.

CHANGED 2026-12-31: a term is complete only where the query puts it on its own. For a
placeholder inside a quoted string (``'{{name}}'``) :func:`substitute_params` now escapes the
term for that string.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .sparql_kind import end_of_string, is_iri_start

XSD = "http://www.w3.org/2001/XMLSchema#"

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_IRI_UNSAFE = re.compile(r"[<>\"{}|\\^`\s]")
_VARNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: Datatype local names that mean "this parameter is an IRI, not a literal".
IRI_DATATYPES = frozenset({"anyURI", "IRI", "iri", "uri", "URI", "Resource"})

_LITERAL_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


class ParameterError(ValueError):
    """A supplied parameter cannot be rendered as the declared datatype, or
    fails a constraint declared on it (see the module docstring)."""


@dataclass(frozen=True)
class Parameter:
    """A parameter declaration as it appears in the registry.

    ``allowed_values``/``min_inclusive``/``max_inclusive``/``pattern`` are
    only ever populated from an author-supplied SHACL shape today (the flat
    hb:/hquery: declaration style has no predicates for them) -- they are
    ``None`` for every parameter loaded the original way, which is exactly
    the "additive, opt-in" behaviour intended: nothing currently registered
    changes until someone writes a shape for it.
    """

    name: str
    datatype: str | None = None
    description: str = ""
    required: bool = False
    default: str | None = None
    allowed_values: tuple[str, ...] | None = None
    min_inclusive: float | None = None
    max_inclusive: float | None = None
    pattern: str | None = None


# --- term rendering -----------------------------------------------------------


def _local_name(iri: str) -> str:
    cut = max(iri.rfind("/"), iri.rfind("#"))
    return iri[cut + 1 :] if cut >= 0 else iri


def _expand_datatype(datatype: str) -> str:
    if datatype.startswith("xsd:"):
        return f"{XSD}{datatype[4:]}"
    return datatype


def is_iri_datatype(datatype: str | None) -> bool:
    """Whether a declared datatype renders {{placeholder}} as <an IRI reference>.

    Public because more than parameter substitution needs this now: the SHACL
    reduction hook checks a rule's own scope_graph parameter the same way,
    to fail with a clear message rather than a Jena syntax error two layers
    downstream.
    """
    if not datatype:
        return False
    return _local_name(_expand_datatype(datatype)) in IRI_DATATYPES


def escape_literal(value: str) -> str:
    return "".join(_LITERAL_ESCAPES.get(ch, ch) for ch in value)


def render_term(
    value: Any, datatype: str | None = None, *, param: "Parameter | None" = None
) -> str:
    """Render one value as a complete SPARQL term.

    Raises :class:`ParameterError` rather than emitting anything it cannot
    vouch for. When ``param`` is supplied, additionally enforces whatever
    constraints it declares beyond lexical-form correctness -- see
    :func:`_check_declared_constraints`. Every existing call site that
    doesn't pass ``param`` behaves exactly as before; this is purely
    additive for call sites that opt in.
    """
    term = _render_term_core(value, datatype)
    if param is not None:
        _check_declared_constraints(value, param)
    return term


def _render_term_core(value: Any, datatype: str | None = None) -> str:
    if value is None:
        raise ParameterError("cannot render a null parameter value")

    text = str(value)

    if is_iri_datatype(datatype):
        if not _SCHEME.match(text):
            raise ParameterError(
                f"parameter declared as an IRI but {text!r} has no scheme"
            )
        if _IRI_UNSAFE.search(text):
            raise ParameterError(
                f"parameter declared as an IRI but {text!r} contains characters "
                "that cannot appear in an IRI reference"
            )
        return f"<{text}>"

    if isinstance(value, bool):
        return "true" if value else "false"

    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)

    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ParameterError(f"cannot render non-finite number {value!r}")
        return repr(value)

    if not datatype:
        return f'"{escape_literal(text)}"'

    expanded = _expand_datatype(datatype)
    _check_lexical_form(text, expanded)
    return f'"{escape_literal(text)}"^^<{expanded}>'


def _check_lexical_form(text: str, datatype: str) -> None:
    """Catch the lexical-form errors that produce silent wrong answers."""
    local = _local_name(datatype)

    if local in {"integer", "int", "long", "short", "nonNegativeInteger", "positiveInteger"}:
        if not re.fullmatch(r"[+-]?\d+", text):
            raise ParameterError(f"{text!r} is not a valid xsd:{local}")

    elif local in {"decimal", "double", "float"}:
        if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", text):
            raise ParameterError(f"{text!r} is not a valid xsd:{local}")

    elif local == "boolean":
        if text not in {"true", "false", "0", "1"}:
            raise ParameterError(f"{text!r} is not a valid xsd:boolean")

    elif local == "dateTime":
        # A dateTime without a timezone compares indeterminately against
        # timezone-qualified values within +/-14 hours, so a recent-window
        # filter silently returns nothing while a distant one works. Refuse
        # the value rather than guessing the caller meant UTC.
        if not re.fullmatch(
            r"-?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})", text
        ):
            raise ParameterError(
                f"{text!r} is not a valid xsd:dateTime with a timezone. "
                "Comparisons against timezone-qualified values are indeterminate "
                "without one — append 'Z' or an explicit offset."
            )

    elif local == "date":
        if not re.fullmatch(r"-?\d{4}-\d{2}-\d{2}(Z|[+-]\d{2}:\d{2})?", text):
            raise ParameterError(f"{text!r} is not a valid xsd:date")


def _check_declared_constraints(value: Any, param: "Parameter") -> None:
    """Constraints beyond lexical-form correctness: sh:in, sh:pattern,
    sh:minInclusive/sh:maxInclusive from an author-supplied SHACL shape
    (see named_queries._parse_author_shape_params). None of these exist on
    the flat, always-derived Parameter shape a query gets without one, so
    this is a no-op for every parameter loaded that way -- checked first,
    before doing any string work, since that is overwhelmingly the common
    case today.

    Runs after :func:`_render_term_core` has already vouched for ``value``
    as a well-formed term of the declared datatype; a constraint here is
    additive; it never substitutes for that check.
    """
    if (
        param.allowed_values is None
        and param.pattern is None
        and param.min_inclusive is None
        and param.max_inclusive is None
    ):
        return

    # Matches _render_term_core's own bool rendering (lowercase "true"/
    # "false"), not Python's str(True) -- an sh:in listing "true"/"false"
    # should mean the same thing render_term would actually emit.
    if value is True:
        text = "true"
    elif value is False:
        text = "false"
    else:
        text = str(value)

    if param.allowed_values is not None and text not in param.allowed_values:
        raise ParameterError(
            f"{param.name}: {text!r} is not one of the declared allowed values "
            f"{list(param.allowed_values)}"
        )

    if param.pattern is not None and not re.search(param.pattern, text):
        raise ParameterError(
            f"{param.name}: {text!r} does not match the declared pattern {param.pattern!r}"
        )

    if param.min_inclusive is not None or param.max_inclusive is not None:
        try:
            numeric = float(text)
        except ValueError as exc:
            raise ParameterError(
                f"{param.name}: {text!r} is not numeric, but declares a "
                "minInclusive/maxInclusive bound"
            ) from exc
        if param.min_inclusive is not None and numeric < param.min_inclusive:
            raise ParameterError(
                f"{param.name}: {numeric} is below the declared minimum "
                f"{param.min_inclusive}"
            )
        if param.max_inclusive is not None and numeric > param.max_inclusive:
            raise ParameterError(
                f"{param.name}: {numeric} is above the declared maximum "
                f"{param.max_inclusive}"
            )


# --- hb: placeholder substitution ---------------------------------------------


def _enclosing_quotes(sparql: str) -> dict[int, str]:
    """For each ``{{name}}`` that stands inside a string, its position and the string's
    quote character. One that stands on its own, as it should, is not in the answer."""
    found: dict[int, str] = {}
    i = 0
    while i < len(sparql):
        ch = sparql[i]
        if ch == "#":
            # Jena ends a comment at a carriage return too.
            ends = [end for end in (sparql.find("\n", i), sparql.find("\r", i)) if end != -1]
            i = min(ends, default=len(sparql))
        elif ch == "<" and is_iri_start(sparql, i):
            i = sparql.index(">", i) + 1
        elif ch in "\"'":
            delimiter = ch * 3 if sparql.startswith(ch * 3, i) else ch
            end = end_of_string(sparql, i + len(delimiter), delimiter)
            found.update((m.start(), ch) for m in _PLACEHOLDER.finditer(sparql, i, end))
            i = end
        else:
            i += 2 if ch == "\\" else 1  # a quote may be escaped in a prefixed name too
    return found


def _inside_string(name: str, term: str, quote: str) -> str:
    """``term`` for a placeholder that stands inside a string, so that it stays inside it.

    A value is rendered as a whole term, so a placeholder belongs outside quotes. Some stored
    updates write ``'{{name}}'`` all the same, and take the inner quotes off again with REPLACE,
    so a ``'`` in the value has to be escaped there. Inside ``"`` no string value can work."""
    if quote == "'":
        # There ``'`` is what needs the escape, and rdflib takes none for ``"``.
        swap = {"'": "\\'", '\\"': '"'}
        return re.sub(r"\\.|'", lambda m: swap.get(m[0], m[0]), term)
    if quote in term:
        raise ParameterError(
            f"{name}: the query puts {{{{{name}}}}} inside quotes. A value is rendered as a "
            "complete term, so write the placeholder bare"
        )
    return term


@dataclass
class Substitution:
    sparql: str
    substituted: list[str]
    missing: list[str]


def substitute_params(
    sparql: str,
    supplied: Mapping[str, Any],
    declared: Mapping[str, Parameter] | None = None,
) -> Substitution:
    """Replace ``{{name}}`` placeholders with rendered terms.

    Placeholders with no supplied value are left in place and reported in
    ``missing``. Leaving them untouched matters: a query with an unresolved
    placeholder fails to parse, which is the correct outcome. Blanking them
    would produce a syntactically valid query that means something else.
    """
    declared = declared or {}
    substituted: list[str] = []
    missing: list[str] = []
    enclosing = _enclosing_quotes(sparql)

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        param = declared.get(name)
        if name not in supplied or supplied[name] is None:
            default = param.default if param else None
            if default is None:
                missing.append(name)
                return match.group(0)
            value: Any = default
        else:
            value = supplied[name]

        datatype = param.datatype if param else None
        term = render_term(value, datatype, param=param)
        if match.start() in enclosing:
            term = _inside_string(name, term, enclosing[match.start()])
        substituted.append(name)
        return term

    return Substitution(
        sparql=_PLACEHOLDER.sub(replace, sparql),
        substituted=substituted,
        missing=sorted(set(missing)),
    )


def placeholders(sparql: str) -> list[str]:
    """Every distinct ``{{name}}`` in a query body, in order of appearance."""
    seen: list[str] = []
    for match in _PLACEHOLDER.finditer(sparql):
        if match.group(1) not in seen:
            seen.append(match.group(1))
    return seen


#: Namespace of the IRIs :func:`substitute_stand_ins` puts in IRI-typed
#: placeholders. Nothing in a store lives here, so a stand-in that turns up as
#: a graph reference can only mean a parameter supplies that graph's name.
STAND_IN_NS = "urn:holonbridge:registration-stand-in:"

# Tried in order for a non-IRI placeholder; the first that renders as the
# declared datatype is used. With no datatype every one renders as a plain
# string literal, exactly the shape a supplied value takes at run time.
_STAND_IN_CANDIDATES = ("0", "2000-01-01T00:00:00Z", "2000-01-01", "true")


@dataclass
class StandIns:
    sparql: str
    iris: frozenset[str]
    failed: list[str]


def substitute_stand_ins(
    sparql: str, declared: Mapping[str, Parameter] | None = None
) -> StandIns:
    """Replace every ``{{name}}`` with a stand-in term of its declared datatype.

    Registration has to read an update's graph references before any value
    exists, and a bare placeholder does not parse. Rendering each one as a
    term of the same shape :func:`substitute_params` will produce at run time
    gives the parser the query that will actually run, so the graphs it names
    are the graphs it will touch. IRI-typed placeholders get an IRI under
    :data:`STAND_IN_NS`, reported in ``iris`` so the caller can refuse a body
    whose graph name comes from a parameter: what that graph will be is not
    known until someone runs it. A placeholder whose datatype no stand-in can
    satisfy is left in place (so the body still fails to parse, closed) and
    reported in ``failed``.
    """
    declared = declared or {}
    iris: set[str] = set()
    failed: list[str] = []

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        param = declared.get(name)
        datatype = param.datatype if param else None
        if is_iri_datatype(datatype):
            iri = f"{STAND_IN_NS}{name}"
            iris.add(iri)
            return f"<{iri}>"
        for candidate in _STAND_IN_CANDIDATES:
            try:
                return _render_term_core(candidate, datatype)
            except ParameterError:
                continue
        failed.append(name)
        return match.group(0)

    return StandIns(
        sparql=_PLACEHOLDER.sub(replace, sparql),
        iris=frozenset(iris),
        failed=sorted(set(failed)),
    )


# --- hquery: VALUES binding ---------------------------------------------------


def values_clause(bindings: Iterable[tuple[str, str]]) -> str:
    """Build a ``VALUES`` clause from ``(variable, rendered term)`` pairs.

    SPARQL's grammar places ``ValuesClause`` after the whole query form —
    past ORDER BY and LIMIT — so this can be appended to a well-formed query
    without parsing it, and cannot corrupt one.
    """
    pairs = list(bindings)
    if not pairs:
        return ""

    for name, _ in pairs:
        if not _VARNAME.match(name):
            raise ParameterError(f"{name!r} is not a usable SPARQL variable name")

    if len(pairs) == 1:
        name, term = pairs[0]
        return f"VALUES ?{name} {{ {term} }}"

    names = " ".join(f"?{name}" for name, _ in pairs)
    terms = " ".join(term for _, term in pairs)
    return f"VALUES ({names}) {{ ({terms}) }}"


# --- SHACL parameter-shape rendering -------------------------------------------
#
# CHANGED 2026-08-28: added for named_query_schema (GET
# /named-query/{id}/schema). Derives a SHACL NodeShape from exactly the
# Parameter declarations apply_query_params already binds against -- one
# source of truth for "what does this query accept", not a second,
# hand-authored shape that can drift from the actual {{placeholder}}/VALUES
# bindings. If a query later needs constraints this flat declaration set
# cannot express (value ranges, sh:in enumerations, cross-parameter rules),
# the intended extension point is an author-supplied shapes block living
# alongside the query in the registry, preferred over the derived one when
# present -- not yet built; this module only does the derived half.
#
# CHANGED 2026-09-23: that extension point now exists --
# named_queries._parse_author_shape_params reads a hand-authored sh:NodeShape
# (sh:targetNode <query IRI>) using this exact sh:path convention, so an
# author extends what would otherwise be derived rather than inventing a
# second one. This function's own output below now also emits sh:in/
# sh:pattern/sh:minInclusive/sh:maxInclusive when a Parameter carries them
# (from either loading path), so GET .../schema stays accurate either way --
# still a pure, always-fresh view of whatever the query's real Parameter
# list is, never stored, never a second source of truth.

#: Namespace for the synthetic per-parameter sh:path used below. These are
#: not real predicates asserted on any data; they only need to be stable
#: and distinct per parameter name so a form-generating client can key off
#: them consistently across calls.
_PARAM_PATH_NS = "https://w3id.org/holonbridge/param/"


def shacl_shape_for_query(query_id: str, query_iri: str, params: list[Parameter]) -> str:
    """Render ``params`` as a ``sh:NodeShape`` in Turtle, targeting the
    query's own IRI.

    Each :class:`Parameter` becomes one ``sh:property``: ``sh:nodeKind
    sh:IRI`` for an IRI-typed parameter (same test as ``is_iri_datatype``
    everywhere else), ``sh:datatype`` for a literal-typed one, ``sh:minCount
    1`` when ``required`` is set, and ``sh:defaultValue``/``sh:description``
    when the registry declared them, plus ``sh:in``/``sh:pattern``/
    ``sh:minInclusive``/``sh:maxInclusive`` when present. Parameters are
    ordered by name for a stable, diffable output; ``sh:order`` on each
    property preserves that ordering for a client that wants to render a
    form in a fixed sequence.

    ``sh:in`` members are rendered here as plain string literals regardless
    of whether the parameter is IRI-typed -- adequate for a documentation/
    form-hint view (the only consumer today), but not a claim that the
    round-trip through :func:`named_queries._parse_author_shape_params`
    would reconstruct an IRI-typed enumeration byte-for-byte; an author
    writing a shape by hand for an IRI-typed sh:in should use real ``<IRI>``
    terms in it, which that loader reads correctly regardless of what this
    derived view chooses to print.
    """
    shape_iri = f"{query_iri}#ParameterShape"
    header = (
        f"<{shape_iri}>\n"
        "    a sh:NodeShape ;\n"
        f"    sh:targetNode <{query_iri}> ;\n"
        f'    sh:name "{escape_literal(query_id)} parameters"'
    )

    if not params:
        return (
            "@prefix sh: <http://www.w3.org/ns/shacl#> .\n\n"
            f"{header} .\n"
        )

    property_blocks: list[str] = []
    for order, param in enumerate(sorted(params, key=lambda p: p.name)):
        fields = [
            f"sh:path <{_PARAM_PATH_NS}{param.name}>",
            f'sh:name "{escape_literal(param.name)}"',
        ]
        if is_iri_datatype(param.datatype):
            fields.append("sh:nodeKind sh:IRI")
        elif param.datatype:
            fields.append(f"sh:datatype <{_expand_datatype(param.datatype)}>")
        fields.append(f"sh:minCount {1 if param.required else 0}")
        fields.append("sh:maxCount 1")
        if param.default is not None:
            fields.append(f'sh:defaultValue "{escape_literal(param.default)}"')
        if param.allowed_values:
            values_list = " ".join(
                f'"{escape_literal(v)}"' for v in param.allowed_values
            )
            fields.append(f"sh:in ( {values_list} )")
        if param.pattern:
            fields.append(f'sh:pattern "{escape_literal(param.pattern)}"')
        if param.min_inclusive is not None:
            fields.append(f"sh:minInclusive {param.min_inclusive!r}")
        if param.max_inclusive is not None:
            fields.append(f"sh:maxInclusive {param.max_inclusive!r}")
        if param.description:
            fields.append(f'sh:description "{escape_literal(param.description)}"')
        fields.append(f"sh:order {order}")

        body = " ;\n          ".join(fields)
        property_blocks.append(f"    sh:property [\n          {body}\n        ]")

    shape = header + " ;\n" + " ;\n".join(property_blocks) + " .\n"
    return "@prefix sh: <http://www.w3.org/ns/shacl#> .\n\n" + shape
