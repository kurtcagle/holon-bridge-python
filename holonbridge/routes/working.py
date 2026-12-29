"""Working-store routes: copy a graph out, change it privately, push the changes back.

The local half (files, pyoxigraph, what changed) is ``working_store.py``. This half decides who
may do what, and is the only one that talks to Fuseki.

* **Administrators only.** Every route needs an admin or owner of the request's dataset, and is
  refused while acting as someone else: a store belongs to the person who signed in.
* **Access is checked on every use, per source dataset.** A store can hold copies from several
  datasets. Copies from one the caller no longer administers disappear from queries, comparisons
  and pushes, and block updates until they are discarded.
* **A push goes to where the copy came from,** whichever dataset the request names, and is
  recorded in that dataset's audit log.

A push passes the same gates as any other write (``check_write``, the structural freeze, SHACL,
triggers), but through its own function rather than ``ingest.write_turtle_to_graph``, because
that writes whole payloads and this sends only what changed. Two consequences:

* SHACL validates the graph the push would *leave behind*, not the added triples: a removal can
  break a shape as easily as an addition can. It runs whenever the dataset has shapes, even when
  ``SHACL_REQUIRED`` is off.
* The original is compared with the copy's base under the dataset's write lock. Some writers do
  not take that lock (``/sparql/update``, fluent updates), so one could still land between the
  comparison and the push. Sending only changed triples means it is not overwritten, which a
  whole-graph replace could not promise.

Fluent state (event, fluent and scene graphs) can be copied but not pushed: it changes through
``update_fluent``, which keeps the ledger.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from .. import audit, write_lock
from .. import holon_catalog as hc
from .. import shacl as shacl_mod
from ..acl import Animus, build_animus, check_write, is_admin, is_engine_graph
from ..conn import Conn, resolve_conn
from ..deps import AnimusDep, BanksDep, ClientDep, ConnDep, SettingsDep
from ..fuseki import FusekiError, FusekiTimeout
from ..ingest import (
    REPLACE_SHRINK_FLOOR,
    REPLACE_SHRINK_MIN_EXISTING,
    _count_triples,
    default_shapes_for,
)
from ..structural_freeze import check_structural
from ..trigger_hook import after_write
from ..working_store import (
    DEFAULT_INSTANCE,
    Changes,
    Owner,
    WorkingStoreError,
    WorkingStores,
    as_stored,
    parse_ntriples,
    same_graph,
    to_ntriples,
)
from .graphs import authorize_graph_read

log = logging.getLogger(__name__)
router = APIRouter(prefix="/working", tags=["working store"])

INSTANCE_HEADER = "x-holon-instance"
_STATE_ROLES = frozenset({"event", "fluent", "scene"})
_SAMPLE = 20


class CheckOutRequest(BaseModel):
    graph: str = Field(..., min_length=1, description="graph to copy, from the request's dataset")
    discard_changes: bool = Field(
        default=False, description="replace a copy even if it has changes that were never pushed"
    )


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1)


class UpdateRequest(BaseModel):
    update: str = Field(..., min_length=1)


class PushRequest(BaseModel):
    graph: str = Field(..., min_length=1)
    dry_run: bool = Field(default=False, description="run every check and write nothing")
    force_shrink: bool = Field(
        default=False,
        description="allow a push that leaves the graph with under 10% of its current triples",
    )


class DiscardRequest(BaseModel):
    graph: str | None = Field(default=None, description="omit, with everything=true, for all")
    everything: bool = False


# --- who is asking ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Caller:
    owner: Owner
    stores: WorkingStores
    conn: Conn
    animus: Animus
    request: Request
    client: Any
    settings: Any
    banks: Any

    async def run(self, fn, **kwargs):
        try:
            return await self.stores.run(self.owner, fn, **kwargs)
        except WorkingStoreError as exc:
            raise _http(exc) from exc

    async def source(self, bank: str, dataset: str) -> tuple[Conn, Animus] | None:
        """The caller's standing where a copy came from; ``None`` unless they administer it
        now. An unreachable store raises: "could not tell" is not "allowed"."""
        try:
            conn = resolve_conn(
                settings=self.settings, banks=self.banks, override=dataset, bank_name=bank
            )
        except (KeyError, ValueError):
            return None  # the bank is no longer configured
        if conn.dataset != dataset:
            return None  # dataset overrides are switched off
        if (conn.bank_name, conn.dataset) == (self.conn.bank_name, self.conn.dataset):
            return self.conn, self.animus  # already checked by the gate

        query_fn = _query_fn(self.client, conn)
        found = await build_animus(
            query_fn,
            conn.holons_graph,
            external_id=self.animus.external_id,
            external_id_type=self.animus.external_id_type,
        )
        if found.person is None or not await is_admin(
            query_fn, conn.holons_graph, person=found.person
        ):
            return None
        return conn, replace(found, real_person=found.person, real_person_label=found.person_label)

    async def hidden(self) -> frozenset[str]:
        """Copies from datasets the caller no longer administers."""
        sources = await self.run(lambda s: s.sources(), op="sources")
        barred = set()
        for bank, dataset in {(x["bank"], x["dataset"]) for x in sources.values()}:
            if await self.source(bank, dataset) is None:
                barred.add((bank, dataset))
        return frozenset(
            g for g, x in sources.items() if (x["bank"], x["dataset"]) in barred
        )


def _query_fn(client, conn: Conn):
    async def query_fn(query: str) -> dict:
        return await client.select(conn, query)

    return query_fn


def _http(exc: WorkingStoreError) -> HTTPException:
    return HTTPException(exc.status, detail=exc.detail())


def _backend(exc: FusekiError) -> HTTPException:
    return HTTPException(exc.status or 502, detail=exc.as_dict())


def _refuse(code: int, error: str, message: str, **extra: Any) -> HTTPException:
    audit.annotate(reason=error)
    return HTTPException(code, detail={"error": error, "message": message, **extra})


async def _gate(
    request: Request, conn: Conn, client, animus: Animus, settings, banks
) -> _Caller:
    if conn.store_kind != "fuseki":
        raise _refuse(400, "working_store_unsupported", "working stores need a Fuseki backend")
    if animus.acting_as:
        raise _refuse(
            409,
            "acting_as",
            "a working store belongs to the person who signed in; stop acting as someone else "
            "first (cease_acting_as)",
        )
    if animus.person is None or not await is_admin(
        _query_fn(client, conn), conn.holons_graph, person=animus.person
    ):
        audit.annotate(reason="admin role required")
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="admin role required")
    try:
        owner = Owner(
            animus.external_id,
            animus.external_id_type,
            request.headers.get(INSTANCE_HEADER, "").strip() or DEFAULT_INSTANCE,
        )
    except WorkingStoreError as exc:
        raise _http(exc) from exc
    return _Caller(owner, request.app.state.working, conn, animus, request, client, settings, banks)


async def _visible_copy(caller: _Caller, graph: str) -> tuple[Conn, Animus]:
    """Where a working copy came from, refused if the caller no longer administers it."""
    source = (await caller.run(lambda s: s.sources(), op="sources")).get(graph)
    if source is None:
        raise _http(
            WorkingStoreError(
                404, "not_checked_out", f"<{graph}> is not a working copy in this store"
            )
        )
    standing = await caller.source(source["bank"], source["dataset"])
    if standing is None:
        raise _refuse(
            403,
            "source_access_lost",
            f"you no longer administer {source['dataset']!r}, where <{graph}> came from",
        )
    return standing


async def _state_role(client, conn: Conn, graph: str) -> str | None:
    """The fluent-state role a graph plays, or ``None`` if it may be pushed."""
    if graph == conn.graph("events"):
        return "event"
    if graph == conn.scene_graph:
        return "scene"
    snap = await hc.snapshot(client, conn, refresh=True)
    for entry in snap.entries.values():
        for owned in entry.graphs:
            if owned.iri == graph and owned.role in _STATE_ROLES:
                return owned.role
    return None


# --- routes ----------------------------------------------------------------------------------


@router.get("")
async def describe(
    request: Request, conn: ConnDep, client: ClientDep, animus: AnimusDep,
    settings: SettingsDep, banks: BanksDep,
) -> dict:
    """What the caller's store holds: copies and their sources, private graphs, usage counts."""
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
        hidden = await caller.hidden()
    except FusekiError as exc:
        raise _backend(exc) from exc
    return await caller.run(lambda s: s.describe(hidden=hidden), op="describe")


