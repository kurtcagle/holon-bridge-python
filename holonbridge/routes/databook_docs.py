"""DataBook documents as RDF: convert in both directions, and read one back from the store.

``POST /databook/to-rdf`` turns a DataBook into RDF that keeps the whole
document, prose and fenced blocks of any language, in order.
``POST /databook/from-rdf`` is the inverse. Neither touches the store, so they
need an authenticated caller and nothing more. See ``holonbridge.databook_rdf``
for the model and for exactly what "the same document" means after a round trip
(a canonical form, not the original bytes).

``GET /databook/render`` and ``GET /databook/sequence`` read a DataBook that
has been written into a graph (push the Turtle ``to-rdf`` returns with
``push_turtle``) and return it rendered or as its ordered segment list. They
apply the read rule ``GET /graph`` applies: ``acl.authorize_query`` on a probe
naming the graph.

``POST /databook/store`` writes a document into a graph that is dedicated to
it, replacing whatever the document left there before. The sequence is an
``rdf:List`` made of blank nodes, so merging the same document into a graph that
already holds it would add a second list (``from_rdf`` refuses a document with
two sequences rather than guess which is current). Replacing is therefore the
only write, and replacing is only safe where nothing else lives, so the route
first reads the graph and refuses (409) unless it is empty or holds nothing but
this document. It needs the replace grant on the graph, as ``mode=replace`` does
everywhere else, and the read permission needed to look.

CHANGED 2026-12-07: ``/databook/store`` added. The check and the write are two
steps, not one transaction: a writer who adds unrelated triples to the graph
between them has them replaced. The write itself runs under the bridge's
per-dataset lock; the check does not, because the lock is taken inside
``write_turtle_to_graph``.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from rdflib import Graph

from .. import audit
from .. import databook_rdf as dr
from .. import delegation as dg
from ..acl import authorize_query, extract_graph_refs
from ..deps import AnimusDep, ClientDep, ConnDep, SettingsDep
from ..fuseki import FusekiError
from ..ingest import write_turtle_to_graph

router = APIRouter(prefix="/databook", tags=["databook"])

MAX_DATABOOK_CHARS = 2_000_000


def _bad(message: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail=message)


def _safe(iri: str) -> str:
    try:
        return dg.safe_iri(iri)
    except dg.DelegationError as exc:
        raise _bad(str(exc)) from exc


def _summary(book: dr.ParsedDataBook) -> dict:
    return {
        "segments": len(book.segments),
        "prose": sum(isinstance(s, dr.ProseSegment) for s in book.segments),
        "blocks": [
            {"id": b.id, "lang": b.lang, "info": b.info, "directives": b.directives}
            for b in book.blocks
        ],
    }


class ToRdfRequest(BaseModel):
    databook: str = Field(..., min_length=1, max_length=MAX_DATABOOK_CHARS)
    doc_iri: str | None = Field(
        default=None,
        description=(
            "IRI for the document. Default: the frontmatter id when it is an absolute IRI, "
            "else a hash of the content."
        ),
    )
    parse_payloads: bool = Field(
        default=False,
        description=(
            "Also parse each Turtle block into its own named graph, linked with dbk:graph "
            "(the result is then TriG, for inspection or export: /graph/push takes Turtle, so "
            "leave this off for the copy you store). Derived and rebuildable; from-rdf ignores it. "
            "A block "
            "that does not parse (RDF 1.2 syntax, say) is reported in warnings and kept as text."
        ),
    )


class FromRdfRequest(BaseModel):
    rdf: str = Field(..., min_length=1, max_length=MAX_DATABOOK_CHARS)
    format: Literal["turtle", "trig"] = "turtle"
    doc_iri: str | None = Field(
        default=None, description="Which document, when the RDF describes more than one."
    )


@router.post("/to-rdf")
async def to_rdf(body: ToRdfRequest, conn: ConnDep) -> dict:
    """Describe a DataBook as RDF: frontmatter, then an ordered sequence of prose and blocks."""
    doc_iri = _safe(body.doc_iri) if body.doc_iri else None
    try:
        book = dr.parse(body.databook)
        described = dr.to_rdf(book, doc_iri=doc_iri, parse_payloads=body.parse_payloads)
    except dr.DataBookParseError as exc:
        raise _bad(f"could not parse DataBook: {exc}") from exc
    text, fmt = described.serialise()
    return {
        "doc_iri": described.doc_iri,
        "format": fmt,
        "rdf": text,
        "payload_graphs": sorted(described.payloads),
        "warnings": described.warnings,
        **_summary(book),
    }


@router.post("/from-rdf")
async def from_rdf(body: FromRdfRequest, conn: ConnDep) -> dict:
    """Render the DataBook an RDF description stands for (canonical form)."""
    doc_iri = _safe(body.doc_iri) if body.doc_iri else None
    graph = Graph()
    try:
        graph.parse(data=body.rdf, format=body.format)
        book = dr.from_rdf(graph, doc_iri)
    except dr.DataBookRdfError as exc:
        raise _bad(str(exc)) from exc
    except Exception as exc:  # rdflib raises a range of parser errors
        raise _bad(f"could not parse the RDF as {body.format}: {exc}") from exc
    return {"databook": book.render(), **_summary(book)}


async def _authorise_read(conn, client, animus, graph: str) -> None:
    probe = f"SELECT * WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}"
    if extract_graph_refs(probe) != {graph}:
        audit.annotate(reason="graph IRI could not be read as a single graph reference")
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="graph IRI could not be read as a single graph reference",
        )

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    decision = await authorize_query(
        query_fn,
        conn.holons_graph,
        person=animus.person,
        sparql_text=probe,
        persona_of_graph=conn.persona_for_graph,
    )
    if not decision.allowed:
        audit.annotate(reason=decision.reason)
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=decision.reason)


async def _resolve_doc(conn, client, graph: str, doc: str | None) -> str:
    if doc:
        return _safe(doc)
    query = (
        f"PREFIX dbk: <{dr.DBK_NS}> "
        "SELECT DISTINCT ?doc WHERE { ?doc a dbk:DataBook } ORDER BY ?doc"
    )
    rows = (await client.select(conn, query, default_graph=graph))["results"]["bindings"]
    docs = [r["doc"]["value"] for r in rows]
    if not docs:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"error": "no_databook", "message": f"{graph} holds no dbk:DataBook"},
        )
    if len(docs) > 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "error": "ambiguous_document",
                "message": f"{graph} holds {len(docs)} DataBooks; name one with doc",
                "documents": docs,
            },
        )
    return _safe(docs[0])


@router.get("/render")
async def render(
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    graph: str = Query(..., description="The graph the DataBook was stored in"),
    doc: str | None = Query(default=None, description="Document IRI; optional if the graph has one"),
) -> dict:
    """Read a stored DataBook back out of ``graph`` and render it (canonical form)."""
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    safe_graph = _safe(graph)
    audit.annotate(graphs=[safe_graph])
    await _authorise_read(conn, client, animus, safe_graph)
    try:
        doc_iri = await _resolve_doc(conn, client, safe_graph, doc)
        turtle = await client.construct(
            conn, dr.describe_query(doc_iri), default_graph=safe_graph
        )
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    stored = Graph()
    try:
        stored.parse(data=turtle, format="turtle")
        book = dr.from_rdf(stored, doc_iri)
    except dr.DataBookRdfError as exc:
        raise HTTPException(
            422,
            detail={"error": "malformed_databook", "message": str(exc)},
        ) from exc
    return {"doc_iri": doc_iri, "graph": safe_graph, "databook": book.render(), **_summary(book)}


@router.get("/sequence")
async def sequence(
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    graph: str = Query(...),
    doc: str | None = Query(default=None),
) -> dict:
    """The stored document's segments in order, with the index worked out from the list."""
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    safe_graph = _safe(graph)
    audit.annotate(graphs=[safe_graph])
    await _authorise_read(conn, client, animus, safe_graph)
    try:
        doc_iri = await _resolve_doc(conn, client, safe_graph, doc)
        rows = await client.select(
            conn, dr.SEQUENCE_QUERY.replace("{doc}", doc_iri), default_graph=safe_graph
        )
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    segments = [
        {
            "index": int(float(r["index"]["value"])),
            "segment": r["segment"]["value"],
            "type": r["type"]["value"].rsplit("#", 1)[-1],
        }
        for r in rows["results"]["bindings"]
    ]
    segments.sort(key=lambda s: s["index"])
    return {"doc_iri": doc_iri, "graph": safe_graph, "segments": segments}


