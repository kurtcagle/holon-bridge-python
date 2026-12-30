"""A DataBook as RDF, and back.

The reader, the document model and its RDF are the ``databook`` library's
(https://github.com/kurtcagle/databook, ``python/``), which began as this module.
The library's ``databook.document`` and ``databook.rdf`` say what the model is, what
the canonical form is, and how segments get their IRIs. Both repositories test the
same documents, so a file reads the same in the CLIs and here.

What is left here is what a bridge needs besides: the description as an rdflib
graph, the queries that read a stored document back, and the check that a graph
belongs to one document.

CHANGED 2026-12-29: moved to the library. Documents in an older form (a ``<script>``
header, block ids inside the fence) are now read in full. RDF 1.2 payloads parse.
Payloads of blocks marked ``printed``, ``hidden`` or ``reference`` are not parsed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pyoxigraph as ox
from databook.document import (
    BlockSegment,
    DataBookParseError,
    ProseSegment,
    parse,
)
from databook.document import DataBook as ParsedDataBook
from databook.document import segment_iris as _segment_iris
from databook.rdf import DBK as DBK_NS
from databook.rdf import LANG as LANG_NS
from databook.rdf import DataBookRdfError
from databook.rdf import from_rdf as _from_rdf
from databook.rdf import to_rdf as _to_rdf
from rdflib import RDF, Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, OWL

__all__ = [
    "BLOCK", "BlockSegment", "DATABOOK", "DBK", "DBK_NS", "DCTERMS", "DataBookParseError",
    "DataBookRdf", "DataBookRdfError", "LANG", "LANG_NS", "Literal", "PROSE", "ParsedDataBook",
    "ProseSegment", "SEQUENCE_QUERY", "describe_query", "documents", "foreign_subjects", "from_rdf",
    "from_rdf_text", "parse", "rdf_text_to_databook", "segment_iris", "to_rdf",
]  # fmt: skip

DBK = Namespace(DBK_NS)
LANG = Namespace(LANG_NS)
DATABOOK = DBK.DataBook
PROSE = DBK.Prose
BLOCK = DBK.Block


@dataclass
class DataBookRdf:
    doc_iri: str
    graph: Graph
    #: The graph parsed from a block's source, by graph IRI (only with ``parse_payloads``).
    payloads: dict[str, list[ox.Quad]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    _text: str = ""

    def serialise(self) -> tuple[str, str]:
        """``(text, format)``: Turtle, or TriG when payload graphs are present."""
        return self._text, "trig" if self.payloads else "turtle"


def to_rdf(
    source: str | ParsedDataBook,
    *,
    doc_iri: str | None = None,
    parse_payloads: bool = False,
) -> DataBookRdf:
    """Describe a DataBook as RDF. ``source`` is DataBook text or an already parsed one."""
    described = _to_rdf(source, doc_iri=doc_iri, payloads=parse_payloads)
    graph = Graph()
    for prefix, namespace in (("dbk", DBK), ("lang", LANG), ("dcterms", DCTERMS), ("owl", OWL)):
        graph.bind(prefix, namespace)
    n_triples = ox.serialize(described.triples, format=ox.RdfFormat.N_TRIPLES)
    graph.parse(data=n_triples, format="nt")
    return DataBookRdf(
        doc_iri=described.doc_iri,
        graph=graph,
        payloads=described.payloads,
        warnings=described.warnings,
        _text=described.serialize("trig" if described.payloads else "turtle"),
    )


def segment_iris(book: ParsedDataBook, doc_iri: str) -> list[URIRef]:
    """The IRI of every segment, in order."""
    return [URIRef(iri) for iri in _segment_iris(book, doc_iri)]


def from_rdf(graph: Graph, doc_iri: str | None = None) -> ParsedDataBook:
    """Rebuild a DataBook from its description. Refuses a sequence that loops, forks or breaks off."""
    try:
        quads = ox.parse(graph.serialize(format="nt"), format=ox.RdfFormat.N_TRIPLES)
        triples = [quad.triple for quad in quads]
    except SyntaxError as exc:
        raise DataBookRdfError(f"the RDF is not valid: {exc}") from exc
    return _from_rdf(triples, doc_iri)


def documents(graph: Graph) -> list[URIRef]:
    return sorted(s for s in graph.subjects(RDF.type, DATABOOK) if isinstance(s, URIRef))


def from_rdf_text(text: str, *, fmt: str = "turtle", doc_iri: str | None = None) -> ParsedDataBook:
    """The DataBook that RDF text describes, in its default graph.

    Read with pyoxigraph, because a payload graph may hold RDF 1.2, and with rdflib
    where pyoxigraph refuses the text: rdflib is laxer, over a relative IRI for one.
    """
    syntax = ox.RdfFormat.TRIG if fmt == "trig" else ox.RdfFormat.TURTLE
    try:
        triples = [
            quad.triple
            for quad in ox.parse(text, format=syntax)
            if isinstance(quad.graph_name, ox.DefaultGraph)
        ]
    except (SyntaxError, ValueError):
        graph = Graph()
        try:
            graph.parse(data=text, format=fmt)
        except Exception as exc:  # rdflib raises a range of parser errors
            raise DataBookRdfError(f"could not parse the RDF as {fmt}: {exc}") from exc
        return from_rdf(graph, doc_iri)
    return _from_rdf(triples, doc_iri)


def rdf_text_to_databook(text: str, *, fmt: str = "turtle", doc_iri: str | None = None) -> str:
    """Parse RDF text and render the DataBook it describes."""
    return from_rdf_text(text, fmt=fmt, doc_iri=doc_iri).render()


# --- reading it back from a store ------------------------------------------------

#: One row per segment, in document order, with a zero-based index worked out from
#: the list at query time (never stored). Pass the document IRI as ``{doc}``.
SEQUENCE_QUERY = """\
PREFIX dbk: <{dbk}>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?segment ?type (COUNT(?before) - 1 AS ?index) WHERE {{
  <{{doc}}> dbk:sequence ?head .
  ?head rdf:rest* ?cell .
  ?cell rdf:first ?segment .
  ?segment a ?type .
  ?head rdf:rest* ?before .
  ?before rdf:rest* ?cell .
}} GROUP BY ?segment ?type ORDER BY ?index
""".format(dbk=DBK_NS)


def foreign_subjects(graph: Graph, doc_iri: str) -> list[str]:
    """Subjects in ``graph`` that are not part of the document ``doc_iri``.

    A document's own triples have the document IRI, an IRI under its ``#`` base
    (segments and their meta and directive nodes), or a blank node (list cells)
    as subject. Anything else, or another ``dbk:DataBook``, is not its own.
    Used to decide whether a graph is dedicated to one document and therefore
    safe to replace whole.
    """
    base = doc_iri.split("#", 1)[0]
    foreign = {
        str(s)
        for s in graph.subjects()
        if isinstance(s, URIRef) and str(s) != base and not str(s).startswith(base + "#")
    }
    foreign |= {str(d) for d in documents(graph) if str(d) != doc_iri}
    return sorted(foreign)


def describe_query(doc_iri: str) -> str:
    """CONSTRUCT everything ``from_rdf`` reads for one document, including list cells."""
    return f"""\
PREFIX dbk: <{DBK_NS}>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
CONSTRUCT {{ ?s ?p ?o }} WHERE {{
  {{ BIND(<{doc_iri}> AS ?s) ?s ?p ?o }}
  UNION {{ <{doc_iri}> dbk:sequence/rdf:rest* ?s . ?s ?p ?o }}
  UNION {{ ?s dbk:inDocument <{doc_iri}> . ?s ?p ?o }}
  UNION {{ ?seg dbk:inDocument <{doc_iri}> . ?seg (dbk:meta|dbk:directive) ?s . ?s ?p ?o }}
}}
"""
