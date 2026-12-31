"""Shared core for anything that validates-then-writes a Turtle payload
into a named graph.

Three callers share this path: ``POST /graph/push`` (raw Turtle, explicit
graph_iri, caller picks merge or replace), ``POST /holon`` (create_holon —
a DataBook envelope around the same operation), and ``POST /message/create``
(create_message — a DataBook envelope targeting the dataset's events graph
by default, merge-only). All three go through exactly this function for the
ACL check, the optional SHACL gate, and the GSP write itself.

CHANGED 2026-08-28: factored out of ``routes/graphs.py``'s ``push_turtle``
so create_holon and create_message are wrappers around the same gated path,
not parallel reimplementations of it. This matters concretely: ``/graph/push``
had no ACL check at all until 2026-08-17 (see that route's own module
docstring), and a second, independently-written write path is exactly how
that class of gap reappears. There is now one function that decides whether
a write is allowed and validated; every route that writes Turtle into a
named graph calls it.

CHANGED 2026-09-15: closed a validate-then-write TOCTOU flagged by Ben
Wortley. The SHACL gate (``shacl_mod.validate_full``/``validate_delta``)
takes its own snapshot of the target graph, has real ``await`` points
while it does, and only the GSP write afterwards actually commits — with
nothing in between stopping a second concurrent call from validating
against the same stale snapshot and landing a jointly-invalid write (or,
under ``mode="replace"``, simply clobbering the first write's GSP PUT
outright). The SHACL round trip and the final write are now serialised
per target dataset via ``write_lock.for_conn`` — see that module's
docstring for why a lock, not a single atomic Jena operation, is the right
fix here: unlike PR #14's Replace-mode fix, there is no single SPARQL
UPDATE that could make "validate against Fuseki, then GSP PUT/POST" one
Jena transaction. The ACL check itself stays outside the lock: it is a
plain read with no write-then-confirm shape, so serialising it buys
nothing and would only add latency ahead of the lock for every caller,
including ones that end up 403'd before ever touching SHACL.

CHANGED 2026-09-30: the returned dict now carries ``authorisedBy`` (the
grant target for an explicit ``holon:grantsWrite``/``grantsReplace``, the
``holon:Delegation`` IRI when the write was allowed by a delegation, and
``None`` for the admin bypass) and ``authorisedReason``. A delegated write
is otherwise indistinguishable from the delegator's own in the response.
This is response-level attribution only; nothing extra is written to the
graph, so the stored data still does not record who wrote it.

CHANGED 2026-09-30 (audit): the graph, mode, payload digest (never the
payload) and what authorised the write are now also handed to
``holonbridge.audit.annotate``, which the audit middleware folds into that
request's audit entry -- including for a refused write, so a denial says
which graph and why. ``annotate`` is a no-op outside a request.

CHANGED 2026-09-30 (context pack): when the caller did not name a shapes
graph of their own, the write is also validated against the dataset's
context shapes graph (``urn:{dataset}:shacl-context``) with the dataset's
ontology and taxonomy merged into the validation target (CHANGED 2026-10-21:
the taxonomy graph joined the ontology as read-only context) -- see
``shacl.validate_context_pack``. The two results are combined and either
can refuse the write with a 422. A dataset with no context shapes is
validated exactly as before. A caller-supplied ``shapes_graph`` means
"validate against exactly this", so the context pack is not added to it.

CHANGED 2026-11-17 (holon lifecycle): every write also passes
``structural_freeze.check_structural``, which refuses (409) a payload whose
subjects include an Inactive or Tombstoned holon or one of its fluents, any use
of ``hb:lifecycleStatus``, and a ``replace`` of a graph that holds such subjects.
The check runs after the ACL decision and before the lock.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from fastapi import HTTPException, status

from . import audit
from . import holon_catalog as hc
from . import shacl as shacl_mod
from . import write_lock
from .acl import Animus, check_replace, check_write
from .conn import Conn
from .fuseki import FusekiClient, FusekiError
from .structural_freeze import check_structural
from .touched import turtle_graph, turtle_predicates, turtle_subjects
from .trigger_hook import after_write

logger = logging.getLogger(__name__)

#: Replace-shrink guard (second architecture review, 10 Oct 2026, N6). On 6 Oct 2026 a
#: ``push_turtle mode=replace`` with a partial payload emptied a 167-triple graph to 1
#: triple and returned ``conforms: true``: replace is a correct operation, so nothing
#: flagged it. When a caller asks for the guard, a replace whose payload would leave the
#: graph with fewer than ``REPLACE_SHRINK_FLOOR`` of its current triples is refused with
#: a 409 unless the caller says ``force_shrink``. Graphs smaller than
#: ``REPLACE_SHRINK_MIN_EXISTING`` triples are never guarded.
REPLACE_SHRINK_FLOOR = 0.10
REPLACE_SHRINK_MIN_EXISTING = 20


async def _count_triples(client: FusekiClient, conn: Conn, graph_iri: str) -> int:
    result = await client.select(
        conn, f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{graph_iri}> {{ ?s ?p ?o }} }}"
    )
    rows = result.get("results", {}).get("bindings", [])
    return int(rows[0]["n"]["value"]) if rows else 0


async def _replace_sizes(
    client: FusekiClient, conn: Conn, graph_iri: str, turtle: str
) -> tuple[int, int]:
    """(triples now in the target, triples the payload would leave it with).

    The payload is counted by Jena, in a throwaway graph, because Jena is the
    syntax authority here (rdflib cannot read RDF 1.2) and a text count of
    statements would be a guess. The throwaway graph is always dropped.
    """
    before = await _count_triples(client, conn, graph_iri)
    scratch = shacl_mod._scratch_iri(conn)
    try:
        await client.post_graph(conn, scratch, turtle)
        after = await _count_triples(client, conn, scratch)
    finally:
        await client.drop_graph(conn, scratch)
    return before, after


async def default_shapes_for(
    client: FusekiClient, conn: Conn, graph_iri: str
) -> str | tuple[str, ...]:
    """The shapes a write into ``graph_iri`` is validated against when the caller
    names none.

    The dataset shapes graph, unless a catalogued holon owns the target. A holon's
    writes are validated against its own and referenced shape graphs *and* the
    dataset shapes graph, merged (see ``shacl.load_shapes``): the dataset's bundled
    shapes (identity, delegation, fluent) keep applying, and the holon adds to
    them. Resolving to just the holon's graph would have dropped them.
    """
    owner = await hc.owner_of(client, conn, graph_iri)
    entry = await hc.resolve(client, conn, owner) if owner else None
    if entry is None:
        return conn.shapes_graph
    shapes = hc.merge_unique((e.iri for e in entry.read_scope("shape")), [conn.shapes_graph])
    return shapes[0] if len(shapes) == 1 else shapes


async def write_turtle_to_graph(
    *,
    turtle: str,
    graph_iri: str,
    mode: str,
    shapes_graph: str | None,
    reduction_rule_id: str | None,
    conn: Conn,
    client: FusekiClient,
    shacl_required: bool,
    shacl_delta: bool,
    animus: Animus,
    guard_shrink: bool = False,
    force_shrink: bool = False,
    rule_shapes: Sequence[str] = (),
) -> dict[str, Any]:
    """ACL-check, optionally SHACL-validate, then write ``turtle`` into
    ``graph_iri``. Raises :class:`~fastapi.HTTPException` on any refusal —
    401 for an unresolved identity, 403 for a denied ACL decision, 400/502
    for a malformed request or backend failure, 422 for a blocking SHACL
    violation (``sh:Warning``/``sh:Info`` are reported but never block —
    see ``holonbridge.shacl.is_blocking``).

    ``mode="replace"`` requires the stricter, independent ``check_replace``
    grant; ``mode="merge"`` requires ``check_write``. See
    ``holonbridge.acl`` for why the two are deliberately not the same
    grant. Every caller of this function passes ``mode`` explicitly —
    create_message always passes ``"merge"`` (events are append-only; see
    ``routes/events.py``), create_holon and push_turtle both expose the
    caller's choice.

    ``rule_shapes`` are the shapes a named rule asks its own output to meet
    (``hb:validateWith``), for a candidate that rule proposed. They apply
    whatever ``shacl_required`` says, together with the default shapes if it is
    on. Like the default, they give way to a ``shapes_graph`` the caller named.

    The SHACL-validate-then-write sequence below runs under a per-
    (bank, dataset) lock (see ``write_lock``) so two concurrent calls
    against the same target can never have their validation windows
    overlap. The ACL decision above is deliberately made before the lock
    is taken — see the module docstring.
    """
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")

    digest, size = audit.payload_digest(turtle)
    audit.annotate(graphs=[graph_iri], write_mode=mode, payload_hash=digest, payload_bytes=size)

    async def _query_fn(q: str) -> dict:
        return await client.select(conn, q)

    if mode == "replace":
        decision = await check_replace(
            _query_fn, conn.holons_graph, person=animus.person, target=graph_iri
        )
    else:
        decision = await check_write(
            _query_fn, conn.holons_graph, person=animus.person, target=graph_iri
        )
    audit.annotate(authorised_by=decision.matched_grant, authorised_reason=decision.reason)
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{decision.reason} (graph: {graph_iri})",
        )

    # An Inactive or Tombstoned holon cannot be rewritten through this path.
    await check_structural(
        client,
        conn,
        subjects=turtle_subjects(turtle),
        predicates=turtle_predicates(turtle),
        raw_text=turtle,
        graph=graph_iri,
        replace=mode == "replace",
        payload=turtle_graph(turtle) if mode == "replace" else None,
    )

    resolved_shapes_graph: str | tuple[str, ...] | None = shapes_graph
    if resolved_shapes_graph is None and shacl_required:
        try:
            resolved_shapes_graph = await default_shapes_for(client, conn, graph_iri)
        except FusekiError as exc:
            raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    if shapes_graph is None and rule_shapes:
        try:
            # Merging skips an empty graph, so a misspelt one has to be caught here.
            await shacl_mod.require_shapes(client, conn, rule_shapes)
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except FusekiError as exc:
            raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
        defaults = resolved_shapes_graph or ()
        resolved_shapes_graph = hc.merge_unique(
            rule_shapes, [defaults] if isinstance(defaults, str) else defaults
        )

    async with write_lock.for_conn(conn):
        report_payload = None
        if resolved_shapes_graph:
            try:
                if shacl_delta:
                    report = await shacl_mod.validate_delta(
                        client,
                        conn,
                        turtle=turtle,
                        shapes_graph=resolved_shapes_graph,
                        target_graph=graph_iri,
                        write_mode=mode,
                        reduction_rule_id=reduction_rule_id,
                    )
                else:
                    report = await shacl_mod.validate_full(
                        client,
                        conn,
                        turtle=turtle,
                        shapes_graph=resolved_shapes_graph,
                        target_graph=graph_iri,
                        write_mode=mode,
                        reduction_rule_id=reduction_rule_id,
                    )

                # The dataset's context pack, if it has one, runs alongside the
                # ordinary shapes -- but only when the caller did not pick a
                # shapes graph of their own: an explicit shapes_graph means
                # "validate against exactly this".
                context_report = None
                if shapes_graph is None and shacl_required:
                    context_report = await shacl_mod.validate_context_pack(
                        client,
                        conn,
                        turtle=turtle,
                        target_graph=graph_iri,
                        delta=shacl_delta,
                        write_mode=mode,
                        reduction_rule_id=reduction_rule_id,
                    )
            except ValueError as exc:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            except FusekiError as exc:
                raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

            report_payload = shacl_mod.combine_reports(
                report,
                context_report,
                context_shapes_graph=conn.context_shapes_graph,
                context_graphs=conn.validation_context_graphs,
            )
            if not report_payload["conforms"]:
                raise HTTPException(
                    422,
                    detail={"error": "shacl_violation", **report_payload},
                )

        triples_before: int | None = None
        triples_after: int | None = None
        try:
            if mode == "replace" and guard_shrink:
                triples_before, triples_after = await _replace_sizes(client, conn, graph_iri, turtle)
                shrinks = (
                    triples_before >= REPLACE_SHRINK_MIN_EXISTING
                    and triples_after < REPLACE_SHRINK_FLOOR * triples_before
                )
                if shrinks and not force_shrink:
                    reason = (
                        f"replace refused: would shrink the graph from {triples_before} to "
                        f"{triples_after} triples"
                    )
                    audit.annotate(reason=reason)
                    logger.warning("%s (graph %s)", reason, graph_iri)
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        detail={
                            "error": "replace_would_shrink_graph",
                            "graph": graph_iri,
                            "triples_before": triples_before,
                            "triples_after": triples_after,
                            "message": (
                                f"mode=replace would leave <{graph_iri}> with {triples_after} of its "
                                f"{triples_before} triples (under {int(REPLACE_SHRINK_FLOOR * 100)}%), "
                                "which usually means a partial payload. If this is intended, send "
                                "force_shrink=true; otherwise use mode=merge."
                            ),
                        },
                    )
                if shrinks:
                    logger.warning(
                        "replace forced: %s shrinks from %d to %d triples", graph_iri,
                        triples_before, triples_after,
                    )
                else:
                    logger.info("replace %s: %d -> %d triples", graph_iri, triples_before, triples_after)
            if mode == "replace":
                await client.put_graph(conn, graph_iri, turtle)
            else:
                await client.post_graph(conn, graph_iri, turtle)
        except FusekiError as exc:
            raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    # After the lock is released: evaluating triggers can itself write. A
    # "replace" removes whatever the graph held before, which a parse of the new
    # content cannot account for, so it narrows nothing.
    await after_write(
        client,
        conn,
        graphs=[graph_iri],
        touched=None if mode == "replace" else (lambda: turtle_predicates(turtle)),
        source=f"write to <{graph_iri}>",
    )

    return {
        "ok": True,
        "graph": graph_iri,
        "dataset": conn.dataset,
        "mode": mode,
        "validated": bool(resolved_shapes_graph),
        "validation": report_payload,
        "authorisedBy": decision.matched_grant,
        "authorisedReason": decision.reason,
        **({"triplesBefore": triples_before, "triplesAfter": triples_after} if triples_before is not None else {}),
    }