class StoreRequest(BaseModel):
    databook: str = Field(..., min_length=1, max_length=MAX_DATABOOK_CHARS)
    graph_iri: str = Field(
        ...,
        description=(
            "A graph dedicated to this document. Empty, or holding only this document "
            "(re-storing an edited version replaces it); anything else is a 409 and nothing "
            "is written."
        ),
    )
    doc_iri: str | None = Field(
        default=None,
        description="Default: the frontmatter id when it is an absolute IRI, else a content hash.",
    )


@router.post("/store")
async def store(
    body: StoreRequest,
    conn: ConnDep,
    client: ClientDep,
    settings: SettingsDep,
    animus: AnimusDep,
) -> dict:
    """Write a DataBook, whole and in order, into a graph dedicated to it (replace)."""
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    graph_iri = _safe(body.graph_iri)
    doc_iri = _safe(body.doc_iri) if body.doc_iri else None
    try:
        described = dr.to_rdf(body.databook, doc_iri=doc_iri)
    except dr.DataBookParseError as exc:
        raise _bad(f"could not parse DataBook: {exc}") from exc
    audit.annotate(graphs=[graph_iri])

    await _authorise_read(conn, client, animus, graph_iri)
    existing = Graph()
    try:
        existing.parse(data=await client.get_graph(conn, graph_iri), format="turtle")
    except FusekiError as exc:
        if exc.status != 404:  # a graph that does not exist yet is an empty one
            raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    foreign = dr.foreign_subjects(existing, described.doc_iri)
    if foreign:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "error": "graph_not_dedicated",
                "message": (
                    f"{graph_iri} holds content that is not {described.doc_iri}; "
                    "name a graph of its own for this document"
                ),
                "foreign_subjects": foreign[:20],
                "total": len(foreign),
            },
        )

    try:
        written = await write_turtle_to_graph(
            turtle=described.graph.serialize(format="turtle"),
            graph_iri=graph_iri,
            mode="replace",
            shapes_graph=None,
            reduction_rule_id=None,
            conn=conn,
            client=client,
            shacl_required=settings.shacl_required,
            shacl_delta=settings.shacl_delta,
            animus=animus,
        )
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {
        "doc_iri": described.doc_iri,
        "graph": graph_iri,
        "replaced": len(existing) > 0,
        "triples": len(described.graph),
        "segments": len(dr.parse(body.databook).segments),
        "write": written,
    }
