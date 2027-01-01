"""Named-query routes.

The registry is cached per connection — keyed by ``(url, dataset)`` — which
is why no ``conn.overridden`` guard appears here. A cache that cannot be
addressed across datasets cannot leak across them either; the guard exists
for process-global state, and this deliberately is not that.

CHANGED 2026-08-18: every route here now requires a resolved identity
(``AnimusDep``), which none of them did before -- same shape as the
``/endpoint`` and ``/holon`` breaking changes already shipped. Toolset
reachability (``toolset.resolve_reachable``) is per-persona, so listing,
reading, or running a named query can't be answered without knowing who's
asking and what they're currently switched to. A caller that was hitting
any of these with only a bearer token will start getting a 401 and needs
to send ``X-Holon-Animus-Id`` like every other identity-gated route.

Toolset filtering gates listing AND running, not just listing — see the
design doc's §2 for why a boundary that hides a tool from the list but
still executes it on request isn't really a boundary. A caller asking for
a query outside their reachable set gets the same 404 shape as an unknown
id, so a restricted tool never differentially confirms its own existence
to someone who can't reach it.

``personas.get()`` returns a short persona name ("advisor"), the same shape
``resolve_reachable`` itself takes (see toolset.py). ``bind_persona_param``
needs the full Persona IRI instead — converted once, right before that
call, via ``conn.persona_graph`` — since it has no ``Conn`` to convert
with itself.

CHANGED 2026-08-28: added ``GET /named-query/{id}/schema``
(named_query_schema). Renders the query's declared ``Parameter`` list as a
SHACL NodeShape via ``holonbridge.params.shacl_shape_for_query`` -- derived
from the exact same declarations ``apply_query_params`` binds against, so
there is one source of truth for "what does this query accept" rather than
a hand-authored shape that can drift from the real {{placeholder}}/VALUES
bindings. Goes through ``_load_and_authorise`` like get/run, so a query
outside the caller's reachable set 404s here too -- the same
indistinguishability the module docstring above already establishes for
get and run applies to the schema as well: a restricted query's parameter
contract is exactly the kind of thing that would differentially confirm
its existence to someone who can't reach it, so it gets the same treatment,
not an exception.

CHANGED 2026-09-02: added ``POST /named-query`` (register_named_query) and
``DELETE /named-query/{id}`` (delete_named_query). Every route above this
change is read-only against the registry; nothing in this file, or
anywhere else in the bridge, could previously *write* one -- named
queries had to be hand-authored as Turtle and pushed through
``/graph/push`` or a raw ``sparql_update``, with no gate specific to "may
this caller install a named query" as distinct from "may this caller
write to this graph".

There is deliberately no separate "named update" concept or route.
``sparql_kind.classify`` already tells ``run_named_query`` below whether a
bound query's body is a read or an update, and dispatches to
``client.select``/``client.construct`` or ``client.update`` accordingly --
a registered ``hb:NamedQuery`` whose ``hb:sparql`` happens to be an
INSERT/DELETE already runs correctly today. What was missing was purely
the write path, not a second read path for a different body shape. See
the ``holon-named-queries`` skill for the full design writeup, including
why this is a *definer's-rights* shape (the sensitive check happens once,
at registration, not on every invocation) and what that implies for how
carefully registration itself has to be gated.

Registration is gated more heavily than an ordinary registry write for
exactly that reason: every registration requires ``check_write`` on the
named-queries graph itself (installing *something* is an ordinary content
write), but a body that ``classify()`` calls an update ADDITIONALLY
passes ``authorize_update`` -- the same gate ``routes/sparql.py``'s
``_authorize_write`` applies to a raw ``POST /sparql/update`` -- with each
``{{placeholder}}`` replaced by a stand-in of its declared datatype (see
``_authorize_update_body_refs``, CHANGED 2026-12-08). Once
installed, ``run_named_query`` gates invocation by Toolset reachability
alone, not by the invoker's own graph-write grants, so if registration
didn't check the referenced graphs, any caller who could write so much as
a label into the named-queries graph could install a query that clears
someone else's graph, and any Toolset member could then run it. Deletion
is gated by ``check_replace`` instead, matching ``drop_pipeline``/
``DELETE /graph``: removing already-registered content is destructive,
not an append.

CHANGED 2026-12-03 (holon catalog, Phase 6a): every route here takes an
optional ``holon`` (IRI or slug of a catalogued holon). Without it nothing
changes. With it the registry is the holon's: its own ``named-query`` graphs
first, then those it references, then the dataset graph (see
``holon_registry``); an id found twice resolves to the first and the shadowed
one is reported as a warning. Reading a registry reaches its graphs, so a
caller who may not read a restricted holon (or one it references) gets 403.
``run`` additionally scopes a read to the holon's graphs through the SPARQL
Protocol dataset parameters (Fuseki only); an update names its graphs itself,
as registration checked. ``register`` writes into the holon's first own
``named-query`` graph (409 ``no_registry_graph`` when it has none: add one
with ``add_holon_graph``) and ``delete`` removes only from a graph the holon
owns, never from an inherited or dataset one (409 ``not_own_registry``).

CHANGED 2026-12-31: ``run`` asks what the caller may do, not only whether they can
reach the query. A read is checked as ``POST /sparql/select`` checks the same text:
the caller must be able to read every graph it reads, its ``targetGraph`` included,
and a graph that is not named outright (``GRAPH ?g``) is for administrators. An update keeps the definer's rights described above,
unless a parameter picks its graph: then the caller needs the access a raw update
does. See ``trigger_authz.authorize_stored_update``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..acl import analyse_graph_refs, authorize_update, check_replace, check_write
from ..deps import AnimusDep, ClientDep, ConnDep, PersonasDep, RegistryDep
from ..fuseki import FusekiError
from ..holon_registry import RegistryView, registry_view
from .holon_scope import authorize_stored_query, holon_view, scope_dataset
from ..trigger_hook import after_write_update
from ..named_queries import (
    apply_query_params,
    load_holon_named_queries,
    load_named_queries,
)
from ..params import (
    STAND_IN_NS,
    Parameter,
    ParameterError,
    shacl_shape_for_query,
    substitute_stand_ins,
)
from ..sparql_kind import classify, form
from ..sparql_text import plain_iri
from ..toolset import bind_persona_param, resolve_reachable
from ..turtle import literal
from .graphs import authorize_graph_read

router = APIRouter(tags=["named-queries"])
KIND = "named-queries"

#: Namespace this route registers new hb: queries under. Matches the
#: existing hb: scheme's own namespace (holonbridge/named_queries.py's
#: HB_NAMESPACE) and the per-parameter synthetic path convention
#: holonbridge/params.py already uses (_PARAM_PATH_NS).
HB = "https://w3id.org/holonbridge/"


def _query_node(query_id: str) -> str:
    return f"{HB}query/{query_id}"


class RunRequest(BaseModel):
    params: dict[str, object] = Field(default_factory=dict)
    dry_run: bool = Field(
        default=False, description="return the bound SPARQL without executing it"
    )
    graph: str | None = None
    holon: str | None = Field(
        default=None,
        description="IRI or slug of a catalogued holon: read its registry, and run reads against its graphs",
    )


class ParameterSpec(BaseModel):
    name: str = Field(..., min_length=1)
    datatype: str | None = None
    description: str = ""
    required: bool = False
    default: str | None = None


class RegisterNamedQueryRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    sparql: str = Field(..., min_length=1)
    label: str | None = None
    description: str | None = None
    target_graph: str | None = None
    params: list[ParameterSpec] = Field(default_factory=list)
    holon: str | None = Field(
        default=None,
        description="IRI or slug of a catalogued holon: register into its own named-query graph",
    )


def _not_found(query_id: str, available_ids: list[str]) -> HTTPException:
    """Same 404 shape whether the id is genuinely unknown or just outside
    this caller's reachable set -- see this module's docstring for why
    that indistinguishability is the point, not an accident."""
    return HTTPException(
        status.HTTP_404_NOT_FOUND,
        detail={
            "error": "unknown_named_query",
            "id": query_id,
            "available": available_ids,
        },
    )


async def _reachable_ids(result, conn, client, persona: str | None) -> set[str]:
    """The subset of `result.queries` (by id) this persona can reach.
    Shared by list/get/run so all three agree on exactly the same set —
    resolved once per request, not cached, since it depends on the
    caller's current persona switch, not just the dataset. `persona` is
    the short name, passed straight through to resolve_reachable, which
    does its own conversion to the full Persona IRI.
    """

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    id_by_iri = {q.iri: q.id for q in result.queries}
    reachable_iris = await resolve_reachable(
        query_fn, conn, persona=persona, candidate_iris=list(id_by_iri)
    )
    return {id_by_iri[iri] for iri in reachable_iris}


async def _holon_view(holon: str, conn, client, animus) -> RegistryView:
    return await holon_view(holon, conn, client, animus, role="named-query")


async def _registry(
    conn, client, animus, cache, holon: str | None, *, refresh: bool = False
):
    """``(LoadResult, RegistryView | None)``: the dataset registry when no holon is
    named (exactly as before), otherwise the holon's merged registry."""
    if not holon:
        result = await cache.get(
            client, conn, kind=KIND, loader=load_named_queries, refresh=refresh
        )
        return result, None
    view = await _holon_view(holon, conn, client, animus)

    async def loader(c, cn):
        return await load_holon_named_queries(c, cn, view.graphs)

    result = await cache.get(
        client, conn, kind=view.cache_kind(KIND), loader=loader, refresh=refresh
    )
    return result, view