@router.post("/check-out")
async def check_out(
    body: CheckOutRequest, request: Request, conn: ConnDep, client: ClientDep,
    animus: AnimusDep, settings: SettingsDep, banks: BanksDep,
) -> dict:
    """Copy one graph of the request's dataset into the caller's store.

    A graph that does not exist yet gives an empty copy, which is how a new one is started."""
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
        graph = await authorize_graph_read(body.graph, conn, client, animus)
        if is_engine_graph(graph):
            raise _refuse(400, "not_a_graph", f"<{graph}> is a name Fuseki reserves, not a graph")
        # Counted first, so an oversized graph is refused before it is fetched.
        size = await _count_triples(client, conn, graph)
        if size > settings.working_store_max_copy:
            raise _refuse(
                413,
                "graph_too_large",
                f"<{graph}> has {size} triples; a working copy may hold "
                f"{settings.working_store_max_copy}",
            )
        content = await client.get_graph_ntriples(conn, graph) if size else ""
        role = await _state_role(client, conn, graph)
    except FusekiError as exc:
        raise _backend(exc) from exc
    out = await caller.run(
        lambda s: s.check_out(
            graph,
            content,
            bank=conn.bank_name,
            dataset=conn.dataset,
            person=animus.person,
            discard_changes=body.discard_changes,
        ),
        op="check_out",
    )
    out["pushable"] = role is None
    if role:
        out["note"] = f"a {role} graph holds fluent state: change it here freely, but it cannot be pushed"
    return out


