"""Fluent-update routes.

CHANGED 2026-09-30: both routes now require an identity, and the update route
enforces write access. Before this, ``POST /fluent/update`` depended only on
the connection: anyone holding the shared bearer token could write a fluent's
new value into the scene graph and append to the events ledger, with no
grant, no identity, and a free-text ``asserted_by`` that the ledger then
recorded as fact. It also interpolated ``fluent``, ``asserted_by`` and an
IRI-valued ``value`` into SPARQL unescaped.

- **Identity.** ``AnimusDep`` on both routes. A missing or unresolvable
  identity is a 401 like every other gated route.
- **Authorisation.** One update writes *three* graphs -- the events ledger,
  the scene graph, and (through ``sequence.mint``) the sequences graph -- so
  the caller needs an explicit ``holon:grantsWrite`` on each, checked with
  ``acl.check_write`` before anything runs. Admins pass, as everywhere. The
  model is graph-level. The one exception is a ``holon:FluentGrant``
  (:mod:`holonbridge.fluent_grants`): a live grant covering every fluent in the
  request is accepted instead of the graph grants, for a dataset-wide write only a
  grant made dataset-wide, for a write with ``holon`` only a grant made for that holon.
- **Attribution.** ``asserted_by`` is set from the authenticated person, not
  taken from the request. A request that names a *different* person is refused
  (400) rather than silently overridden, so a spoof attempt is visible. To
  assert as someone else, an admin uses ``act_as``, which the audit log records
  with both identities.
- **Injection.** ``fluent``, an IRI-valued ``value``, and the path parameter of
  the ``prior`` route are validated with ``delegation.safe_iri`` before they
  reach any generated SPARQL. Authorising the request cannot protect against
  text that changes the *shape* of the statement that is then run, so this is
  a separate check, and it applies to the read route too (an unescaped path
  parameter there could otherwise reach graphs the ACL never looked at).

The audit middleware records a fluent update like any mutation; the graphs,
authority and a payload digest are attached here.

CHANGED 2026-09-30 (sequence contention): ``sequence.mint`` raises
``SequenceError`` when it runs out of retries under contention, and this route
did not catch it, so a caller who lost that many races got a bare 500 with no
explanation. ``POST /sequence/mint`` has always mapped the same error to a 409.
This route now does too, with the same ``error``/``message`` body the other
fluent refusals use. Nothing of the transition was written (an attempt that
loses writes neither half of it), so the caller can simply retry.

CHANGED 2026-12-02 (holon catalog, Phase 4): both update routes and the prior-value
route take an optional ``holon`` (IRI or slug). Naming a catalogued holon writes its
fluents in the holon's own graphs -- the ledger entry into its first active ``fluent``
graph, the current value into its first active ``scene`` graph -- and the caller needs a
write grant on those two graphs (or a holon-level grant) plus ``sequences``. A holon that
is not catalogued is a 404, and one with no active graph for a role is refused (409); a
write is never redirected to a dataset-wide graph. The portal-governance check reads the
fluent's declaration from the holon's graphs, so a portal still governs it. Without
``holon`` nothing changes.

CHANGED 2026-11-17: both update routes also refuse a fluent whose holder is
Inactive or Tombstoned (409 ``holon_inactive``), and a holon's lifecycle fluent
itself (409 ``lifecycle_governed``). See :mod:`holonbridge.lifecycle`.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from .. import audit
from .. import delegation as dg
from ..acl import check_write
from .. import fluent_grants as fgrants
from ..deps import AnimusDep, ClientDep, ConnDep, SettingsDep
from .. import holon_catalog as hc
from ..fluent import (
    FluentError,
    FluentGraphs,
    FluentUpdateResult,
    Operation,
    TypedValue,
    prior_value,
    update_fluent,
)
from ..fluent_transaction import MAX_OPS, FluentOp, update_fluents
from ..fuseki import FusekiError
from ..lifecycle import write_block
from ..portal import governing_portals, portal_governed_message, portal_registry_graphs
from ..sequence import SequenceError

router = APIRouter(prefix="/fluent", tags=["fluent"])


class UpdateFluentRequest(BaseModel):
    fluent: str = Field(..., min_length=1, description="IRI of the holon:Fluent to update")
    operation: Operation
    value: Any = None
    is_iri: bool = False
    asserted_by: str | None = Field(
        default=None,
        description=(
            "Ignored unless it names the authenticated person. The ledger "
            "attributes every transition to the caller; this field exists only "
            "so older clients that send their own IRI keep working."
        ),
    )
    description: str | None = None
    holon: str | None = Field(
        default=None,
        description=(
            "IRI or slug of the catalogued holon the fluent belongs to. The change is then "
            "written in that holon's own graphs. Omit for a dataset-wide fluent."
        ),
    )
    asserted_datetime: datetime | None = Field(
        default=None,
        description=(
            "Valid time: when this was true in the world (ISO 8601). Defaults "
            "to now. Backdate it to record a fact that was true earlier than "
            "it was learnt; the bridge separately records when it was "
            "inserted (hevt:insertedAt), which this field cannot change. A "
            "timestamp with no timezone is read as UTC."
        ),
    )


def _result_dict(result: FluentUpdateResult) -> dict:
    return {
        "ok": True,
        "fluent": result.fluent,
        "operation": result.operation.value,
        "oldValue": (
            {"kind": result.old_value.kind, "value": result.old_value.lexical}
            if result.old_value
            else None
        ),
        "newValue": {"kind": result.new_value.kind, "value": result.new_value.lexical},
        "assertion": result.assertion_iri,
        "superseded": result.superseded,
        "sequenceId": result.sequence_id,
    }


def _as_utc(value: datetime | None) -> datetime | None:
    # A naive timestamp is read as UTC: stored assertedDateTime values are
    # timezone-aware, and SPARQL cannot reliably order a naive dateTime
    # against an aware one (see holon.py's as-of note).
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _safe(value: str, what: str) -> str:
    try:
        return dg.safe_iri(value)
    except dg.DelegationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"{what}: {exc}") from exc


async def _authorise(
    query_fn, conn, person: str, graphs: list[str], fluents: list[str], holon: str | None = None
) -> None:
    """Graph-level grants as before; failing that, a live ``holon:FluentGrant`` covering
    every fluent in the request (see :mod:`holonbridge.fluent_grants`).

    ``holon`` is the IRI of the holon the write goes through, ``None`` for a dataset-wide
    write. A grant covers only the scope it was made for: a dataset-wide grant never
    covers a write through a holon, and a holon's grant never covers a dataset-wide one
    or another holon's."""
    first_refusal: str | None = None
    for graph in graphs:
        decision = await check_write(query_fn, conn.holons_graph, person=person, target=graph)
        if decision.allowed:
            audit.annotate(authorised_by=decision.matched_grant, authorised_reason=decision.reason)
            continue
        first_refusal = first_refusal or f"{decision.reason} (graph: {graph})"
        break
    if first_refusal is None:
        return
    cover = await fgrants.find_cover(
        query_fn, conn.holons_graph, person=person, fluents=fluents, holon=holon
    )
    if cover:
        grants = sorted(set(cover.values()))
        # ``authorised_by`` is one IRI; a batch may be covered by several grants.
        audit.annotate(authorised_by=grants[0], authorised_reason="fluent grant: " + ", ".join(grants))
        return
    audit.annotate(reason=first_refusal)
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail=first_refusal)