@router.get("/named-queries")
async def list_named_queries(
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
    vocabulary: str | None = Query(default=None, pattern="^(hb|hquery)$"),
    filter: str | None = Query(default=None, description="substring match on id or label"),
    refresh: bool = Query(default=False),
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    result, view = await _registry(conn, client, animus, cache, holon, refresh=refresh)

    persona, _source = personas.get(person_id=animus.person, dataset=conn.dataset)
    reachable_ids = await _reachable_ids(result, conn, client, persona)

    queries = [q for q in result.queries if q.id in reachable_ids]
    if vocabulary:
        queries = [q for q in queries if q.vocabulary == vocabulary]
    if filter:
        needle = filter.lower()
        queries = [
            q for q in queries if needle in q.id.lower() or needle in q.label.lower()
        ]

    envelope: dict = {
        "dataset": conn.dataset,
        "graph": conn.graph("named-queries"),
        "count": len(queries),
        "queries": [q.summary() for q in queries],
        "warnings": result.warnings,
    }
    if view is not None:
        envelope["holon"] = view.holon.holon
        envelope["registries"] = [{"graph": s.graph, "origin": s.origin} for s in view.sources]
        for entry, query in zip(envelope["queries"], queries):
            entry["registry"] = query.registry
    return envelope


async def _load_and_authorise(
    query_id: str, conn, client, animus, personas, cache, holon: str | None = None
):
    """Load the registry, resolve this caller's reachable set, and return
    the query if both known and reachable — otherwise raise the shared
    404. Centralised so get/run/schema can't drift on what "reachable"
    means. With ``holon`` the registry is that holon's merged one; the view comes
    back with the query so ``run`` can scope to it.
    """
    result, view = await _registry(conn, client, animus, cache, holon)
    query = result.by_id(query_id)
    available_ids = [q.id for q in result.queries]
    if query is None:
        raise _not_found(query_id, available_ids)

    persona, _source = personas.get(person_id=animus.person, dataset=conn.dataset)
    reachable_ids = await _reachable_ids(result, conn, client, persona)

    if query.id not in reachable_ids:
        raise _not_found(query_id, sorted(reachable_ids))

    return query, persona, view


@router.get("/named-query/{query_id}")
async def get_named_query(
    query_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    query, _persona, _view = await _load_and_authorise(
        query_id, conn, client, animus, personas, cache, holon
    )
    return {**query.detail(), "registry": query.registry} if holon else query.detail()


@router.get("/named-query/{query_id}/schema")
async def named_query_schema(
    query_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    """SHACL parameter shape for a named query.

    Intended for a form/widget-generating client that needs to know a
    query's parameter contract (name, datatype-or-IRI, required, default,
    description) without parsing ``databook:param``-style directives or
    the query body itself. The shape is generated fresh from the
    registry's own ``Parameter`` declarations on every call, not stored —
    so it can never drift from what ``run`` actually binds against.
    """
    query, _persona, _view = await _load_and_authorise(
        query_id, conn, client, animus, personas, cache, holon
    )
    return {
        "id": query.id,
        "iri": query.iri,
        "parameters": query.summary()["parameters"],
        "shapesTurtle": shacl_shape_for_query(query.id, query.iri, query.params),
    }


@router.post("/named-query/{query_id}/run")
async def run_named_query(
    query_id: str,
    body: RunRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    personas: PersonasDep,
    cache: RegistryDep,
) -> dict:
    query, persona, view = await _load_and_authorise(
        query_id, conn, client, animus, personas, cache, body.holon
    )

    persona_iri = conn.persona_graph(persona) if persona else None
    params = bind_persona_param(
        body.params,
        persona_iri=persona_iri,
        declares_persona="persona" in query.declared,
    )

    try:
        bound = apply_query_params(query, params)
    except ParameterError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"error": "parameter_error", "id": query_id, "message": str(exc)},
        ) from exc

    if bound.missing:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "missing_parameters",
                "id": query_id,
                "missing": bound.missing,
                "strategy": bound.strategy,
            },
        )

    envelope = {
        "id": query.id,
        "vocabulary": query.vocabulary,
        "strategy": bound.strategy,
        "bound": bound.bound,
        "unused": bound.unused,
        "sparql": bound.sparql,
    }

    if view is not None:
        envelope["holon"] = view.holon.holon

    if body.dry_run:
        return {**envelope, "executed": False}

    graph = body.graph or query.target_graph
    kind = classify(bound.sparql)
    if kind != "update" and body.graph and body.graph != query.target_graph:
        # The definition was checked when it was registered; this graph is the caller's choice.
        await authorize_graph_read(body.graph, conn, client, animus)

    dataset: dict[str, object] = {}
    if view is not None and kind != "update":
        dataset = await scope_dataset(view, body.graph, query.target_graph, conn, client, animus)
        graph = None
        envelope["scope"] = list(dataset["named_graphs"])  # type: ignore[arg-type]

    await authorize_stored_query(
        query, bound.sparql, conn, client, animus,
        default_graph=graph, scope_graphs=dataset.get("named_graphs", ()),
    )
    try:
        if kind == "update":
            await client.update(conn, bound.sparql)
            await after_write_update(
                client, conn, bound.sparql, source=f"named update {query.id!r}"
            )
            return {**envelope, "executed": True, "ok": True}

        if form(bound.sparql) in {"CONSTRUCT", "DESCRIBE"}:
            turtle = await client.construct(
                conn, bound.sparql, default_graph=graph, **dataset
            )
            return {**envelope, "executed": True, "turtle": turtle}

        results = await client.select(conn, bound.sparql, default_graph=graph, **dataset)
        return {**envelope, "executed": True, "results": results}
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc


