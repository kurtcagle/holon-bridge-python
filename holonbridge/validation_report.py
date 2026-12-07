"""Stored SHACL validation reports, and where they live.

Until now a validation report was a response: ``POST /validate`` and the write
gate both compute one, hand it back, and forget it. Anything that wants to ask
"is this holon's data valid *now*?" -- a stage gate, a dashboard, a scheduled
check -- had to rerun validation or invent its own storage. This module gives
reports a home.

**Where reports go.** A catalogued holon declares them under the ``report``
role, like any other graph role, so its first report graph is minted by ``Conn.holon_graph`` like any
other. A dataset with no catalogued holons uses the implicit root's report
graph, ``urn:{dataset}:validation-reports``. :func:`resolve_report_graph` is the
one place that decision is made; nothing parses a report-graph IRI back.
Because a holon's read scope covers its own graphs in every role, a query run
against the holon (``sparql_select`` or ``run_named_query`` with ``holon``)
sees its reports beside its shapes and data with no extra plumbing.

**What a stored report is.** The same ``sh:ValidationReport`` Jena produced,
re-minted so every node has an IRI (the bridge keeps blank nodes for SHACL
path expressions only), plus a few ``holon:`` facts about the run::

    <urn:report:{uuid}> a sh:ValidationReport, holon:StoredValidationReport ;
        sh:conforms false ;
        sh:result <urn:report:{uuid}:result:1> , ... ;
        dcterms:created "2026-12-07T19:00:00Z"^^xsd:dateTime ;
        holon:validatedGraph <...> ;            # one per graph validated
        holon:shapesGraph <...> ;               # one per shapes graph used
        holon:validatedHolon <urn:holon:...> ;  # absent for the implicit root
        holon:validatedBy <...Person> ;
        holon:violationCount 4 ; holon:warningCount 1 .

    <urn:report:{uuid}:result:1> a sh:ValidationResult ;
        sh:focusNode ... ; sh:sourceShape ... ; sh:resultSeverity ... ;
        holon:pack "local" .                    # or "context"

**Append-only.** Each run adds a report; nothing is overwritten or pruned, in
line with how the rest of the bridge treats history. "The current report" is a
query-time question -- the report with the latest ``dcterms:created`` for a
given validated graph and shapes graph -- never a flag that gets flipped, so
two writers cannot leave the store disagreeing about which one is current. See
:data:`LATEST_REPORT_QUERY`. A retention policy is a deliberate omission for
now; reports are small, and what to keep is a decision for the people who read
them.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Final

from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, RDF, XSD

from . import holon_catalog as hc
from .conn import Conn
from .fuseki import FusekiClient
from .shacl import ValidationReport

SH = Namespace("http://www.w3.org/ns/shacl#")
HOLON = Namespace(hc.HOLON)

STORED_REPORT: Final = HOLON.StoredValidationReport
VALIDATED_GRAPH: Final = HOLON.validatedGraph
SHAPES_GRAPH: Final = HOLON.shapesGraph
VALIDATED_HOLON: Final = HOLON.validatedHolon
VALIDATED_BY: Final = HOLON.validatedBy
VIOLATION_COUNT: Final = HOLON.violationCount
WARNING_COUNT: Final = HOLON.warningCount
PACK: Final = HOLON.pack

REPORT_IRI_PREFIX: Final = "urn:report:"

#: The latest stored report for each (validated graph, shapes graph) pair, as a
#: SELECT to run against a report graph (or a holon whose scope includes one).
#: "Latest" is the greatest ``dcterms:created``; nothing is flagged current.
LATEST_REPORT_QUERY: Final = """\
PREFIX sh:      <http://www.w3.org/ns/shacl#>
PREFIX holon:   <https://w3id.org/holon/>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?report ?created ?graph ?shapes ?conforms ?violations ?warnings
WHERE {
  ?report a holon:StoredValidationReport ;
          dcterms:created ?created ;
          holon:validatedGraph ?graph ;
          holon:shapesGraph ?shapes ;
          sh:conforms ?conforms ;
          holon:violationCount ?violations ;
          holon:warningCount ?warnings .
  FILTER NOT EXISTS {
    ?newer a holon:StoredValidationReport ;
           dcterms:created ?later ;
           holon:validatedGraph ?graph ;
           holon:shapesGraph ?shapes .
    FILTER (?later > ?created)
  }
}
ORDER BY ?graph ?shapes
"""


class ReportError(ValueError):
    """A refused report operation. ``code`` is stable, ``status`` the HTTP
    status a route should use."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class ReportTarget:
    """Where a report for ``holon`` is stored."""

    #: The catalogued holon's IRI, or ``None`` for the implicit root.
    holon: str | None
    #: The graph the report triples are written to.
    graph: str
    #: The holon's entry (implicit for the root); carries its read scope.
    entry: hc.HolonGraphs


