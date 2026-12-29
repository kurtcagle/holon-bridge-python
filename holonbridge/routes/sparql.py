"""SPARQL routes.

SELECT and CONSTRUCT go to the query endpoint; UPDATE goes to the update
endpoint. They are deliberately separate routes rather than one sniffing
handler -- routing an UPDATE to ``/query`` is the usual cause of an
otherwise inexplicable 400.

CHANGED 2026-08-15: every handler now depends on ``AnimusDep`` and gates on
every graph the query or update actually references, not on the ``graph``
field alone -- that field only chooses the default graph (it becomes
``default-graph-uri`` for Fuseki); it is never an access boundary. A request
whose ``GRAPH <...>`` clauses live entirely inside the query text was
already reaching graphs the ``graph`` field said nothing about; the check
below is against ``extract_graph_refs``, which reads the same thing Fuseki
itself would execute. A query that cannot be parsed is denied, not treated
as though it referenced nothing -- see ``holonbridge.acl.authorize_query``.

Reads and writes are checked differently on purpose, matching the
read/write asymmetry in the ACL architecture DataBook: a read may be
covered by a Role's ReadGrant; a write is never covered by a Role at all,
regardless of what that Role grants for reads, and needs its own explicit
``holon:grantsWrite`` on every graph the update touches.

CHANGED 2026-09-30 (audit): each handler also hands the graphs it touched,
a digest of an update's text (never the text), and the reason for any
refusal to ``holonbridge.audit.annotate``. A read of *another person's*
private persona graph -- whether allowed by a delegation, an admin bypass
or a persona-wide ReadGrant -- is flagged as a security read, so it is
recorded at the ``standard`` audit level.

CHANGED 2026-09-30 (graph-reference hardening): update authorisation moved
into ``acl.authorize_update`` and the graph analysis behind both checks was
rewritten. The old check saw only ``GRAPH <iri>`` and INSERT/DELETE quads, so
an update or query reached "references no graph" -- and was allowed -- through
``GRAPH ?g`` (however ``?g`` was bound), FROM/FROM NAMED, WITH, USING, and
DROP/CLEAR/CREATE/COPY/MOVE/ADD/LOAD. A live test wrote to a graph with no
grant on it through ``INSERT { GRAPH ?g ... } WHERE { VALUES ?g { <g> } }``.
See ``acl.analyse_graph_refs`` and ``acl.authorize_update`` for the rules.

CHANGED 2026-12-29: the ``graph`` field is authorised as well as routed. It becomes
the query's default graph, so a query that names no graph reads it, and until now
nothing checked it.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .. import audit
from .. import holon_catalog as hc
from ..acl import analyse_graph_refs, authorize_query, authorize_update
from ..deps import AnimusDep, ClientDep, ConnDep
from ..fuseki import JSONLD, FusekiError
from ..jsonld import JsonLdError, render, settings_for, to_http
from ..structural_freeze import check_structural
from ..touched import update_predicates, update_subjects, update_unreadable
from ..trigger_hook import after_write_update
from ..sparql_kind import classify

router = APIRouter(prefix="/sparql", tags=["sparql"])


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1)
    graph: str | None = Field(
        default=None, description="restrict to this named graph as default graph"
    )
    holon: str | None = Field(
        default=None,
        description=(
            "IRI or slug of a catalogued holon. The query then runs against that holon "
            "alone: its own active graphs and the graphs it references. A query that "
            "names no graph reads their merge, and GRAPH <g> over any other graph "
            "matches nothing. With graph, graph must be one of them and becomes the "
            "default graph. Fuseki only."
        ),
    )


class ConstructRequest(QueryRequest):
    format: Literal["turtle", "json-ld"] = Field(
        default="turtle", description="serialisation of the result"
    )
    jsonld_form: Literal["compact", "expanded"] = Field(
        default="compact",
        description=(
            "for format=json-ld: compact (the result's prefixes as the @context) "
            "or expanded (full IRIs, no @context)"
        ),
    )


class UpdateRequest(BaseModel):
    update: str = Field(..., min_length=1)


def _guard(text: str, *, expect_update: bool) -> None:
    """Refuse the endpoint mix-up that produces an unhelpful 400 from Jena."""
    kind = classify(text)
    if kind == "unknown":
        return  # let Jena be the authority on anything this cannot read
    if expect_update and kind == "read":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="this is a read query; use /sparql/select or /sparql/construct",
        )
    if not expect_update and kind == "update":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="this is an update; use /sparql/update",
        )


async def _holon_scope(
    body: QueryRequest, conn: ConnDep, client: ClientDep
) -> tuple[dict[str, object], tuple[str, ...]]:
    """The dataset parameters for a ``holon``-scoped query, and the graphs they name.

    ``({}, ())`` when no holon is named, so a plain request is exactly what it was.
    404 for a holon that is not catalogued; 400 for a ``graph`` outside the holon's
    scope, or on a store that cannot take dataset parameters (a scoped query that
    silently ran dataset-wide would be a leak, so it is refused instead)."""
    if not body.holon:
        return {}, ()
    if getattr(conn, "store_kind", "fuseki") != "fuseki":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "holon_scope_unsupported",
                "message": "holon-scoped queries need Fuseki's dataset parameters; this store cannot take them",
            },
        )
    try:
        entry = await hc.resolve(client, conn, body.holon)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    if entry is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"error": "unknown_holon", "message": f"no catalogued holon {body.holon!r}"},
        )
    graphs = entry.scope_graphs()
    if body.graph is not None and body.graph not in graphs:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "graph_outside_holon",
                "message": f"{body.graph} is not one of {entry.holon}'s graphs or references",
            },
        )
    default = (body.graph,) if body.graph else entry.default_graphs()
    return {"default_graphs": default, "named_graphs": graphs}, graphs


async def _authorize_read(
    text: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    scope_graphs: tuple[str, ...] = (),
    graph: str | None = None,
) -> None:
    """``graph`` is the request's own default graph, when no holon scopes it."""

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    decision = await authorize_query(
        query_fn,
        conn.holons_graph,
        person=animus.person,
        sparql_text=text,
        persona_of_graph=conn.persona_for_graph,
        **({"scope_graphs": scope_graphs} if scope_graphs else {}),
        **({"default_graph": graph} if graph else {}),
    )
    analysis = analyse_graph_refs(text)
    refs = (analysis.all_refs if analysis else frozenset()) | ({graph} if graph else frozenset())
    audit.annotate(graphs=sorted({*refs, *scope_graphs}))
    if not decision.allowed:
        audit.annotate(reason=decision.reason)
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=decision.reason)
    if animus.person and audit.foreign_user_graphs(refs, conn.person_slug(animus.person)):
        audit.annotate(
            security_read=True, reason="read of another person's private persona graph"
        )