@router.post("/named-queries/reload")
async def reload_named_queries(
    conn: ConnDep,
    client: ClientDep,
    cache: RegistryDep,
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    """Registry cache maintenance, not tool access — deliberately left
    ungated by identity/Toolset, same as before this change. Reloading
    doesn't reveal or run anything; it just discards a cached copy.
    """
    cache.invalidate(conn, KIND)
    if holon:
        # Dropping the kind dropped every holon's merged view with it. Nothing is
        # reloaded or counted here: a count would be a read of the holon's
        # registry, and this route is not gated on who is asking.
        try:
            entry = await registry_view(client, conn, holon, "named-query")
        except FusekiError as exc:
            raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
        if entry is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail={"error": "unknown_holon", "message": f"no catalogued holon {holon!r}"},
            )
        return {"ok": True, "dataset": conn.dataset, "holon": entry.holon.holon}
    result = await cache.get(
        client, conn, kind=KIND, loader=load_named_queries, refresh=True
    )
    return {
        "ok": True,
        "dataset": conn.dataset,
        "count": len(result.queries),
        "warnings": result.warnings,
    }


# --- registration ---------------------------------------------------------


def _declared(body: RegisterNamedQueryRequest) -> dict[str, Parameter]:
    return {
        p.name: Parameter(name=p.name, datatype=p.datatype, default=p.default)
        for p in body.params
    }


