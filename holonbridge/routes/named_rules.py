"""Named-rule routes.

``/graph-op`` lives here rather than with the other graph routes because the
six SPARQL graph-management operations are what the rule write modes are
built from; keeping them together means the semantics have one home.

CHANGED 2026-08-18: list/get/run/run-all now require a resolved identity
(``AnimusDep``) and are gated by Toolset membership, same shape and same
reasoning as ``routes/named_queries.py``'s matching change — see that
module's docstring, including the short-name-vs-full-IRI note for
``bind_persona_param``.

CHANGED 2026-08-31: ``/graph-op`` is no longer untouched. It had zero ACL
check of any kind -- the most severe gap found in the 2026-08-29 ACL audit
(see ``routes/pipeline.py``'s docstring). It now requires ``AnimusDep`` and
checks ``check_write``/``check_replace`` per operation, same grants used
everywhere else in this codebase. See ``graph_op``'s own docstring for
exactly which grant each of the six operations needs and why. ``DELETE
/graph`` (``routes/graphs.py``) is the other half of that same audit
finding and remains ungated -- not touched here.

CHANGED 2026-12-31: running a rule needs the caller to be able to do what the
rule does. Reaching it was enough, and the run writes as the bridge, into
whatever ``target_graph`` the request named. The caller now needs write access
to the graph this run writes (replace access too for ``Replace``, ``Sync`` and
``Supersede``) and read access to the graphs its CONSTRUCT reads, as a trigger's
definer does (``trigger_authz.authorize_rule_run``). Administrators bypass the
grants, as everywhere. Pipelines ask the same of whoever starts them.
"""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from .. import audit
from ..acl import check_replace, check_write
from ..deps import AnimusDep, ClientDep, ConnDep, PersonasDep, RegistryDep, SettingsDep
from ..fuseki import FusekiError, FusekiTimeout
from ..trigger_hook import after_write
from ..holon_catalog import ACTIVE
from ..holon_registry import RegistryView, registry_view
from ..named_rules import (
    RULE_STATUSES,
    WRITE_MODES,
    RuleError,
    RuleSuspended,
    RuleViolation,
    bind_rule,
    execute_named_rule,
    load_holon_named_rules,
    load_named_rules,
)
from ..params import ParameterError
from ..toolset import bind_persona_param, resolve_reachable
from ..trigger_authz import TriggerDenied, authorize_reads, authorize_rule_run
from .graphs import authorize_graph_read
from .holon_scope import holon_view, scope_dataset

router = APIRouter(tags=["named-rules"])
KIND = "named-rules"

_WRITE_MODE_PATTERN = "^(Append|Replace|Sync|Supersede|append|replace|sync|supersede)$"


class RunRuleRequest(BaseModel):
    params: dict[str, object] = Field(default_factory=dict)
    write_mode: str | None = Field(default=None, pattern=_WRITE_MODE_PATTERN)
    target_graph: str | None = Field(
        default=None,
        description=(
            "Run against this graph instead of the rule's registered target. "
            "The rule's own registration is untouched — this affects only this "
            "one run. Lets a rule be pointed at a scratch graph: reduce a "
            "candidate state before validating it, or materialise a rule's "
            "output somewhere inspectable without touching what it would "
            "normally touch."
        ),
    )
    dry_run: bool = Field(
        default=False, description="return the bound CONSTRUCT without running it"
    )
    timeout: float | None = Field(default=60.0, gt=0, le=900)
    holon: str | None = Field(
        default=None,
        description=(
            "IRI or slug of a catalogued holon: find the rule in its registry, read "
            "through its graphs, and write only into graphs it owns"
        ),
    )


class RunAllRequest(BaseModel):
    params: dict[str, object] = Field(default_factory=dict)
    stop_on_error: bool = True
    timeout: float | None = Field(default=60.0, gt=0, le=900)
    holon: str | None = Field(
        default=None, description="IRI or slug of a catalogued holon, as for a single run"
    )