async def _resolve_graphs(client, conn, holon: str | None) -> FluentGraphs | None:
    """The fluent graphs of ``holon``; ``None`` (dataset-wide) when no holon is named.

    404 for a holon that is not catalogued, and the catalog's own status for one that
    cannot take a write (no active graph for a role). Never a dataset-wide fallback."""
    if not holon:
        return None
    try:
        entry = await hc.resolve(client, conn, holon)
        if entry is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail={"error": "unknown_holon", "message": f"no catalogued holon {holon!r}"},
            )
        return FluentGraphs.for_holon(conn, entry)
    except hc.CatalogError as exc:
        raise HTTPException(
            exc.status, detail={"error": exc.code, "message": str(exc)}
        ) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc


@router.post("/update")
async def update(
    body: UpdateFluentRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    settings: SettingsDep,
) -> dict:
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    person = animus.person

    fluent = _safe(body.fluent, "fluent")
    value = body.value
    if body.is_iri:
        if not isinstance(value, str):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail="value: an IRI-valued update needs a string value"
            )
        value = _safe(value, "value")

    if body.asserted_by is not None and body.asserted_by != person:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=(
                "asserted_by is set from your authenticated identity; omit it, or name "
                "yourself. To assert as someone else, an admin uses act_as."
            ),
        )

    fluent_graphs = await _resolve_graphs(client, conn, body.holon)
    fg = fluent_graphs or FluentGraphs.legacy(conn)
    graphs = [fg.ledger, fg.scene, conn.graph("sequences")]
    digest, size = audit.payload_digest(json.dumps(body.model_dump(mode="json"), sort_keys=True))
    audit.annotate(graphs=graphs, payload_hash=digest, payload_bytes=size)

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    await _authorise(query_fn, conn, person, graphs, [fluent], fg.holon)

    governed = await governing_portals(
        client, conn, fluent, fg.state if fluent_graphs else None,
        await portal_registry_graphs(client, conn, body.holon),
    )
    if governed:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "error": "portal_governed",
                "message": portal_governed_message(fluent, governed),
                "portals": governed,
            },
        )
    blocked = await write_block(client, conn, fluent)
    if blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=blocked.detail())

    try:
        result = await update_fluent(
            client,
            conn,
            fluent=fluent,
            operation=body.operation,
            value=value,
            is_iri=body.is_iri,
            asserted_by=person,
            description=body.description,
            asserted_datetime=_as_utc(body.asserted_datetime),
            gate_scope=settings.fluent_gate_scope,
            **({"graphs": fluent_graphs} if fluent_graphs else {}),
        )
    except FluentError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"error": "fluent_error", "message": str(exc)},
        ) from exc
    except SequenceError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": "sequence_contention", "message": str(exc)},
        ) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    return {**_result_dict(result), "assertedBy": person}