def _is_update(body: RegisterNamedQueryRequest) -> bool:
    """Whether the body will run as an update, asked of the text that will run.

    ``run`` classifies the text with its values in. Asked of the raw body, the answer can
    differ: in ``PREFIX a: {{p}} DROP ...`` a placeholder hides the keyword, so the body
    registered as "unknown", with no check, and then ran as an update."""
    return "update" in {
        classify(body.sparql),
        classify(substitute_stand_ins(body.sparql, _declared(body)).sparql),
    }


async def _authorize_update_body_refs(
    body: RegisterNamedQueryRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> None:
    """For a body that classifies as an update: apply the gate a raw
    ``POST /sparql/update`` gets (routes/sparql.py's _authorize_write, i.e.
    :func:`authorize_update`) to the update as it will actually run. See this
    module's docstring for why registration, not just invocation, is where
    this has to be checked.

    CHANGED 2026-12-08: an update that takes ``{{placeholder}}`` parameters
    could not be registered at all. The check parsed the raw body, a bare
    placeholder is not SPARQL, so every parameterised update was refused as
    unparseable; quoting the placeholder to get past that made it register
    and then break when run, because substitution renders a complete,
    already-quoted term. The body is now parsed with each placeholder
    replaced by a stand-in of its declared datatype
    (:func:`params.substitute_stand_ins`), the same shape substitution
    produces at run time. A placeholder that supplies a graph name is refused,
    since which graph it reaches is not known until it runs.

    Also from that date, the check is :func:`authorize_update` itself rather
    than ``check_write`` over :func:`extract_graph_refs`. The older check saw
    only fixed graph IRIs, so an update whose graph came from a variable
    (``INSERT { GRAPH ?g ... } WHERE { VALUES ?g { <g> } }``) reported no
    graphs and registered unchecked, to run later with no check at all. It is
    now refused, as it is on the raw update route; wholesale operations need
    replace access and default-graph writes are admin-only, as there.
    """
    stand_ins = substitute_stand_ins(body.sparql, _declared(body))
    if stand_ins.failed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=(
                "sparql could not be parsed for graph references; denied, not "
                "assumed safe (no stand-in value fits the declared datatype of "
                f"{', '.join(stand_ins.failed)})"
            ),
        )

    analysis = analyse_graph_refs(stand_ins.sparql)
    if analysis is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=(
                "sparql could not be parsed for graph references; denied, not "
                "assumed safe (an update-form named query requires write "
                "access to every graph it touches, checked at registration). "
                "Each {{placeholder}} is replaced by a complete term when the "
                "query runs, a quoted literal or, for an IRI datatype, <iri>: "
                "write it bare, not inside quotes or angle brackets"
            ),
        )

    from_params = sorted(analysis.all_refs & stand_ins.iris)
    if from_params:
        names = ", ".join(iri[len(STAND_IN_NS):] for iri in from_params)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=(
                f"a parameter ({names}) supplies a graph name; which graph the "
                "update reaches would not be known until it runs, so it cannot "
                "be checked at registration. Name each graph explicitly"
            ),
        )

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    decision = await authorize_update(
        query_fn, conn.holons_graph, person=animus.person, sparql_text=stand_ins.sparql
    )
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{decision.reason} (referenced by the sparql body)",
        )


