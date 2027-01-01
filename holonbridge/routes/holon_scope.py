"""Shared route helpers for holon-scoped registries (holon catalog, Phase 6).

Named queries, rules and (later) triggers resolve a ``holon`` the same way and
run reads against its scope the same way, so the two checks live here once:

* :func:`holon_view` -- the registry sources for a holon and role, after the read
  gate (404 for an unknown holon, 403 for a restricted graph among the sources);
* :func:`scope_dataset` -- the SPARQL Protocol dataset a holon-scoped read runs
  against, refused off Fuseki and for a graph outside the scope.

A third, :func:`authorize_stored_query`, is for every route that runs a named query,
with a holon or without.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from .. import audit
from ..acl import analyse_graph_refs, holon_read_gate
from ..fuseki import FusekiError
from ..holon_registry import RegistryView, registry_view
from ..sparql_kind import classify
from ..trigger_authz import TriggerDenied, authorize_reads, authorize_stored_update


async def holon_view(
    holon: str,
    conn,
    client,
    animus,
    *,
    role: str,
    dataset_graph: str | None = None,
) -> RegistryView:
    """The registry sources for ``holon`` (IRI or slug) and ``role``, after the
    read gate: 404 for a name no catalogued holon has, 403 when a source graph
    belongs to a restricted holon the caller may not read. The gate runs on every
    request, not once per cached load -- it must never be a minute stale."""
    try:
        view = await registry_view(client, conn, holon, role, dataset_graph=dataset_graph)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    if view is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"error": "unknown_holon", "message": f"no catalogued holon {holon!r}"},
        )

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    denied = await holon_read_gate(
        query_fn, conn.holons_graph, person=animus.person, graphs=view.graphs
    )
    if denied is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=denied.reason)
    return view


async def scope_dataset(
    view: RegistryView, graph: str | None, target: str | None, conn, client, animus
) -> dict[str, object]:
    """The dataset a holon-scoped read runs against: the holon's own graphs and the
    ones it references, as SPARQL Protocol parameters, so the query cannot see
    anything else. An explicit ``graph`` must lie inside that scope (400
    otherwise); ``target`` (a query's own ``targetGraph``) is used as the default
    graph only when it does, and the default otherwise is the whole scope less its
    evidence graphs, which stay readable by name. A store that cannot take dataset parameters is refused rather than run dataset-wide,
    and a caller who may not read a restricted graph in the scope gets 403."""
    if getattr(conn, "store_kind", "fuseki") != "fuseki":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "holon_scope_unsupported",
                "message": "holon-scoped queries need Fuseki's dataset parameters; this store cannot take them",
            },
        )
    scope = view.holon.scope_graphs()
    if graph is not None and graph not in scope:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "graph_outside_holon",
                "message": f"{graph} is not one of {view.holon.holon}'s graphs or references",
            },
        )

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    denied = await holon_read_gate(query_fn, conn.holons_graph, person=animus.person, graphs=scope)
    if denied is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=denied.reason)
    chosen = graph or (target if target in scope else None)
    default = (chosen,) if chosen else view.holon.default_graphs()
    return {"default_graphs": default, "named_graphs": scope}


async def authorize_stored_query(
    query, sparql: str, conn, client, animus, *, default_graph: str | None = None, scope_graphs=()
) -> None:
    """Refuse (401/403) unless the caller may run ``query``, bound as ``sparql``: read all that it
    reads or, for an update, what :func:`trigger_authz.authorize_stored_update` asks.
    ``default_graph`` and ``scope_graphs`` are the dataset it runs against."""

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    analysis = analyse_graph_refs(sparql)
    graphs = {*(analysis.all_refs if analysis else ()), *scope_graphs}
    update = classify(sparql) == "update"
    if default_graph and not update:
        graphs.add(default_graph)
    audit.annotate(graphs=sorted(graphs))
    try:
        if update:
            await authorize_stored_update(query_fn, conn, animus.person, query=query, sparql=sparql)
            return
        await authorize_reads(
            query_fn, conn, animus.person, label="query", ident=query.id, sparql=sparql,
            default_graph=default_graph, scope_graphs=scope_graphs,
        )
    except TriggerDenied as exc:
        audit.annotate(reason=exc.reason)
        raise HTTPException(exc.status, detail=exc.detail) from exc
    if audit.foreign_user_graphs(graphs, conn.person_slug(animus.person)):
        audit.annotate(
            security_read=True, reason="read of another person's private persona graph"
        )