@router.post("/query")
async def query(
    body: QueryRequest, request: Request, conn: ConnDep, client: ClientDep,
    animus: AnimusDep, settings: SettingsDep, banks: BanksDep,
) -> dict:
    """SELECT, ASK, CONSTRUCT or DESCRIBE over the store. SPARQL 1.2.

    With no ``GRAPH`` clause every visible graph is read, merged."""
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
        hidden = await caller.hidden()
    except FusekiError as exc:
        raise _backend(exc) from exc
    return await caller.run(
        lambda s: s.query(body.query, hidden=hidden, limit=settings.working_store_max_rows),
        op="query",
        timeout=settings.request_timeout,
    )


@router.post("/update")
async def update(
    body: UpdateRequest, request: Request, conn: ConnDep, client: ClientDep,
    animus: AnimusDep, settings: SettingsDep, banks: BanksDep,
) -> dict:
    """SPARQL Update on the store. Changes nothing in Fuseki."""
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
        hidden = await caller.hidden()
    except FusekiError as exc:
        raise _backend(exc) from exc
    return await caller.run(lambda s: s.update(body.update, hidden=hidden), op="update")


@router.get("/changes")
async def changes(
    request: Request, conn: ConnDep, client: ClientDep, animus: AnimusDep,
    settings: SettingsDep, banks: BanksDep,
    graph: str = Query(..., min_length=1),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    """What a working copy adds to and removes from the graph it was copied from."""
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
        await _visible_copy(caller, graph)
    except FusekiError as exc:
        raise _backend(exc) from exc
    return await caller.run(lambda s: s.changes(graph).summary(limit), op="changes")


@router.post("/discard")
async def discard(
    body: DiscardRequest, request: Request, conn: ConnDep, client: ClientDep,
    animus: AnimusDep, settings: SettingsDep, banks: BanksDep,
) -> dict:
    """Throw away one graph, or the whole store. Allowed even for a copy that is now hidden."""
    if (body.graph is None) == (not body.everything):
        raise HTTPException(400, detail="give a graph, or everything=true, and not both")
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
    except FusekiError as exc:
        raise _backend(exc) from exc
    return await caller.run(lambda s: s.discard(body.graph), op="discard")


@router.post("/push")
async def push(
    body: PushRequest, request: Request, conn: ConnDep, client: ClientDep,
    animus: AnimusDep, settings: SettingsDep, banks: BanksDep,
) -> dict:
    """Send a working copy's changes to the graph it came from, all or nothing."""
    try:
        caller = await _gate(request, conn, client, animus, settings, banks)
        source, person = await _visible_copy(caller, body.graph)
        # The audit middleware reads these after the response: record the push where it lands.
        request.state.conn, request.state.animus = source, person
        audit.annotate(graphs=[body.graph], write_mode="changes")

        proposed, _record = await caller.run(lambda s: s.begin_push(body.graph), op="begin_push")
        try:
            return await _push(caller, source, person, proposed, body)
        finally:
            await caller.run(lambda s: s.end_push(), op="end_push")
    except FusekiTimeout as exc:
        raise _refuse(
            504,
            "push_unconfirmed",
            "Fuseki did not answer in time, so the push may or may not have landed. Push again: "
            "if it did land, that is recognised and nothing is written twice",
        ) from exc
    except FusekiError as exc:
        raise _backend(exc) from exc


async def _push(
    caller: _Caller, conn: Conn, animus: Animus, proposed: Changes, body: PushRequest
) -> dict:
    client, graph = caller.client, proposed.graph
    out: dict[str, Any] = {
        "graph": graph,
        "dataset": conn.dataset,
        "added": len(proposed.added),
        "removed": len(proposed.removed),
    }
    if not proposed:
        return {"ok": True, "pushed": False, "note": "nothing has changed", **out}

    role = await _state_role(client, conn, graph)
    if role:
        raise _refuse(
            409,
            "fluent_state",
            f"<{graph}> is a {role} graph. Fluent state changes through update_fluent, so the "
            "ledger stays complete",
        )
    blocked = proposed.blocked
    if blocked:
        raise _refuse(
            409,
            "blank_nodes",
            f"{len(blocked)} changed triple(s) involve a blank node the original already has, and "
            "SPARQL cannot name it. Undo those changes, give the node an IRI in the original "
            "first, or make this edit with push_turtle mode=replace",
            triples=blocked[:_SAMPLE],
        )

    statement = proposed.update()
    digest, size = audit.payload_digest(statement)
    audit.annotate(payload_hash=digest, payload_bytes=size)
    decision = await check_write(
        _query_fn(client, conn), conn.holons_graph, person=animus.person, target=graph
    )
    audit.annotate(authorised_by=decision.matched_grant, authorised_reason=decision.reason)
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=f"{decision.reason} (graph: {graph})"
        )
    touched = [*proposed.added.values(), *proposed.removed.values()]
    predicates = frozenset(t.predicate.value for t in touched)
    await check_structural(
        client,
        conn,
        subjects={t.subject.value for t in touched if type(t.subject).__name__ == "NamedNode"},
        predicates=predicates,
        raw_text=statement,
    )
    result = proposed.result
    if (
        len(proposed.base) >= REPLACE_SHRINK_MIN_EXISTING
        and len(result) < REPLACE_SHRINK_FLOOR * len(proposed.base)
        and not body.force_shrink
    ):
        raise _refuse(
            409,
            "push_would_shrink_graph",
            f"this would leave <{graph}> with {len(result)} of its {len(proposed.base)} triples. "
            "If that is intended, send force_shrink=true",
        )

    async with write_lock.for_conn(conn):
        current = parse_ntriples(await client.get_graph_ntriples(conn, graph))
        if not same_graph(current, proposed.base):
            if same_graph(as_stored(current), as_stored(result)):
                # An earlier push landed and its answer was lost.
                fresh = await _refresh(caller, conn, graph, animus)
                return {"ok": True, "pushed": False, "alreadyApplied": True, **out, "copy": fresh}
            theirs = Changes(
                graph=graph,
                added={k: t for k, t in current.items() if k not in proposed.base},
                removed={k: t for k, t in proposed.base.items() if k not in current},
                base=proposed.base,
            )
            raise _refuse(
                409,
                "original_moved",
                f"<{graph}> has changed since it was copied, so nothing was pushed. Keep what you "
                "need in a private graph, check it out again with discard_changes=true, and "
                "reapply it",
                theirs=theirs.summary(_SAMPLE),
                yours=proposed.summary(_SAMPLE),
            )
        report = await _validate(caller, conn, graph, to_ntriples(result))
        out["validated"], out["validation"] = report is not None, report
        out["authorisedBy"], out["authorisedReason"] = decision.matched_grant, decision.reason
        if body.dry_run:
            return {"ok": True, "pushed": False, "dryRun": True, **out}
        await client.update(conn, statement)
        fresh = await _refresh(caller, conn, graph, animus)

    await after_write(client, conn, graphs=[graph], touched=predicates, source=f"push to <{graph}>")
    return {"ok": True, "pushed": True, **out, "copy": fresh}


