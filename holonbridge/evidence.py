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

Not covered here: ``/ingest``, ``push_turtle`` and the graph routes still write any triple
their caller holds a graph grant for. The envelope header that separates the two pathways at
submission is the next step in the design document.
"""

from __future__ import annotations

from typing import Final

from rdflib import Graph, URIRef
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

#: How many offending triples a refusal lists. The total is always reported.
MAX_LISTED: Final = 20

Triple = tuple[object, object, object]


def fluent_state_triples(turtle: str) -> tuple[Triple, ...]:
    """Every triple of ``turtle`` that is fluent state, in a stable order.

    Turtle that does not parse yields nothing: the write path that follows gives the caller
    its ordinary error, and nothing here changes what a bad document does."""
    if not turtle or not turtle.strip():
        return ()
    graph = Graph()
    try:
        graph.parse(data=turtle, format="turtle")
    except Exception:  # noqa: BLE001 -- any parse failure is the writer's to report
        return ()

    ledger_subjects = set(graph.subjects(RDF.type, STATE_ASSERTION)) | set(
        graph.subjects(FOR_FLUENT, None)
    )
    found = [(s, p, o) for s, p, o in graph if p in STATE_PREDICATES or s in ledger_subjects]
    return tuple(sorted(found, key=lambda t: tuple(map(str, t))))


def describe(triple: Triple) -> dict[str, str]:
    """A triple as the refusal reports it (N3 text)."""
    s, p, o = triple
    return {"s": s.n3(), "p": p.n3(), "o": o.n3()}  # type: ignore[attr-defined]
