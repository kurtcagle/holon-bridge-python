"""Stored validation reports: say where they go, and record one.

``POST /validate`` and the write gate compute a SHACL report and return it.
These routes keep one. ``POST /validation-report`` validates graphs *as they
stand in the store* (no payload: this is a state check, not a write preview)
and writes the report into the holon's ``report`` graph, so later queries can ask
whether the data is valid without rerunning validation. See
``holonbridge.validation_report`` for the vocabulary and for why reports are
append-only.

``GET /validation-report/location`` answers "where would a report for this holon
be written?" without validating anything.

Who may do what, using rules the bridge already has rather than new ones:

- Every graph the run *reads* (the graphs validated, the shapes, any context)
  goes through ``acl.authorize_query`` as a probe SELECT naming them, exactly as
  ``GET /graph`` does, so a persona graph needs a ReadGrant and a restricted
  holon's graphs need its read grant.
- The report graph needs ``acl.check_write``, as for any append. It is checked
  before validation starts, so an unauthorised caller costs the store nothing.
- With ``holon`` named, every graph the request names must lie inside that
  holon's read scope (its own graphs and those it references): 400 otherwise.
  The report cannot be used to pull an unrelated graph into a holon's record.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from .. import audit
from .. import delegation as dg
from .. import holon_catalog as hc
from .. import shacl as shacl_mod
from .. import validation_report as vr
from ..acl import authorize_query, check_write, extract_graph_refs
from ..deps import AnimusDep, ClientDep, ConnDep
from ..fuseki import FusekiError
from ..ingest import write_turtle_to_graph

router = APIRouter(prefix="/validation-report", tags=["validation-report"])


def _refused(exc: vr.ReportError | hc.CatalogError) -> HTTPException:
    return HTTPException(exc.status, detail={"error": exc.code, "message": str(exc)})


def _safe(iri: str) -> str:
    try:
        return dg.safe_iri(iri)
    except dg.DelegationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


class RecordReportRequest(BaseModel):
    target_graphs: list[str] = Field(
        ...,
        min_length=1,
        max_length=20,
        description=(
            "The graphs to validate, as they stand. More than one are merged into a scratch "
            "copy first (nothing in the store changes), which is how data, a draft graph and a "
            "decision log are checked as the one body of data they are."
        ),
    )
    holon: str | None = Field(
        default=None,
        description=(
            "IRI or slug of the catalogued holon the report belongs to. It decides where the "
            "report is stored (its report graph), the default shapes, and which graphs the "
            "request may name. Omit for the dataset's own: urn:{dataset}:validation-reports."
        ),
    )
    shapes_graph: str | list[str] | None = Field(
        default=None,
        description=(
            "Shapes graph(s) to validate against. Default: the holon's own shape graphs and "
            "those it references, or urn:{dataset}:shacl for the dataset."
        ),
    )
    context_graphs: list[str] = Field(
        default_factory=list,
        max_length=20,
        description=(
            "Read-only graphs merged into the scratch copy before validating, for shapes that "
            "need the ontology or taxonomy visible. With a holon they must lie in its scope."
        ),
    )
    merge_context: bool = Field(
        default=False,
        description="Also merge the dataset's own context graphs (its ontology and taxonomy).",
    )


async def _require_reads(conn, client, animus, graphs: list[str]) -> None:
    """403 unless the caller may read every graph this run reads."""
    probe = "SELECT * WHERE { " + " ".join(f"GRAPH <{g}> {{ ?s ?p ?o }}" for g in graphs) + " }"
    if extract_graph_refs(probe) != set(graphs):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="graph IRIs could not be read as graph references",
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


@router.get("/location")
async def report_location(
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    holon: str | None = Query(default=None, description="IRI or slug; omit for the dataset's own"),
) -> dict:
    """Where a validation report for ``holon`` is stored. Writes nothing.

    ``declared`` is false for a catalogued holon with no report graph (one created
    before the role existed): the response then names the call that adds one.
    """
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    try:
        target = await vr.resolve_report_graph(client, conn, holon)
    except vr.ReportError as exc:
        if exc.code == "no_report_graph":
            return {
                "holon": holon,
                "declared": False,
                "reportGraph": None,
                "message": str(exc),
            }
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {
        "holon": target.holon,
        "declared": True,
        "reportGraph": target.graph,
        "implicitRoot": target.holon is None,
    }


@router.post("")
async def record_report(
    body: RecordReportRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Validate graphs as stored and write the report into the holon's report graph."""
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")
    try:
        target = await vr.resolve_report_graph(client, conn, body.holon)
    except vr.ReportError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    entry = target.entry
    audit.annotate(graphs=[target.graph])

    targets = [_safe(g) for g in body.target_graphs]
    context = [_safe(g) for g in body.context_graphs]
    if isinstance(body.shapes_graph, str):
        named_shapes: list[str] | None = [_safe(body.shapes_graph)]
    elif body.shapes_graph:
        named_shapes = [_safe(g) for g in body.shapes_graph]
    else:
        named_shapes = None

    if not entry.implicit:
        scope = set(entry.scope_graphs())
        for graph in [*targets, *context, *(named_shapes or [])]:
            if graph not in scope:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error": "graph_outside_holon",
                        "message": f"{graph} is not one of {entry.holon}'s graphs or references",
                    },
                )

    if named_shapes is not None:
        shapes = named_shapes
    elif entry.implicit:
        shapes = [conn.shapes_graph]
    else:
        shapes = [e.iri for e in entry.read_scope("shape")]
        if not shapes:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "no_shapes",
                    "message": f"{entry.holon} has no shape graph; name one with shapes_graph",
                },
            )
    if body.merge_context:
        context = [*context, *conn.validation_context_graphs]
    context = list(dict.fromkeys(context))

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    decision = await check_write(
        query_fn, conn.holons_graph, person=animus.person, target=target.graph
    )
    audit.annotate(authorised_by=decision.matched_grant, authorised_reason=decision.reason)
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=f"{decision.reason} (graph: {target.graph})"
        )
    await _require_reads(conn, client, animus, list(dict.fromkeys([*targets, *shapes, *context])))

    try:
        report = await shacl_mod.validate_stored(
            client,
            conn,
            target_graphs=targets,
            shapes_graph=shapes if len(shapes) > 1 else shapes[0],
            context_graphs=context,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc

    created = datetime.now(timezone.utc)
    report_iri = vr.new_report_iri()
    graph = vr.build_report_graph(
        packs=[("local", report)],
        report_iri=report_iri,
        target_graphs=targets,
        shapes_graphs=shapes,
        holon=target.holon,
        created=created,
        validated_by=animus.person,
    )
    written = await write_turtle_to_graph(
        turtle=vr.report_turtle(graph),
        graph_iri=target.graph,
        mode="merge",
        shapes_graph=None,
        reduction_rule_id=None,
        conn=conn,
        client=client,
        shacl_required=False,
        shacl_delta=False,
        animus=animus,
    )
    return {
        "reportIri": report_iri,
        "reportGraph": target.graph,
        "holon": target.holon,
        "conforms": report.conforms,
        "violations": len(report.blocking),
        "warnings": len(report.advisory),
        "targetGraphs": targets,
        "shapesGraphs": shapes,
        "contextGraphs": context,
        "created": vr.timestamp(created),
        "write": written,
    }