async def _refresh(caller: _Caller, conn: Conn, graph: str, animus: Animus) -> dict | None:
    """Bring the copy into step with the source after a push. The push has landed by now, so a
    failure here is reported in the answer and never raised."""
    try:
        content = await caller.client.get_graph_ntriples(conn, graph)
        return await caller.run(
            lambda s: s.finish_push(graph, content, person=animus.person), op="finish_push"
        )
    except Exception:
        log.exception("push to <%s> landed, but the working copy could not be refreshed", graph)
        return None


async def _validate(caller: _Caller, conn: Conn, graph: str, turtle: str) -> dict | None:
    """Validate the graph a push would leave behind. ``None`` if the dataset has no shapes, or
    the graph would be empty; 422 on a blocking violation."""
    if not turtle:
        return None
    client, delta = caller.client, caller.settings.shacl_delta
    try:
        shapes = await default_shapes_for(client, conn, graph)
        local = None
        if (await shacl_mod.load_shapes(client, conn, shapes)).strip():
            check = shacl_mod.validate_delta if delta else shacl_mod.validate_full
            local = await check(
                client, conn, turtle=turtle, shapes_graph=shapes, target_graph=graph,
                write_mode="replace",
            )
        context = await shacl_mod.validate_context_pack(
            client, conn, turtle=turtle, target_graph=graph, delta=delta, write_mode="replace"
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if local is None and context is None:
        return None
    report = shacl_mod.combine_reports(
        local or shacl_mod.ValidationReport(conforms=True),
        context,
        context_shapes_graph=conn.context_shapes_graph,
        context_graphs=conn.validation_context_graphs,
    )
    if not report["conforms"]:
        audit.annotate(reason="shacl_violation")
        raise HTTPException(422, detail={"error": "shacl_violation", **report})
    return report
