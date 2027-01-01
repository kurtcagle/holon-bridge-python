"""Which predicates did a write touch?

A state trigger may declare ``watchedPredicate``s, and the post-write hook uses
the answer here to skip triggers that cannot be affected by the write. That is
only an optimisation, so the rule for every function here is: **answer only
when sure, otherwise say ``None``**. ``None`` means "could not tell" and the
hook then evaluates every trigger. An answer that is too small would silently
miss a firing; an answer that is too large (or absent) only costs a query.

Both functions therefore return ``None`` for anything they cannot account for
completely: RDF 1.2 syntax rdflib cannot read, text that fails to parse, a
predicate that is a variable or a property path, and whole-graph operations
(CLEAR, DROP, LOAD, COPY, MOVE, ADD) that remove or add arbitrary predicates.
"""

from __future__ import annotations

import re

import pyoxigraph as ox
from rdflib import Graph, URIRef, Variable

from .sparql_text import plain_iri
from .turtle import looks_like_rdf12

__all__ = ["triple_count", "turtle_graph", "turtle_predicates", "turtle_subjects", "update_predicates", "update_subjects", "update_unreadable"]


def turtle_graph(turtle: str) -> Graph | None:
    """``turtle`` parsed, or ``None`` if it can't be read as the store will read it.

    CHANGED 2026-12-29: ``None`` also for text that rdflib reads and Jena reads
    differently: a comment that ends in a bare carriage return, which hides what
    follows it from rdflib, and a subject or predicate that Jena would resolve to
    another IRI (``https://h/x/../holon``)."""
    if not turtle or looks_like_rdf12(turtle):
        return None if turtle else Graph()
    if "#" in turtle and re.search(r"\r(?!\n)", turtle):
        return None
    try:
        graph = Graph().parse(data=turtle, format="turtle")
    except Exception:  # noqa: BLE001 - any failure means "could not tell"
        return None
    named = {*graph.subjects(), *graph.predicates()}
    if not all(plain_iri(str(term)) for term in named if isinstance(term, URIRef)):
        return None
    return graph


def triple_count(turtle: str) -> int | None:
    """How many distinct triples ``turtle`` says, RDF 1.2 included, or ``None`` if it can't be read."""
    try:
        return len(set(ox.parse(turtle, format=ox.RdfFormat.TURTLE, base_iri="urn:x-base:", lenient=True)))
    except (SyntaxError, ValueError):
        graph = turtle_graph(turtle)
        return None if graph is None else len(graph)


def turtle_predicates(turtle: str) -> frozenset[str] | None:
    """Every predicate used in ``turtle``, or ``None`` if it can't be read."""
    graph = turtle_graph(turtle)
    return None if graph is None else frozenset(str(p) for p in set(graph.predicates()))


def turtle_subjects(turtle: str) -> frozenset[str] | None:
    """Every IRI subject in ``turtle`` (blank nodes are not holons), or ``None``
    if it can't be read. Same rule as :func:`turtle_predicates`: only answer when sure."""
    graph = turtle_graph(turtle)
    if graph is None:
        return None
    return frozenset(str(s) for s in set(graph.subjects()) if isinstance(s, URIRef))


def _triples(clause) -> list[tuple]:
    """Every triple pattern in an update clause, from its default-graph
    ``triples`` and its per-graph ``quads``."""
    out = list(clause["triples"]) if "triples" in clause else []
    if "quads" in clause:
        for triples in clause["quads"].values():
            out.extend(triples)
    return out


def update_predicates(update: str) -> frozenset[str] | None:
    """Every predicate a SPARQL update inserts or deletes, or ``None``.

    Only the INSERT / DELETE templates count: a WHERE clause reads, it does not
    change anything.
    """
    from rdflib.plugins.sparql.algebra import translateUpdate  # noqa: PLC0415
    from rdflib.plugins.sparql.parser import parseUpdate  # noqa: PLC0415

    try:
        requests = translateUpdate(parseUpdate(update)).algebra
    except Exception:  # noqa: BLE001
        return None

    found: set[str] = set()
    for request in requests:
        if request.name in {"InsertData", "DeleteData", "DeleteWhere"}:
            clauses = [request]
        elif request.name == "Modify":
            # Membership, not .get(): rdflib's CompValue.get() hands back the
            # key itself for a clause that is absent.
            clauses = [request[key] for key in ("delete", "insert") if key in request]
        else:
            # Clear, Drop, Load, Add, Move, Copy, Create: not a statement about
            # particular predicates.
            return None
        for clause in clauses:
            for _s, predicate, _o in _triples(clause):
                if isinstance(predicate, Variable) or not isinstance(predicate, URIRef):
                    return None
                found.add(str(predicate))
    return frozenset(found)


def update_subjects(update: str) -> tuple[frozenset[str], bool]:
    """The IRI subjects a SPARQL update inserts or deletes, and whether that is *all* of them.

    The flag is ``False`` when something cannot be listed: a variable subject (its
    values come from the WHERE clause), a clause that is not an INSERT/DELETE
    template (CLEAR, DROP, LOAD, COPY, MOVE, ADD) or text that does not parse.
    Callers use the subjects they are given and must say what they do not cover.
    """
    from rdflib.plugins.sparql.algebra import translateUpdate  # noqa: PLC0415
    from rdflib.plugins.sparql.parser import parseUpdate  # noqa: PLC0415

    try:
        requests = translateUpdate(parseUpdate(update)).algebra
    except Exception:  # noqa: BLE001
        return frozenset(), False

    found: set[str] = set()
    complete = True
    for request in requests:
        if request.name in {"InsertData", "DeleteData", "DeleteWhere"}:
            clauses = [request]
        elif request.name == "Modify":
            clauses = [request[key] for key in ("delete", "insert") if key in request]
        else:
            complete = False
            continue
        for clause in clauses:
            for subject, _p, _o in _triples(clause):
                if isinstance(subject, URIRef):
                    found.add(str(subject))
                elif not isinstance(subject, Variable):
                    continue  # a blank node in a template is never an existing holon
                else:
                    complete = False
    return frozenset(found), complete


def update_unreadable(update: str) -> bool:
    """Whether what an update names cannot be told: rdflib cannot parse it (RDF 1.2
    syntax), or it names a subject that Jena would resolve to another IRI."""
    from rdflib.plugins.sparql.parser import parseUpdate  # noqa: PLC0415

    try:
        parseUpdate(update)
    except Exception:  # noqa: BLE001
        return True
    return not all(plain_iri(iri) for iri in update_subjects(update)[0])