def _render_registration_turtle(
    body: RegisterNamedQueryRequest, registered_at: str, node_iri: str | None = None
) -> str:
    """Turtle for one hb:NamedQuery resource plus its hb:parameter blank
    nodes. Property local names match holonbridge/named_queries.py's
    _QUERY_FIELDS/_PARAM_FIELDS precedence-first aliases exactly, so the
    loader reads back exactly what this writes.
    """
    node = f"<{node_iri or _query_node(body.id)}>"

    lines = [
        f"{node} a <{HB}NamedQuery> ;",
        f"  <{HB}id> {literal(body.id)} ;",
        f"  <{HB}sparql> {literal(body.sparql)} ;",
    ]
    if body.label:
        lines.append(f"  <{HB}label> {literal(body.label)} ;")
    if body.description:
        lines.append(f"  <{HB}description> {literal(body.description)} ;")
    if body.target_graph:
        lines.append(f"  <{HB}targetGraph> <{body.target_graph}> ;")
    lines.append(
        "  <" + HB + "registeredAt> "
        + literal(registered_at, datatype="<http://www.w3.org/2001/XMLSchema#dateTime>")
        + " ."
    )

    param_links: list[str] = []
    param_blocks: list[str] = []
    for i, p in enumerate(body.params):
        pnode = f"_:param{i}"
        param_links.append(f"{node} <{HB}parameter> {pnode} .")
        fields = [f"{pnode} <{HB}name> {literal(p.name)} ;"]
        if p.datatype:
            fields.append(f"  <{HB}datatype> {literal(p.datatype)} ;")
        if p.description:
            fields.append(f"  <{HB}description> {literal(p.description)} ;")
        fields.append(f"  <{HB}required> {'true' if p.required else 'false'} ;")
        if p.default is not None:
            fields.append(f"  <{HB}default> {literal(p.default)} ;")
        fields[-1] = fields[-1][:-1] + "."  # trailing " ;" -> " ."
        param_blocks.append("\n".join(fields))

    return "\n".join(lines + param_links + param_blocks)


