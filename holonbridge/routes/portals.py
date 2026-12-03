"""Portal routes: register, list, change status, delete, and cross.

A portal (:mod:`holonbridge.portal`) is a door between two holons. These routes
are the HTTP side of it.

Access
------

* **Registering, changing status:** ``check_write`` on the portals graph.
  Registering also needs the caller to be able to *read* what the lock and
  effect queries read (the bridge evaluates them later, on callers' behalf, so
  a portal must not be a way to read what the person who made it could not).
* **Deleting:** ``check_replace`` on the portals graph, as for a named query.
  Deleting a portal frees its position property: fluents of that property may
  again be changed directly.
* **Crossing:** the same three write grants as ``POST /fluent/update`` (events,
  scene, sequences), plus read access to the lock and effect queries. Who may
  cross is otherwise a matter for the lock query, which receives the traveller as
  ``focus``. The ledger attributes the crossing to the caller, never to a name in
  the request.

Reading (``GET``) needs an identity but no grant, like the other registries.

CHANGED 2026-12-03 (holon catalog, Phase 6d): every route takes a ``holon`` (IRI or slug
of a catalogued holon; a query parameter, or a body field where there is a body). A
holon's portals live in the ``reactor`` graphs it owns, beside its rules and triggers.
Listing shows the merged view (own graphs, then referenced ones, then the dataset's
``portals``). Register writes into the holon's first own reactor graph under
``{holon}:portal:{id}`` (409 ``no_registry_graph`` when it owns none), looks the lock and
effect up in the holon's merged named-query registry, and needs ``boundary_shapes`` to be
a graph in the holon's scope (400 ``graph_outside_holon``). Status and delete act only on
a portal in an own graph (409 ``not_own_registry``). Traverse finds the portal in the
merged registry (an inherited one can be crossed through the holon), runs its lock and
effect over the holon's scope, and reads and writes the traveller's position through the
holon's fluent graphs, needing the write grants of ``POST /fluent/update`` with ``holon``.
Everything that names no holon is the dataset registry it always was.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from .. import audit
from .. import delegation as dg
from ..acl import check_write
from ..deps import AnimusDep, ClientDep, ConnDep, SettingsDep
from .. import holon_catalog as hc
from ..fluent import FluentGraphs
from ..fluent_trigger_action import FluentActionInvalid, bind_action
from ..fuseki import FusekiError
from ..holon_registry import RegistryView
from ..named_queries import load_holon_named_queries, load_named_queries
from ..portal import (
    PORTAL_STATUSES,
    Portal,
    PortalError,
    deletion_update,
    load_holon_portals,
    load_portals,
    portal_node,
    registration_update,
    render_portal_turtle,
    status_update,
    traverse,
)
from ..sequence import SequenceError
from ..trigger_authz import PROBE_FOCUS, TriggerDenied, authorize_reads, require_grant
from .holon_scope import holon_view, scope_dataset

router = APIRouter(tags=["portals"])


class RegisterPortalRequest(BaseModel):
    id: str = Field(..., min_length=1, description="short name; letters, digits, _ . -")
    from_holon: str = Field(..., alias="from", description="IRI of the holon a traveller leaves")
    to_holon: str = Field(..., alias="to", description="IRI of the holon it arrives in")
    position_property: str = Field(
        ...,
        description="IRI of the holon:FluentProperty whose fluent says where a traveller is. "
        "Once this portal exists, fluents of this property change only by crossing a portal.",
    )
    lock: str | None = Field(
        default=None,
        description="id of a named SELECT, bound to the traveller as 'focus'. Open when it returns "
        "a row (and, if the row has ?open or ?allowed, that is not false). A ?reason column is "
        "passed back to the caller when the door is shut.",
    )
    effect: str | None = Field(
        default=None,
        description="id of a named SELECT, bound to the traveller, whose rows (?fluent ?value "
        "[?operation ?isIri ?assertedAt ?description]) are applied in the same transaction as the move.",
    )
    boundary_shapes: str | None = Field(
        default=None,
        description="IRI of a graph of SHACL shapes the traveller's payload must satisfy to cross.",
    )
    status: str = Field(default="Active", pattern="^(Active|Suspended)$")
    label: str | None = None
    description: str | None = None
    holon: str | None = Field(
        default=None,
        description="IRI or slug of a catalogued holon: register into its own reactor graph, "
        "resolving the lock and effect through its named queries",
    )

    model_config = {"populate_by_name": True}


class StatusRequest(BaseModel):
    status: str = Field(..., pattern="^(Active|Suspended)$")
    holon: str | None = Field(
        default=None, description="IRI or slug of a catalogued holon that owns the portal"
    )


class TraverseRequest(BaseModel):
    traveller: str = Field(..., min_length=1, description="IRI of the holon crossing")
    payload: str | None = Field(
        default=None,
        description="Turtle describing the traveller, checked against the portal's boundary shapes "
        "(required if it has any).",
    )
    asserted_datetime: datetime | None = Field(
        default=None, description="Valid time of the crossing; defaults to now. See /fluent/update."
    )
    description: str | None = None
    asserted_by: str | None = Field(
        default=None, description="Ignored unless it names the authenticated person."
    )
    holon: str | None = Field(
        default=None,
        description="IRI or slug of a catalogued holon: find the portal in its registry, run the "
        "lock and effect over its graphs, and cross through its fluent graphs",
    )


# --- helpers -------------------------------------------------------------------


def _identified(animus) -> str:
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    return animus.person


def _query_fn(client, conn):
    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    return query_fn


def _denied(exc: TriggerDenied) -> HTTPException:
    if exc.status in (401, 403):
        audit.annotate(reason=exc.reason)
    return HTTPException(exc.status, detail=exc.detail)


def _portal_error(exc: PortalError) -> HTTPException:
    if exc.status in (401, 403):
        audit.annotate(reason=exc.message)
    return HTTPException(exc.status, detail=exc.as_dict())


def _safe(value: str, what: str) -> str:
    try:
        return dg.safe_iri(value)
    except dg.DelegationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"{what}: {exc}") from exc


def _not_found(portal_id: str, available: list[str]) -> HTTPException:
    return HTTPException(
        status.HTTP_404_NOT_FOUND,
        detail={"error": "unknown_portal", "id": portal_id, "available": sorted(available)},
    )


async def _authorize_query_reads(conn, client, person: str, queries, *, label: str, ident: str | None) -> list[str]:
    """The caller must be able to read what the named query reads. Returns warnings."""
    if not ident:
        return []
    named = queries.by_id(ident)
    if named is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"error": f"unknown_{label}", "id": ident, "available": sorted(q.id for q in queries.queries)},
        )
    try:
        sparql = bind_action(named, PROBE_FOCUS)
    except FluentActionInvalid as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail={"error": f"{label}_not_bindable", "message": str(exc)}
        ) from exc
    try:
        await authorize_reads(_query_fn(client, conn), conn, person, label=label, ident=ident, sparql=sparql)
    except TriggerDenied as exc:
        raise _denied(exc) from exc
    warnings = []
    if "focus" not in named.declared:
        warnings.append(
            f"{label} query {ident!r} declares no 'focus' parameter, so it is not bound to the "
            "traveller and gives the same answer for everyone"
        )
    return warnings


async def _holon_view(holon: str, conn, client, animus) -> RegistryView:
    """The holon's portal registry sources, after the read gate. Its portals share the
    ``reactor`` role with its rules and triggers; the dataset's ``portals`` come last."""
    return await holon_view(
        holon, conn, client, animus, role="reactor", dataset_graph=conn.graph("portals")
    )