async def _holon_view(holon: str, conn, client, animus) -> RegistryView:
    # A holon's rules share its ``reactor`` graphs with its triggers; the dataset
    # keeps them in a graph of their own, which is the last place to look.
    return await holon_view(
        holon, conn, client, animus, role="reactor", dataset_graph=conn.graph("named-rules")
    )


async def _registry(conn, client, animus, cache, holon: str | None, *, refresh: bool = False):
    """``(RuleLoadResult, RegistryView | None)``: the dataset registry when no holon
    is named (exactly as before), otherwise the holon's merged one."""
    if not holon:
        result = await cache.get(client, conn, kind=KIND, loader=load_named_rules, refresh=refresh)
        return result, None
    view = await _holon_view(holon, conn, client, animus)

    async def loader(c, cn):
        return await load_holon_named_rules(c, cn, view.graphs)

    result = await cache.get(
        client, conn, kind=view.cache_kind(KIND), loader=loader, refresh=refresh
    )
    return result, view


async def _holon_run_scope(
    view: RegistryView, rule, target_override: str | None, conn, client, animus
) -> dict[str, object]:
    """For a holon run: the dataset the rule reads through, after checking that it
    writes only into a graph the holon owns. A rule found through a holon is that
    holon's to run; one aimed at the dataset's graphs, or another holon's, is not."""
    target = target_override or rule.target_graph
    owned = {g.iri for g in view.holon.graphs if g.status == ACTIVE}
    if target not in owned:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "target_outside_holon",
                "id": rule.id,
                "message": f"{target} is not an active graph of {view.holon.holon}; a holon run writes only into its own",
            },
        )
    return await scope_dataset(view, None, None, conn, client, animus)


def _not_found(rule_id: str, available_ids: list[str]) -> HTTPException:
    """Same 404 shape whether the id is genuinely unknown or just outside
    this caller's reachable set — see routes/named_queries.py's matching
    helper; a restricted rule shouldn't differentially reveal its own
    existence either."""
    return HTTPException(
        status.HTTP_404_NOT_FOUND,
        detail={
            "error": "unknown_named_rule",
            "id": rule_id,
            "available": available_ids,
        },
    )


async def _reachable_ids(result, conn, client, persona: str | None) -> set[str]:
    """The subset of `result.rules` (by id) this persona can reach —
    same shared-resolution shape as routes/named_queries.py's helper.
    `persona` is the short name; resolve_reachable converts it itself."""

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    id_by_iri = {r.iri: r.id for r in result.rules}
    reachable_iris = await resolve_reachable(
        query_fn, conn, persona=persona, candidate_iris=list(id_by_iri)
    )
    return {id_by_iri[iri] for iri in reachable_iris}