async def _authorize_write(text: str, conn: ConnDep, client: ClientDep, animus: AnimusDep) -> None:
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")

    analysis = analyse_graph_refs(text)
    if analysis is not None:
        audit.annotate(graphs=sorted(analysis.all_refs))

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    decision = await authorize_update(
        query_fn, conn.holons_graph, person=animus.person, sparql_text=text
    )
    if not decision.allowed:
        audit.annotate(reason=decision.reason)
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=decision.reason)


@router.post("/select")
async def select(
    body: QueryRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    _guard(body.query, expect_update=False)
    scope, scope_graphs = await _holon_scope(body, conn, client)
    await _authorize_read(
        body.query, conn, client, animus, scope_graphs, None if scope else body.graph
    )
    try:
        if scope:
            return await client.select(conn, body.query, **scope)
        return await client.select(conn, body.query, default_graph=body.graph)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc


@router.post("/construct", response_class=PlainTextResponse)
async def construct(
    body: ConstructRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    request: Request,
) -> Response:
    """CONSTRUCT/DESCRIBE, as Turtle (default) or JSON-LD.

    The query is authorised before any serialisation work, and a JSON-LD
    request changes only how the result is written, never what it contains.
    """
    _guard(body.query, expect_update=False)
    scope, scope_graphs = await _holon_scope(body, conn, client)
    await _authorize_read(
        body.query, conn, client, animus, scope_graphs, None if scope else body.graph
    )
    dataset = scope or {"default_graph": body.graph}
    try:
        rendered = await render(
            lambda: client.construct(conn, body.query, **dataset),
            lambda: client.construct(conn, body.query, accept=JSONLD, **dataset),
            fmt=body.format,
            form=body.jsonld_form,
            settings=settings_for(request),
        )
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    except JsonLdError as exc:
        raise to_http(exc) from exc
    headers = {"X-JSONLD-Engine": rendered.engine} if rendered.engine else None
    # Turtle keeps the content type this route has always returned (text/plain).
    media = rendered.media_type if body.format == "json-ld" else "text/plain"
    return PlainTextResponse(rendered.text, media_type=media, headers=headers)


@router.post("/update")
async def update(
    body: UpdateRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    _guard(body.update, expect_update=True)
    digest, size = audit.payload_digest(body.update)
    audit.annotate(payload_hash=digest, payload_bytes=size)
    await _authorize_write(body.update, conn, client, animus)
    # Only the subjects the update names outright can be checked; one taken from its
    # WHERE clause, or a whole-graph operation, cannot (see structural_freeze).
    subjects, _complete = update_subjects(body.update)
    unreadable = update_unreadable(body.update)
    await check_structural(
        client,
        conn,
        subjects=None if unreadable else subjects,
        predicates=update_predicates(body.update),
        raw_text=body.update,
    )
    try:
        await client.update(conn, body.update)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    await after_write_update(client, conn, body.update, source="POST /sparql/update")
    return {"ok": True, "dataset": conn.dataset}