async def resolve_report_graph(
    client: FusekiClient, conn: Conn, holon: str | None = None
) -> ReportTarget:
    """The graph a report for ``holon`` (IRI or slug) is written to.

    A catalogued holon writes to its first active ``report`` graph. One that
    declared none (it predates the role) is refused with a message naming the
    fix, rather than silently redirected to the dataset-wide graph: a write that
    names a holon and cannot be placed in it is refused, as everywhere else in
    the catalog. A name no catalog entry has is a 404; ``None`` means the
    dataset's implicit root.
    """
    if holon:
        entry = await hc.resolve(client, conn, holon)
        if entry is None:
            raise ReportError("unknown_holon", f"no catalogued holon {holon!r}", status=404)
    else:
        entry = hc.implicit_root(conn)
    try:
        graph = hc.pick_write_graph(entry, role="report")
    except hc.CatalogError as exc:
        if exc.code == "no_graph_for_role":
            raise ReportError(
                "no_report_graph",
                f"{entry.holon} has no report graph; declare one with "
                f"add_holon_graph(holon, role='report'), then retry",
                status=409,
            ) from exc
        raise
    return ReportTarget(holon=None if entry.implicit else entry.holon, graph=graph, entry=entry)


def _result_sort_key(graph: Graph, node) -> tuple[str, ...]:
    """A stable order for a pack's results, so a re-run of the same validation
    mints the same result IRIs for the same findings."""
    def one(pred) -> str:
        value = graph.value(node, pred)
        return "" if value is None or isinstance(value, BNode) else str(value)

    return (
        one(SH.resultSeverity),
        one(SH.focusNode),
        one(SH.sourceShape),
        one(SH.sourceConstraintComponent),
        one(SH.value),
        one(SH.resultMessage),
    )


def _copy_subtree(src: Graph, dst: Graph, node, new_node, bnodes: dict) -> None:
    """Copy every triple of ``node`` into ``dst`` as ``new_node``, carrying blank
    nodes (SHACL path expressions) across with fresh labels."""
    for pred, obj in src.predicate_objects(node):
        if isinstance(obj, BNode):
            if obj not in bnodes:
                bnodes[obj] = BNode()
                _copy_subtree(src, dst, obj, bnodes[obj], bnodes)
            obj = bnodes[obj]
        dst.add((new_node, pred, obj))


def build_report_graph(
    *,
    packs: Sequence[tuple[str, ValidationReport]],
    report_iri: str,
    target_graphs: Sequence[str],
    shapes_graphs: Sequence[str],
    holon: str | None,
    created: datetime,
    validated_by: str | None,
) -> Graph:
    """The triples for one stored report, built from one or more packs' reports.

    ``packs`` is ``[(label, report), ...]``: normally just ``("local", r)``, or
    both packs when a context report is folded in. Results are re-read from each
    pack's Turtle (not from the flattened result dicts, which have lost which
    values were IRIs and which literals) and re-minted as
    ``{report_iri}:result:{n}``.
    """
    out = Graph()
    report = URIRef(report_iri)
    out.add((report, RDF.type, SH.ValidationReport))
    out.add((report, RDF.type, STORED_REPORT))

    violations = warnings = 0
    conforms = True
    n = 0
    for label, pack in packs:
        conforms = conforms and pack.conforms
        violations += len(pack.blocking)
        warnings += len(pack.advisory)
        if not pack.turtle.strip():
            continue
        src = Graph()
        src.parse(data=pack.turtle, format="turtle")
        nodes = sorted(src.subjects(RDF.type, SH.ValidationResult), key=lambda x: _result_sort_key(src, x))
        for node in nodes:
            n += 1
            result = URIRef(f"{report_iri}:result:{n}")
            _copy_subtree(src, out, node, result, {})
            out.add((result, RDF.type, SH.ValidationResult))
            out.add((result, PACK, Literal(label)))
            out.add((report, SH.result, result))

    out.add((report, SH.conforms, Literal(conforms)))
    out.add((report, VIOLATION_COUNT, Literal(violations, datatype=XSD.integer)))
    out.add((report, WARNING_COUNT, Literal(warnings, datatype=XSD.integer)))
    stamp = timestamp(created)
    out.add((report, DCTERMS.created, Literal(stamp, datatype=XSD.dateTime)))
    for graph in target_graphs:
        out.add((report, VALIDATED_GRAPH, URIRef(graph)))
    for graph in shapes_graphs:
        out.add((report, SHAPES_GRAPH, URIRef(graph)))
    if holon:
        out.add((report, VALIDATED_HOLON, URIRef(holon)))
    if validated_by:
        out.add((report, VALIDATED_BY, URIRef(validated_by)))
    return out


def timestamp(moment: datetime) -> str:
    """``xsd:dateTime`` in UTC to the millisecond. Seconds alone would tie two runs
    made in the same second, and a tie leaves "the latest report" ambiguous."""
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_report_iri() -> str:
    return f"{REPORT_IRI_PREFIX}{uuid.uuid4()}"


def report_turtle(graph: Graph) -> str:
    """Serialise a built report graph for the write path."""
    return graph.serialize(format="turtle")