@router.get("/named-rules")
async def list_named_rules(
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
    rule_status: str | None = Query(default=None, pattern="^(Active|Suspended|Deprecated)$"),
    refresh: bool = Query(default=False),
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    result, view = await _registry(conn, client, animus, cache, holon, refresh=refresh)

    persona, _source = personas.get(person_id=animus.person, dataset=conn.dataset)
    reachable_ids = await _reachable_ids(result, conn, client, persona)

    rules = [r for r in result.rules if r.id in reachable_ids]
    if rule_status:
        rules = [r for r in rules if r.status == rule_status]
    envelope: dict = {
        "dataset": conn.dataset,
        "graph": conn.graph("named-rules"),
        "count": len(rules),
        "writeModes": list(WRITE_MODES),
        "statuses": list(RULE_STATUSES),
        "rules": [r.summary() for r in rules],
        "warnings": result.warnings,
    }
    if view is not None:
        envelope["holon"] = view.holon.holon
        envelope["registries"] = [{"graph": s.graph, "origin": s.origin} for s in view.sources]
        for entry, rule in zip(envelope["rules"], rules):
            entry["registry"] = rule.registry
    return envelope


async def _load_and_authorise(
    rule_id: str, conn, client, animus, personas, cache, holon: str | None = None
):
    """Same shape as routes/named_queries.py's helper of the same name."""
    result, view = await _registry(conn, client, animus, cache, holon)
    rule = result.by_id(rule_id)
    available_ids = [r.id for r in result.rules]
    if rule is None:
        raise _not_found(rule_id, available_ids)

    persona, _source = personas.get(person_id=animus.person, dataset=conn.dataset)
    reachable_ids = await _reachable_ids(result, conn, client, persona)

    if rule.id not in reachable_ids:
        raise _not_found(rule_id, sorted(reachable_ids))

    return rule, persona, view


@router.get("/named-rule/{rule_id}")
async def get_named_rule(
    rule_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    rule, _persona, _view = await _load_and_authorise(
        rule_id, conn, client, animus, personas, cache, holon
    )
    return {**rule.detail(), "registry": rule.registry} if holon else rule.detail()


@router.post("/named-rule/{rule_id}/run")
async def run_named_rule(
    rule_id: str,
    body: RunRuleRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
) -> dict:
    rule, persona, view = await _load_and_authorise(
        rule_id, conn, client, animus, personas, cache, body.holon
    )
    persona_iri = conn.persona_graph(persona) if persona else None
    params = bind_persona_param(
        body.params,
        persona_iri=persona_iri,
        declares_persona="persona" in rule.declared,
    )
    scope: dict[str, object] | None = None
    if view is not None:
        scope = await _holon_run_scope(view, rule, body.target_graph, conn, client, animus)

    if body.dry_run:
        try:
            sparql = bind_rule(rule, params)
        except ParameterError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail={"error": "parameter_error", "id": rule_id, "message": str(exc)},
            ) from exc
        return {
            "ruleId": rule.id,
            "targetGraph": body.target_graph or rule.target_graph,
            "writeMode": (body.write_mode or rule.write_mode).capitalize(),
            "executed": False,
            "validateWith": list(rule.validate_with),
            "sparql": sparql,
            **({"holon": view.holon.holon} if view is not None else {}),
        }

    done = await _run(
        conn, client, animus, rule, params, body.write_mode, body.timeout, body.target_graph, scope
    )
    return {**done, "holon": view.holon.holon} if view is not None else done


@router.post("/named-rules/run")
async def run_all_named_rules(
    body: RunAllRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
) -> dict:
    """Fire every Active rule this caller's persona can reach, once, in
    declared order.

    This is a single pass, not a fixpoint. A rule whose output feeds another
    rule needs the later `order`; a rule that feeds *itself* — transitive
    closure, for instance — needs to be called repeatedly until
    `triplesAdded` reaches zero. That loop is deliberately the caller's, so
    a non-terminating rule cannot hang the bridge.

    Toolset-restricted rules outside the caller's reachable set are
    skipped the same as a Suspended/Deprecated one — counted in `skipped`,
    never run, never an error. A bulk "run everything" shouldn't be a way
    to invoke a rule a targeted `run_named_rule` call would have refused.
    """
    result, view = await _registry(conn, client, animus, cache, body.holon)
    persona, _source = personas.get(person_id=animus.person, dataset=conn.dataset)
    reachable_ids = await _reachable_ids(result, conn, client, persona)
    persona_iri = conn.persona_graph(persona) if persona else None

    active = [r for r in result.rules if r.runnable and r.id in reachable_ids]

    runs: list[dict] = []
    errors: list[dict] = []
    for rule in active:
        rule_params = bind_persona_param(
            body.params, persona_iri=persona_iri, declares_persona="persona" in rule.declared
        )
        try:
            scope = (
                await _holon_run_scope(view, rule, None, conn, client, animus)
                if view is not None
                else None
            )
            runs.append(
                await _run(conn, client, animus, rule, rule_params, None, body.timeout, None, scope)
            )
        except HTTPException as exc:
            errors.append({"ruleId": rule.id, "detail": exc.detail})
            if body.stop_on_error:
                break

    return {
        "dataset": conn.dataset,
        "pass": "single",
        "ran": len(runs),
        "skipped": len(result.rules) - len(active),
        "results": runs,
        "errors": errors,
        "warnings": result.warnings,
        **({"holon": view.holon.holon} if view is not None else {}),
    }


@router.post("/named-rules/reload")
async def reload_named_rules(
    conn: ConnDep,
    client: ClientDep,
    cache: RegistryDep,
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    """Registry cache maintenance, not tool access — deliberately left
    ungated, same reasoning as named-queries' matching route. With ``holon`` it
    drops the merged views and reports nothing about their content."""
    cache.invalidate(conn, KIND)
    if holon:
        try:
            entry = await registry_view(
                client, conn, holon, "reactor", dataset_graph=conn.graph("named-rules")
            )
        except FusekiError as exc:
            raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
        if entry is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail={"error": "unknown_holon", "message": f"no catalogued holon {holon!r}"},
            )
        return {"ok": True, "dataset": conn.dataset, "holon": entry.holon.holon}
    result = await cache.get(
        client, conn, kind=KIND, loader=load_named_rules, refresh=True
    )
    return {
        "ok": True,
        "dataset": conn.dataset,
        "count": len(result.rules),
        "warnings": result.warnings,
    }


async def _report_for(conn, client, animus, rule, target: str, report) -> dict:  # noqa: ANN001
    """What a check found, as far as this caller may know it. Always the counts. The results
    quote the shapes and the data, so they need read access to the graphs those are in."""
    out = {
        "validateWith": list(rule.validate_with),
        "conforms": report.conforms,
        "violations": len(report.blocking),
        "warnings": len(report.advisory),
    }
    if not report.results:
        return out

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    try:
        for graph in (target, *rule.validate_with):
            await authorize_reads(
                query_fn, conn, animus.person, label="graph", ident=graph,
                sparql=f"SELECT * WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}",
            )
    except (TriggerDenied, FusekiError):
        return {**out, "resultsWithheld": "you can't read every graph the results quote"}
    return {**out, "mode": report.mode, "results": report.results, "report": report.turtle}


async def _run(conn, client, animus, rule, params, write_mode, timeout, target_graph=None, scope=None) -> dict:  # noqa: ANN001
    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    try:
        as_run = replace(
            rule,
            target_graph=target_graph or rule.target_graph,
            write_mode=(write_mode or rule.write_mode).capitalize(),
        )
        audit.annotate(graphs=[as_run.target_graph], write_mode=as_run.write_mode)
        await authorize_rule_run(
            query_fn, conn, animus.person, rule=as_run, sparql=bind_rule(rule, params)
        )
        run = await execute_named_rule(
            conn,
            client,
            rule,
            params=params,
            write_mode=write_mode,
            target_graph=target_graph,
            timeout=timeout,
            **({"scope": scope} if scope else {}),
        )
    except TriggerDenied as exc:
        audit.annotate(reason=exc.reason)
        raise HTTPException(exc.status, detail=exc.detail) from exc
    except RuleSuspended as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": "rule_not_active", "id": rule.id, "message": str(exc)},
        ) from exc
    except ParameterError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"error": "parameter_error", "id": rule.id, "message": str(exc)},
        ) from exc
    except RuleViolation as exc:
        audit.annotate(graphs=[exc.target_graph], reason="shacl_violation")
        raise HTTPException(
            422,  # a literal: Starlette renamed the constant between versions
            detail={
                "error": "shacl_violation",
                "id": rule.id,
                "message": str(exc),
                "targetGraph": exc.target_graph,
                **await _report_for(conn, client, animus, rule, exc.target_graph, exc.report),
            },
        ) from exc
    except RuleError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"error": "rule_error", "id": rule.id, "message": str(exc)},
        ) from exc
    except FusekiTimeout as exc:
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT,
            detail={"error": "rule_timeout", "id": rule.id, "message": str(exc)},
        ) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    await after_write(
        client, conn, graphs=[run.target_graph], source=f"named rule {rule.id!r}"
    )
    done = {**run.as_dict(), "executed": True}
    if run.report is not None:
        done["validation"] = await _report_for(
            conn, client, animus, rule, run.target_graph, run.report
        )
    return done


