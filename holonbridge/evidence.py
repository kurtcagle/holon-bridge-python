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

:func:`partition` splits a candidate's Turtle into what may be merged and what may not.
What may not is **diverted, not dropped**: it stays on the candidate's own record as
``hev:DivertedClaim`` nodes (see ``triggers._decide_candidate``), so the information
survives as a claim, and a person can still see it and issue a command if they agree.

Fluent state is, precisely:

* any triple whose predicate is ``holon:currentValue`` or ``holon:currentAssertion``
  (what the scene graph holds);
* any triple whose predicate is ``hevt:forFluent``, ``hevt:supersedes`` or
  ``hevt:invalidatedAt`` (what ties a ledger entry to a fluent and to its neighbours);
* every triple whose subject is a ``hevt:StateAssertion`` or carries ``hevt:forFluent``
  (the ledger entry itself).

Declaring a fluent (``holon:fluentProperty``, its holder link, its operation mode) is
modelling, not state, and is not diverted.

Not covered here: ``/ingest``, ``push_turtle`` and the graph routes still write any triple
their caller holds a graph grant for. The envelope header that separates the two pathways at
submission is the next step in the design document.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

from rdflib import BNode, Graph, Literal, URIRef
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

#: How many diverted triples one candidate records as claims. The total is always recorded.
MAX_RECORDED_CLAIMS: Final = 200

_UNSAFE_IRI_CHARS = set('<>"{}|^`\\ \t\r\n')

Triple = tuple[object, object, object]


@dataclass(frozen=True)
class Partition:
    """``kept`` is Turtle that may be merged (the original text, untouched, when nothing
    was diverted); ``diverted`` is every triple that is fluent state."""

    kept: str
    diverted: tuple[Triple, ...] = ()

    @property
    def clean(self) -> bool:
        return not self.diverted


def partition(turtle: str) -> Partition:
    """Split ``turtle`` into mergeable Turtle and diverted fluent-state triples.

    Turtle that does not parse is returned unchanged: the write path that follows gives
    the caller its ordinary error, and nothing here changes what a bad document does."""
    if not turtle or not turtle.strip():
        return Partition(kept=turtle)
    graph = Graph()
    try:
        graph.parse(data=turtle, format="turtle")
    except Exception:  # noqa: BLE001 -- any parse failure is the writer's to report
        return Partition(kept=turtle)

    ledger_subjects = set(graph.subjects(RDF.type, STATE_ASSERTION)) | set(
        graph.subjects(FOR_FLUENT, None)
    )
    diverted = [
        (s, p, o)
        for s, p, o in graph
        if p in STATE_PREDICATES or s in ledger_subjects
    ]
    if not diverted:
        return Partition(kept=turtle)

    out = Graph()
    for prefix, namespace in graph.namespaces():
        out.bind(prefix, namespace)
    gone = set(diverted)
    for triple in graph:
        if triple not in gone:
            out.add(triple)
    kept = out.serialize(format="turtle") if len(out) else ""
    return Partition(kept=kept, diverted=tuple(sorted(diverted, key=lambda t: tuple(map(str, t)))))


def _safe_iri(term: object) -> bool:
    return isinstance(term, URIRef) and bool(str(term)) and not any(
        ch in _UNSAFE_IRI_CHARS for ch in str(term)
    )


def claim_iri(candidate_iri: str, triple: Triple) -> str:
    """A deterministic IRI, so recording the same claim twice is one node."""
    digest = hashlib.sha256("\x1f".join(t.n3() for t in triple).encode()).hexdigest()[:16]  # type: ignore[attr-defined]
    return f"{candidate_iri}:claim:{digest}"


def _term(prefix_resource: str, prefix_text: str, term: object) -> str:
    """``hev:claimSubject <iri>`` for a plain IRI, else the term's N3 text as a literal."""
    from .turtle import escape_literal

    if _safe_iri(term):
        return f"hev:{prefix_resource} <{term}>"
    text = term.n3() if hasattr(term, "n3") else str(term)  # type: ignore[union-attr]
    return f'hev:{prefix_text} "{escape_literal(text)}"'


def claims_sparql(candidate_iri: str, diverted: tuple[Triple, ...]) -> str:
    """Triples for an ``INSERT`` block (``hev:`` bound): the candidate's divert count and
    one ``hev:DivertedClaim`` per recorded triple (at most :data:`MAX_RECORDED_CLAIMS`).

    Subject, predicate and object are links when they are plain IRIs and N3 text
    otherwise (literals, blank nodes), so no stored term is ever read back as live data."""
    if not diverted:
        return ""
    lines = [f'<{candidate_iri}> hev:divertedFluentTriples {len(diverted)} .']
    for triple in diverted[:MAX_RECORDED_CLAIMS]:
        s, p, o = triple
        node = claim_iri(candidate_iri, triple)
        lines.append(f"<{candidate_iri}> hev:divertedClaim <{node}> .")
        lines.append(
            f"<{node}> a hev:DivertedClaim ;\n"
            f"    {_term('claimSubject', 'claimSubjectText', s)} ;\n"
            f"    {_term('claimPredicate', 'claimPredicateText', p)} ;\n"
            f"    {_term('claimObject', 'claimObjectText', o)} ;\n"
            f'    hev:divertedBecause "fluent state: written by a command, not by approved evidence" .'
        )
    return "\n".join(lines)


def describe(triple: Triple) -> dict[str, str]:
    """A diverted triple as the approval result reports it."""
    s, p, o = triple
    return {"s": s.n3(), "p": p.n3(), "o": o.n3()}  # type: ignore[attr-defined]