async def _registry(conn, client, animus, holon: str | None):
    """``(PortalLoadResult, RegistryView | None)``: the dataset registry when no holon
    is named (exactly as before), otherwise the holon's merged one."""
    if not holon:
        return await load_portals(client, conn), None
    view = await _holon_view(holon, conn, client, animus)
    return await load_holon_portals(client, conn, view.graphs), view


async def _queries(conn, client, animus, holon: str | None):
    """The named queries a portal's lock and effect are looked up in: the dataset's, or
    the holon's merged registry."""
    if not holon:
        return await load_named_queries(client, conn)
    view = await holon_view(holon, conn, client, animus, role="named-query")
    return await load_holon_named_queries(client, conn, view.graphs)


def _own_portal(portal: Portal, view: RegistryView) -> None:
    """A holon changes only portals in graphs it owns; an inherited one is changed where
    it lives."""
    if portal.registry not in view.own_graphs:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "error": "not_own_registry",
                "message": (
                    f"{portal.id!r} comes from <{portal.registry}>, which {view.holon.holon} "
                    "does not own; change it there"
                ),
            },
        )


async def _holon_fluent_graphs(view: RegistryView, conn) -> FluentGraphs:
    try:
        return FluentGraphs.for_holon(conn, view.holon)
    except hc.CatalogError as exc:
        raise HTTPException(exc.status, detail={"error": exc.code, "message": str(exc)}) from exc


# --- registry ------------------------------------------------------------------


@router.get("/portals")
async def list_portals(
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    portal_status: str | None = None,
    holon: Annotated[str | None, Query(description="IRI or slug of a catalogued holon")] = None,
) -> dict:
    _identified(animus)
    result, view = await _registry(conn, client, animus, holon)
    portals = [p for p in result.portals if portal_status is None or p.status == portal_status]
    envelope: dict = {
        "dataset": conn.dataset,
        "graph": conn.graph("portals"),
        "count": len(portals),
        "statuses": list(PORTAL_STATUSES),
        "portals": [p.as_dict() for p in portals],
        "warnings": result.warnings,
    }
    if view is not None:
        envelope["holon"] = view.holon.holon
        envelope["registries"] = [{"graph": s.graph, "origin": s.origin} for s in view.sources]
        for entry, portal in zip(envelope["portals"], portals):
            entry["registry"] = portal.registry
            entry["owned"] = portal.registry in view.own_graphs
    return envelope