# --- graph operations ---------------------------------------------------------


class GraphOpRequest(BaseModel):
    operation: str = Field(..., pattern="^(clear|drop|create|copy|move|add)$")
    target: str = Field(..., min_length=1)
    source: str | None = None
    silent: bool = True


async def _require_graph_grant(grant_check, conn, client, person: str, graph_iri: str) -> None:
    """Run `grant_check` (check_write or check_replace) against one graph
    and raise the shared 403 shape on refusal — same detail format every
    other write-gated route in this codebase uses."""

    async def _query_fn(q: str) -> dict:
        return await client.select(conn, q)

    decision = await grant_check(
        _query_fn, conn.holons_graph, person=person, target=graph_iri
    )
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{decision.reason} (graph: {graph_iri})",
        )


@router.post("/graph-op")
async def graph_op(
    body: GraphOpRequest,
    conn: ConnDep,
    client: ClientDep,
    settings: SettingsDep,
    animus: AnimusDep,
) -> dict:
    """CLEAR, DROP, CREATE, COPY, MOVE, or ADD a named graph.

    Gated by `check_write`/`check_replace`, same grants used everywhere
    else a write-capable route in this codebase discards or doesn't
    discard existing content. Per operation:

    - `create`, `add` -> `check_write(target)`. Neither destroys existing
      content: CREATE makes an (ordinarily empty) graph; SPARQL ADD merges
      source's triples into target without first clearing it.
    - `clear`, `drop`, `copy` -> `check_replace(target)`. Each discards
      whatever target already held: CLEAR empties it, DROP removes the
      graph outright, and SPARQL COPY is defined as DROP-target-then-
      ADD-source, not a merge — silently clearing target's prior content
      even though nothing in the request says "replace".
    - `move` -> `check_replace(target)` **and** `check_replace(source)`.
      Target is discarded exactly as with COPY, but SPARQL MOVE also
      removes the source graph entirely once the move succeeds — the same
      destructive shape DROP has, applied to source. Both grants are
      required; holding only one would let a caller destroy a graph they
      hold no more than write-level access to (e.g. replace-gated target
      but merely write-gated source, or vice versa).

    Same fail-closed, admin-bypass-only default as `check_write`/
    `check_replace` everywhere else: absence of a matching grant is a
    403, never a silent allow.

    CHANGED 2026-12-29: `copy` and `add` also need the caller to be able to
    read `source`, by the rules of `GET /graph`. They were not checked, so
    write access to any one graph was read access to every graph: copy it into
    your own and read it there.
    """
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")

    op = body.operation.lower()
    silent = "SILENT " if body.silent else ""

    if op in {"copy", "move", "add"} and not body.source:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail=f"source is required for {op}"
        )

    if op in {"copy", "add"}:
        await authorize_graph_read(body.source, conn, client, animus)

    if op in {"create", "add"}:
        await _require_graph_grant(check_write, conn, client, animus.person, body.target)
    elif op in {"clear", "drop", "copy"}:
        await _require_graph_grant(check_replace, conn, client, animus.person, body.target)
    else:  # move
        await _require_graph_grant(check_replace, conn, client, animus.person, body.target)
        await _require_graph_grant(check_replace, conn, client, animus.person, body.source)

    if op in {"clear", "drop", "create"}:
        keyword = {"clear": "CLEAR", "drop": "DROP", "create": "CREATE"}[op]
        update = f"{keyword} {silent}GRAPH <{body.target}>"
    else:
        keyword = op.upper()
        update = f"{keyword} {silent}<{body.source}> TO <{body.target}>"

    try:
        await client.update(conn, update)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    await after_write(
        client,
        conn,
        graphs=[g for g in (body.target, body.source) if g],
        source=f"graph-op {op}",
    )

    return {
        "ok": True,
        "operation": op,
        "source": body.source,
        "target": body.target,
        "dataset": conn.dataset,
        "update": update,
    }