class FluentOperationItem(BaseModel):
    fluent: str = Field(..., min_length=1)
    operation: Operation
    value: Any = None
    is_iri: bool = False
    description: str | None = None


class UpdateFluentsRequest(BaseModel):
    operations: list[FluentOperationItem] = Field(
        ...,
        min_length=1,
        max_length=MAX_OPS,
        description=(
            "Changes to apply together: all of them or none. One per fluent. Each is "
            "as for /fluent/update; they share the asserted_datetime and description below."
        ),
    )
    asserted_datetime: datetime | None = Field(
        default=None, description="Valid time for every member, as for /fluent/update."
    )
    description: str | None = Field(default=None, description="Recorded on the transaction and, unless a member has its own, on each entry.")
    holon: str | None = Field(
        default=None,
        description=(
            "IRI or slug of the catalogued holon every fluent here belongs to; the transaction is "
            "written in that holon's own graphs. Omit for dataset-wide fluents."
        ),
    )


@router.post("/update-many")
async def update_many(
    body: UpdateFluentsRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    settings: SettingsDep,
) -> dict:
    """Several fluent changes as one transaction: every one is applied, or none is.

    Needs the same three write grants as ``/fluent/update``. A fluent that is the
    position property of a portal cannot be changed here (cross the portal)."""
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    person = animus.person

    ops: list[FluentOp] = []
    for item in body.operations:
        value = item.value
        if item.is_iri:
            if not isinstance(value, str):
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, detail="value: an IRI-valued update needs a string value"
                )
            value = _safe(value, "value")
        ops.append(
            FluentOp(
                fluent=_safe(item.fluent, "fluent"),
                operation=item.operation,
                value=value,
                is_iri=item.is_iri,
                description=item.description,
            )
        )

    fluent_graphs = await _resolve_graphs(client, conn, body.holon)
    fg = fluent_graphs or FluentGraphs.legacy(conn)
    graphs = [fg.ledger, fg.scene, conn.graph("sequences")]
    digest, size = audit.payload_digest(json.dumps(body.model_dump(mode="json"), sort_keys=True))
    audit.annotate(graphs=graphs, payload_hash=digest, payload_bytes=size)

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    await _authorise(query_fn, conn, person, graphs, [op.fluent for op in ops], fg.holon)

    for op in ops:
        governed = await governing_portals(
            client, conn, op.fluent, fg.state if fluent_graphs else None,
            await portal_registry_graphs(client, conn, body.holon),
        )
        if governed:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "error": "portal_governed",
                    "message": portal_governed_message(op.fluent, governed),
                    "portals": governed,
                },
            )
        blocked = await write_block(client, conn, op.fluent)
        if blocked:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=blocked.detail())

    try:
        result = await update_fluents(
            client,
            conn,
            ops=ops,
            asserted_by=person,
            description=body.description,
            asserted_datetime=_as_utc(body.asserted_datetime),
            gate_scope=settings.fluent_gate_scope,
            **({"graphs": fluent_graphs} if fluent_graphs else {}),
        )
    except FluentError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail={"error": "fluent_error", "message": str(exc)}
        ) from exc
    except SequenceError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail={"error": "sequence_contention", "message": str(exc)}
        ) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    return {
        "ok": True,
        "transaction": result.transaction,
        "assertedBy": person,
        "updates": [_result_dict(r) for r in result.results],
    }


@router.get("/{fluent_id:path}/prior")
async def get_prior_value(
    fluent_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    holon: str | None = Query(
        default=None, description="IRI or slug of the catalogued holon the fluent belongs to."
    ),
) -> dict:
    """The value this fluent held immediately before its current one --
    what a caller building a 'revert' Set would read first.

    Reads org-level graphs (scene and events), which any identified caller may
    read, as with ``/sparql/select``. The path parameter is validated before it
    reaches the query."""
    fluent = _safe(fluent_id, "fluent")
    fluent_graphs = await _resolve_graphs(client, conn, holon)
    try:
        value = await prior_value(
            client, conn, fluent=fluent, **({"graphs": fluent_graphs} if fluent_graphs else {})
        )
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    if value is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"error": "no_prior_value", "fluent": fluent},
        )
    return {"fluent": fluent, "priorValue": {"kind": value.kind, "value": value.lexical}}