@router.post("/named-query")
async def register_named_query(
    body: RegisterNamedQueryRequest,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    cache: RegistryDep,
) -> dict:
    """Register (or overwrite) a named query in the hb: vocabulary.

    See this module's docstring for the full ACL reasoning. Short version:
    check_write on the named-queries graph always; a body that classifies
    as an update additionally needs check_write on every graph it itself
    references. hb: only -- an hquery: entry's richer typed-Parameter
    shape still needs hand-authored Turtle pushed directly (e.g. via
    /graph/push); see the holon-named-queries skill.
    """
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")

    registry = conn.graph("named-queries")
    node_iri = _query_node(body.id)
    replaces: list[str] = []
    view: RegistryView | None = None

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    if body.holon:
        view = await _holon_view(body.holon, conn, client, animus)
        if not view.own_graphs:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "error": "no_registry_graph",
                    "message": (
                        f"{view.holon.holon} owns no named-query graph; add one with "
                        "add_holon_graph (role 'named-query') first"
                    ),
                },
            )
        # An id this holon already registers is overwritten where it is; a new one
        # goes into the first own graph. Inherited and dataset definitions are not
        # touched: the holon's own definition shadows them.
        registry = view.own_graphs[0]
        node_iri = f"{view.holon.holon}:query:{body.id}"
        existing = (await _registry(conn, client, animus, cache, body.holon))[0].by_id(body.id)
        if existing is not None and existing.registry in view.own_graphs:
            registry = existing.registry  # type: ignore[assignment]
            if existing.iri != node_iri:
                replaces.append(existing.iri)

    decision = await check_write(
        query_fn, conn.holons_graph, person=animus.person, target=registry
    )
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=f"{decision.reason} (graph: {registry})"
        )

    if body.target_graph and not plain_iri(body.target_graph):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="target_graph must be an absolute IRI, with no '.' or '..' steps",
        )
    if _is_update(body):
        await _authorize_update_body_refs(body, conn, client, animus)

    registered_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    insert_body = _render_registration_turtle(body, registered_at, node_iri)
    removed = "".join(
        f"DELETE WHERE {{ GRAPH <{registry}> {{ <{iri}> hb:parameter ?param . ?param ?pp ?oo }} }} ;\n"
        f"DELETE WHERE {{ GRAPH <{registry}> {{ <{iri}> ?p ?o }} }} ;\n"
        for iri in [node_iri, *replaces]
    )

    update = f"""PREFIX hb: <{HB}>
{removed}INSERT DATA {{ GRAPH <{registry}> {{
{insert_body}
}} }}"""

    try:
        await client.update(conn, update)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    cache.invalidate(conn, KIND)
    return {
        "ok": True,
        "id": body.id,
        "iri": node_iri,
        "graph": registry,
        "kind": "update" if _is_update(body) else classify(body.sparql),
        **({"holon": view.holon.holon} if view is not None else {}),
    }


@router.delete("/named-query/{query_id}")
async def delete_named_query(
    query_id: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    cache: RegistryDep,
    holon: str | None = Query(default=None, description="IRI or slug of a catalogued holon"),
) -> dict:
    """Remove a registered named query. check_replace on the registry
    graph -- removing already-registered content is destructive, wholesale
    on that entry, the same tier as drop_pipeline / DELETE /graph, not an
    ordinary append-shaped write.
    """
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")

    registry = conn.graph("named-queries")

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    async def _check() -> None:
        decision = await check_replace(
            query_fn, conn.holons_graph, person=animus.person, target=registry
        )
        if not decision.allowed:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail=f"{decision.reason} (graph: {registry})"
            )

    if not holon:
        # Permission before existence, as it always was on the dataset registry.
        await _check()
    result, view = await _registry(conn, client, animus, cache, holon)
    query = result.by_id(query_id)
    if query is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"error": "unknown_named_query", "id": query_id},
        )
    if view is not None:
        # Only a graph the holon owns: an inherited or dataset definition is
        # removed at its source, where its own owner's ACL applies.
        if query.registry not in view.own_graphs:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "error": "not_own_registry",
                    "message": (
                        f"{query_id!r} comes from <{query.registry}>, which "
                        f"{view.holon.holon} does not own; delete it there"
                    ),
                },
            )
        registry = query.registry  # type: ignore[assignment]
        await _check()

    node = f"<{query.iri}>"
    update = f"""PREFIX hb: <{HB}>
DELETE WHERE {{ GRAPH <{registry}> {{ {node} ?p ?o }} }} ;
DELETE WHERE {{ GRAPH <{registry}> {{ {node} hb:parameter ?param . ?param ?pp ?oo }} }}"""

    try:
        await client.update(conn, update)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    cache.invalidate(conn, KIND)
    return {
        "ok": True,
        "id": query_id,
        "graph": registry,
        **({"holon": view.holon.holon} if view is not None else {}),
    }
