"""Evidence is not a command: fluent state is changed by commands, never by approved evidence.

The settled design (``docs/architecture/evidence-routing.databook.md``):

* **Evidence** is submitted, staged as a candidate (``urn:{dataset}:candidates``) until
  someone approves it, and on approval becomes part of the working knowledge graph. It is a
  claim about the world with provenance.
* **Commands** are a separate pathway, and only a command (``POST /fluent/update`` and
  friends) changes a fluent. The one exception is a trigger that fires on accepted evidence
  and carries a fluent action: that is a command issued by the trigger, under its definer's
  authority, through the same fluent path (portals, locks and the ledger all apply).

What approving evidence must therefore never do is write a fluent's *state*: a current
value, a pointer to the current assertion, or a ledger entry. Those triples are what a
fluent update writes, so a candidate that carries them would change a fluent without going
through the fluent path (no operation mode, no portal, no ledger chain, no
compare-and-set).

:func:`fluent_state_triples` finds them. ``approve_candidate`` **refuses** a candidate that
has any (422 ``fluent_state_in_evidence``): nothing is merged, the candidate stays Pending,
and the reviewer can reject it or have it proposed again without the fluent state. It is
refused whole, not partly merged, so what a reviewer approves is what lands.

Fluent state is, precisely:

* any triple whose predicate is ``holon:currentValue`` or ``holon:currentAssertion``
  (what the scene graph holds);
* any triple whose predicate is ``hevt:forFluent``, ``hevt:supersedes`` or
  ``hevt:invalidatedAt`` (what ties a ledger entry to a fluent and to its neighbours);
* every triple whose subject is a ``hevt:StateAssertion`` or carries ``hevt:forFluent``
  (the ledger entry itself).

Declaring a fluent (``holon:fluentProperty``, its holder link, its operation mode) is
modelling, not state, and is not refused.

**A quoted triple is not a stated one.** ``ex:claim rdf:reifies <<( ex:stock holon:currentValue
99 )>>`` records that someone claims the value. No query for the fluent's value finds it, so it
is let through; :data:`REFUSE_QUOTED_STATE` is the switch. ``ex:stock holon:currentValue 99
{| ... |}`` and ``... ~ ex:claim`` state the triple as well as quoting it, and are refused.

**Reading the text.** What matters is what the store will make of it, so it is read by an
RDF 1.2 parser, not by rdflib, which knows only 1.1 and ends a comment later than Jena does. A
candidate that cannot be read is refused (:class:`UnreadableEvidence`), never waved through.

Not covered here: ``/ingest``, ``push_turtle`` and the graph routes still write any triple
their caller holds a graph grant for. The envelope header that separates the two pathways at
submission is the next step in the design document.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, Final

from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF

HOLON_NS: Final = "https://w3id.org/holon/"
HEVT_NS: Final = "https://w3id.org/holon/event/"

CURRENT_VALUE: Final = URIRef(f"{HOLON_NS}currentValue")
CURRENT_ASSERTION: Final = URIRef(f"{HOLON_NS}currentAssertion")
STATE_ASSERTION: Final = URIRef(f"{HEVT_NS}StateAssertion")
FOR_FLUENT: Final = URIRef(f"{HEVT_NS}forFluent")
SUPERSEDES: Final = URIRef(f"{HEVT_NS}supersedes")
INVALIDATED_AT: Final = URIRef(f"{HEVT_NS}invalidatedAt")

#: Predicates that are fluent state wherever they appear.
STATE_PREDICATES: Final = frozenset(
    {CURRENT_VALUE, CURRENT_ASSERTION, FOR_FLUENT, SUPERSEDES, INVALIDATED_AT}
)

#: Whether fluent state that is only quoted, inside a triple term, is refused as well.
REFUSE_QUOTED_STATE: Final = False

#: How many offending triples a refusal lists. The total is always reported.
MAX_LISTED: Final = 20

Triple = tuple[object, object, object]

#: Resolves relative IRIs, which Jena accepts. Never seen outside this module.
_BASE: Final = "http://holonbridge.invalid/"
_STATE_IRIS: Final = {str(i): i for i in (*STATE_PREDICATES, STATE_ASSERTION, RDF.type)}
_BY_NAME: Final = {re.split(r"[/#]", i)[-1]: iri for i, iri in _STATE_IRIS.items()}
#: Jena resolves ``https://w3id.org/x/../holon/`` as it reads, and ``https:/holon/`` against a
#: base. An IRI written so is judged by its last part alone.
_UNRESOLVED = re.compile(r"/\.{1,2}(?:/|$)|^https?:(?!//)", re.IGNORECASE)


class UnreadableEvidence(ValueError):
    """The Turtle cannot be read here, so it cannot be shown to carry no fluent state."""


class QuotedTriple(str):
    """A triple term, as text."""

    def n3(self) -> str:
        return str(self)


def _read(turtle: str) -> list[Any]:
    try:
        import pyoxigraph as ox  # noqa: PLC0415 -- the server must start without it
    except ImportError as exc:
        raise UnreadableEvidence("pyoxigraph is not installed: pip install -e .") from exc
    try:
        # Lenient about the spelling of IRIs and language tags, as Jena is; not about syntax.
        return [
            quad.triple
            for quad in ox.parse(
                turtle.removeprefix("\ufeff").encode(),
                format=ox.RdfFormat.TURTLE,
                base_iri=_BASE,
                lenient=True,
            )
        ]
    except (SyntaxError, ValueError, OSError) as exc:
        raise UnreadableEvidence(str(exc)) from exc


def _iri(term: Any) -> URIRef | None:
    """The state term an IRI stands for once Jena has read it, or ``None`` for any other term."""
    if type(term).__name__ != "NamedNode":
        return None
    if _UNRESOLVED.search(term.value):
        return _BY_NAME.get(re.split(r"[/#]", term.value)[-1])
    return _STATE_IRIS.get(term.value)


def _term(term: Any) -> Any:
    known = _iri(term)
    if known is not None:
        return known
    kind = type(term).__name__
    if kind == "NamedNode":
        return URIRef(term.value)
    if kind == "BlankNode":
        return BNode(term.value)
    if kind == "Triple":
        return QuotedTriple(f"<<( {term} )>>")
    if term.language:
        return Literal(term.value, lang=term.language)
    return Literal(term.value, datatype=URIRef(term.datatype.value), normalize=False)


def _quoted(triples: list[Any]) -> Iterator[Any]:
    for triple in triples:
        inner = triple.object
        while type(inner).__name__ == "Triple":
            yield inner
            inner = inner.object


def fluent_state_triples(turtle: str) -> tuple[Triple, ...]:
    """Every triple of ``turtle`` that is fluent state, in a stable order.

    Raises :class:`UnreadableEvidence` for text that cannot be read."""
    if not turtle or not turtle.strip():
        return ()
    read = _read(turtle)
    if REFUSE_QUOTED_STATE:
        read += list(_quoted(read))
    triples = [(t, _iri(t.predicate)) for t in read]
    ledger_subjects = {
        t.subject
        for t, p in triples
        if p == FOR_FLUENT or (p == RDF.type and _iri(t.object) == STATE_ASSERTION)
    }
    found = {
        (_term(t.subject), _term(t.predicate), _term(t.object))
        for t, p in triples
        if p in STATE_PREDICATES or t.subject in ledger_subjects
    }
    return tuple(sorted(found, key=lambda t: tuple(map(str, t))))


def _text(term: Any) -> str:
    # URIRef.n3() raises for an IRI it dislikes, and a refusal must still be reported.
    return f"<{term}>" if isinstance(term, URIRef) else term.n3()


def describe(triple: Triple) -> dict[str, str]:
    """A triple as the refusal reports it (N3 text)."""
    s, p, o = triple
    return {"s": _text(s), "p": _text(p), "o": _text(o)}