@router.get("/portal/{portal_id}")
async def get_portal(
    portal_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    holon: Annotated[str | None, Query(description="IRI or slug of a catalogued holon")] = None,
) -> dict:
    _identified(animus)
    result, view = await _registry(conn, client, animus, holon)
    portal = result.by_id(portal_id)
    if portal is None:
        raise _not_found(portal_id, [p.id for p in result.portals])
    if view is None:
        return portal.as_dict()
    return {
        **portal.as_dict(),
        "registry": portal.registry,
        "owned": portal.registry in view.own_graphs,
        "holon": view.holon.holon,
    }


@router.post("/portal")
async def register_portal(
    body: RegisterPortalRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    person = _identified(animus)
    registry = conn.graph("portals")
    view: RegistryView | None = None
    existing: Portal | None = None
    node = ""
    if body.holon:
        view = await _holon_view(body.holon, conn, client, animus)
        if not view.own_graphs:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "error": "no_registry_graph",
                    "message": (
                        f"{view.holon.holon} owns no reactor graph; add one with "
                        "add_holon_graph (role 'reactor') first"
                    ),
                },
            )
        if body.boundary_shapes and body.boundary_shapes not in view.holon.scope_graphs():
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "graph_outside_holon",
                    "message": f"{body.boundary_shapes} is not one of {view.holon.holon}'s graphs "
                    "or references",
                },
            )
        # An id this holon already registers is overwritten where it is; a new one goes
        # into the first own graph. An inherited or dataset portal of the same id is
        # left alone: the holon's own shadows it.
        registry = view.own_graphs[0]
        node = f"{view.holon.holon}:portal:{body.id}"
        found = (await load_holon_portals(client, conn, view.graphs)).by_id(body.id)
        if found is not None and found.registry in view.own_graphs:
            existing = found
            registry = found.registry  # type: ignore[assignment]
    try:
        await require_grant(_query_fn(client, conn), conn, person, registry)
    except TriggerDenied as exc:
        raise _denied(exc) from exc

    queries = await _queries(conn, client, animus, body.holon)
    warnings = await _authorize_query_reads(conn, client, person, queries, label="lock", ident=body.lock)
    warnings += await _authorize_query_reads(conn, client, person, queries, label="effect", ident=body.effect)

    node = node or portal_node(conn, body.id)
    try:
        turtle = render_portal_turtle(
            node=node,
            portal_id=body.id,
            from_holon=body.from_holon,
            to_holon=body.to_holon,
            position_property=body.position_property,
            lock=body.lock,
            effect=body.effect,
            boundary_shapes=body.boundary_shapes,
            status=body.status,
            label=body.label,
            description=body.description,
            registered_by=person,
            registered_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    except PortalError as exc:
        raise _portal_error(exc) from exc

    update = registration_update(registry, node, turtle)
    if existing is not None and existing.iri != node:
        # Hand-authored under another IRI: replace it, so the id stays unique.
        update = f"{deletion_update(registry, existing.iri)} ;\n{update}"

    audit.annotate(graphs=[registry])
    try:
        await client.update(conn, update)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    return {
        "ok": True,
        "id": body.id,
        "iri": node,
        "graph": registry,
        "status": body.status,
        "warnings": warnings,
        **({"holon": view.holon.holon} if view is not None else {}),
    }


@router.post("/portal/{portal_id}/status")
async def set_portal_status(
    portal_id: str, body: StatusRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    person = _identified(animus)
    registry = conn.graph("portals")
    if not body.holon:
        try:
            await require_grant(_query_fn(client, conn), conn, person, registry)
        except TriggerDenied as exc:
            raise _denied(exc) from exc

    result, view = await _registry(conn, client, animus, body.holon)
    portal = result.by_id(portal_id)
    if portal is None:
        raise _not_found(portal_id, [p.id for p in result.portals])
    if view is not None:
        _own_portal(portal, view)
        registry = portal.registry  # type: ignore[assignment]
        try:
            await require_grant(_query_fn(client, conn), conn, person, registry)
        except TriggerDenied as exc:
            raise _denied(exc) from exc

    audit.annotate(graphs=[registry])
    try:
        await client.update(conn, status_update(registry, portal.iri, body.status))
    except PortalError as exc:
        raise _portal_error(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {
        "ok": True,
        "id": portal_id,
        "status": body.status,
        **({"holon": view.holon.holon} if view is not None else {}),
    }


@router.delete("/portal/{portal_id}")
async def delete_portal(
    portal_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    holon: Annotated[str | None, Query(description="IRI or slug of a catalogued holon")] = None,
) -> dict:
    """Remove a portal. Fluents of its position property become directly writable
    again (unless another portal governs the same property). Past crossings stay in
    the ledger. With ``holon``, only a portal in a graph the holon owns."""
    person = _identified(animus)
    registry = conn.graph("portals")
    if not holon:
        try:
            await require_grant(_query_fn(client, conn), conn, person, registry, replace=True)
        except TriggerDenied as exc:
            raise _denied(exc) from exc

    result, view = await _registry(conn, client, animus, holon)
    portal = result.by_id(portal_id)
    if portal is None:
        raise _not_found(portal_id, [p.id for p in result.portals])
    if view is not None:
        _own_portal(portal, view)
        registry = portal.registry  # type: ignore[assignment]
        try:
            await require_grant(_query_fn(client, conn), conn, person, registry, replace=True)
        except TriggerDenied as exc:
            raise _denied(exc) from exc

    audit.annotate(graphs=[registry])
    try:
        await client.update(conn, deletion_update(registry, portal.iri))
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {"ok": True, "id": portal_id, "graph": registry}


# --- crossing ------------------------------------------------------------------


@router.post("/portal/{portal_id}/traverse")
async def traverse_portal(
    portal_id: str,
    body: TraverseRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    settings: SettingsDep,
) -> dict:
    """Cross a portal. The order of checks, and why, is in :mod:`holonbridge.portal`."""
    person = _identified(animus)
    traveller = _safe(body.traveller, "traveller")

    if body.asserted_by is not None and body.asserted_by != person:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="asserted_by is set from your authenticated identity; omit it, or name yourself.",
        )

    result, view = await _registry(conn, client, animus, body.holon)
    portal: Portal | None = result.by_id(portal_id)
    if portal is None:
        raise _not_found(portal_id, [p.id for p in result.portals])

    fluent_graphs: FluentGraphs | None = None
    scope: dict | None = None
    if view is not None:
        # The holon's own ledger and scene graphs, the refusal off Fuseki, and the read
        # gate over the whole scope the lock and effect will run against.
        fluent_graphs = await _holon_fluent_graphs(view, conn)
        scope = await scope_dataset(view, None, None, conn, client, animus)
        graphs = [fluent_graphs.ledger, fluent_graphs.scene, conn.graph("sequences")]
    else:
        graphs = [conn.graph("events"), conn.scene_graph, conn.graph("sequences")]
    digest, size = audit.payload_digest(json.dumps(body.model_dump(mode="json"), sort_keys=True))
    audit.annotate(graphs=graphs, payload_hash=digest, payload_bytes=size)

    query_fn = _query_fn(client, conn)
    for graph in graphs:
        decision = await check_write(query_fn, conn.holons_graph, person=person, target=graph)
        audit.annotate(authorised_by=decision.matched_grant, authorised_reason=decision.reason)
        if not decision.allowed:
            detail = f"{decision.reason} (graph: {graph})"
            audit.annotate(reason=detail)
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=detail)

    queries = await _queries(conn, client, animus, body.holon)
    await _authorize_query_reads(conn, client, person, queries, label="lock", ident=portal.lock or None)
    await _authorize_query_reads(conn, client, person, queries, label="effect", ident=portal.effect or None)

    try:
        crossing = await traverse(
            client,
            conn,
            portal,
            traveller=traveller,
            asserted_by=person,
            payload_turtle=body.payload,
            asserted_datetime=_as_utc(body.asserted_datetime),
            description=body.description,
            gate_scope=settings.fluent_gate_scope,
            graphs=fluent_graphs,
            queries=queries if view is not None else None,
            scope=scope,
        )
    except PortalError as exc:
        raise _portal_error(exc) from exc
    except SequenceError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail={"error": "sequence_contention", "message": str(exc)}
        ) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    arrived = crossing.destination or portal.to_holon
    redirect = {"redirectedFrom": portal.to_holon} if arrived != portal.to_holon else {}
    return {
        "ok": True,
        "portal": portal.id,
        "traveller": traveller,
        "from": portal.from_holon,
        "to": arrived,
        **redirect,
        "transaction": crossing.transaction.transaction,
        "effectsApplied": crossing.effects_applied,
        "assertedBy": person,
        **({"holon": view.holon.holon} if view is not None else {}),
        "updates": [
            {
                "fluent": r.fluent,
                "operation": r.operation.value,
                "oldValue": None if r.old_value is None else r.old_value.lexical,
                "newValue": r.new_value.lexical,
                "assertion": r.assertion_iri,
            }
            for r in crossing.transaction.results
        ],
    }


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
