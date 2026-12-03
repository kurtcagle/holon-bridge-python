"""Holon catalog routes: list, read and change which holons a dataset has and
which graphs make up each one.

Reads are open to any identified caller (v1 keeps read parity with the rest of
the bridge; see plan decision D7). Every change goes through
``acl.check_write`` against the catalog graph, which allows administrators and
nobody else, whatever grants anyone holds -- so loosening who may create holons
later is one function (:func:`_require_catalog_writer`), not a hunt through
the routes.

A change is made by the bridge, as the caller, to the ``catalog`` graph. It is
audited as a mutation with that graph as its target.

Nothing here writes data into a holon's graphs. A graph declared through these
routes does not exist in the store until something is written to it (the
catalog declares eagerly and the store materialises lazily); ``POST /holon``
with ``holon`` and ``role`` is how content gets there.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from .. import audit
from .. import holon_catalog as hc
from .. import holon_extract as hx
from ..acl import check_write
from ..deps import AnimusDep, ClientDep, ConnDep
from ..fuseki import FusekiError

router = APIRouter(prefix="/catalog", tags=["catalog"])


async def _require_catalog_writer(conn, client, animus) -> None:
    """403 unless the caller may write the catalog graph (administrators)."""
    if animus.person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="unresolved identity")

    async def query_fn(q: str) -> dict:
        return await client.select(conn, q)

    audit.annotate(graphs=[conn.catalog_graph])
    decision = await check_write(
        query_fn, conn.holons_graph, person=animus.person, target=conn.catalog_graph
    )
    audit.annotate(authorised_by=decision.matched_grant, authorised_reason=decision.reason)
    if not decision.allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=decision.reason)


def _refused(exc: hc.CatalogError) -> HTTPException:
    return HTTPException(exc.status, detail={"error": exc.code, "message": str(exc)})


class CreateHolonRequest(BaseModel):
    slug: str = Field(
        ...,
        description="Short name, 1-64 characters of lowercase letters, digits and single hyphens. Unique in this dataset.",
    )
    label: str | None = Field(default=None, description="Human-readable label.")
    roles: list[str] = Field(
        default_factory=lambda: list(hc.DEFAULT_ROLES),
        description=(
            "Roles to declare one graph for. Must include 'scene'. From "
            f"{list(hc.HOLON_ROLES)}. Declaring a graph costs nothing: it "
            "exists in the store only once something is written to it."
        ),
    )
    restricted: bool = Field(
        default=False,
        description="Create the holon read-restricted (see POST /catalog/holon/{id}/read-access).",
    )


class AdoptRequest(BaseModel):
    slug: str = Field(..., description="Short name, as for create. Unique in this dataset.")
    label: str | None = Field(default=None, description="Human-readable label.")
    roles: list[str] | None = Field(
        default=None,
        description=(
            "Which of the dataset's own content graphs to adopt, by role (scene, event, fluent, "
            "shape, named-query, reactor). Default: all of them, so the holon is the implicit "
            "root made explicit. Must include 'scene'. Event and fluent share the events graph."
        ),
    )
    graphs: dict[str, list[str]] | None = Field(
        default=None,
        description=(
            "role -> existing graph IRIs to own instead of the dataset's own graph for that "
            "role (or in addition to the roles listed). Refused if another holon owns one, or "
            "if it is a bridge system graph."
        ),
    )
    restricted: bool = Field(
        default=False,
        description="Adopt as read-restricted. This gates the adopted graphs for everyone but administrators, readers named by holon:grantsRead and read-delegation holders.",
    )


class ReadAccessRequest(BaseModel):
    restricted: bool = Field(
        ...,
        description=(
            "true: only an administrator, a person the holon names with holon:grantsRead, "
            "or a holder of a read delegation naming a graph may read the holon's graphs. "
            "false: readable as any other graph is (the default)."
        ),
    )


class ExtractRequest(BaseModel):
    slug: str = Field(..., description="Slug of the new holon (same rules as create).")
    subjects: list[str] = Field(
        ...,
        min_length=1,
        max_length=hx.MAX_SUBJECTS,
        description=(
            "IRIs of the subjects to move out of the parent. Every triple with one of "
            "them as subject moves from the parent's own scene graphs to the new holon's "
            "first scene graph; their fluent ledger entries move from the parent's fluent "
            "graphs to the new holon's first fluent graph. IRIs are unchanged."
        ),
    )
    label: str | None = Field(default=None, description="Human-readable label for the new holon.")
    roles: list[str] = Field(
        default_factory=lambda: list(hc.DEFAULT_ROLES),
        description="Roles to declare for the new holon; must include 'scene'.",
    )
    inherit_references: bool = Field(
        default=True,
        description="Copy the parent's graph references to the new holon (default), so the subjects are read in the same context.",
    )


class AddGraphRequest(BaseModel):
    role: str = Field(..., description=f"One of {list(hc.HOLON_ROLES)}.")


class RetireGraphRequest(BaseModel):
    graph: str = Field(..., description="IRI of a catalogued graph.")


class AddReferenceRequest(BaseModel):
    graph: str = Field(..., description="IRI of a graph this holon should see without owning it.")
    role: str = Field(
        ...,
        description=f"The role to inherit it as; one of {list(hc.REFERENCE_ROLES)}.",
    )
    order: int | None = Field(
        default=None,
        ge=1,
        description="Position among this holon's references; lower is higher precedence. Default: after the last.",
    )


@router.get("/holons")
async def list_holons(conn: ConnDep, client: ClientDep, animus: AnimusDep) -> dict:
    """Every catalogued holon in this dataset, and the implicit root a
    dataset with no catalog resolves to."""
    try:
        holons = await hc.list_holons(client, conn)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {
        "dataset": conn.dataset,
        "catalog_graph": conn.catalog_graph,
        "count": len(holons),
        "holons": [h.as_dict() for h in holons],
        "implicit_root": hc.implicit_root(conn).as_dict(),
    }


@router.get("/holon/{holon:path}")
async def get_holon_entry(holon: str, conn: ConnDep, client: ClientDep, animus: AnimusDep) -> dict:
    """One catalogued holon, by IRI or slug, with its graphs and references.
    Includes the read scope for each role, own graphs first."""
    try:
        entry = await hc.resolve(client, conn, holon)
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    if entry is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"error": "not_catalogued", "message": f"{holon!r} is not a catalogued holon"},
        )
    return _with_scope(entry)


def _with_scope(entry: hc.HolonGraphs) -> dict:
    roles = hc.HOLON_ROLES + ("ontology", "taxonomy")
    scope = {
        role: [{"graph": e.iri, "source": e.source} for e in entry.read_scope(role)]
        for role in roles
        if entry.read_scope(role)
    }
    return {**entry.as_dict(), "read_scope": scope}


@router.post("/holon", status_code=status.HTTP_201_CREATED)
async def create_entry(
    body: CreateHolonRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Catalogue a new holon: mint its IRI and declare its graphs, in one
    atomic write. Administrators only."""
    await _require_catalog_writer(conn, client, animus)
    try:
        entry = await hc.create_entry(
            client, conn, slug=body.slug, label=body.label, roles=body.roles,
            restricted=body.restricted,
        )
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return _with_scope(entry)


@router.post("/adopt", status_code=status.HTTP_201_CREATED)
async def adopt_entry(
    body: AdoptRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Catalogue a holon over graphs the dataset already has, so no data moves.
    Administrators only.

    With no ``graphs`` the holon owns the dataset's own scene, events, shapes,
    named-query and trigger graphs: the implicit root made explicit, with a minted
    identity. That gives it a name to scope queries, restrict reads, export and
    ``extract`` from. Existing subjects are not changed; see the plan for what
    adoption does not do.
    """
    await _require_catalog_writer(conn, client, animus)
    try:
        entry = await hc.adopt_entry(
            client,
            conn,
            slug=body.slug,
            label=body.label,
            roles=body.roles,
            graphs=body.graphs,
            restricted=body.restricted,
        )
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    audit.annotate(graphs=[conn.catalog_graph, *entry.scope_graphs()])
    return _with_scope(entry)


@router.post("/holon/{holon:path}/extract", status_code=status.HTTP_201_CREATED)
async def extract_holon(
    holon: str, body: ExtractRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Move a set of subjects out of a catalogued holon into a new, subordinate one.
    Administrators only.

    The new holon's entry, the move and the containment links are one SPARQL Update,
    so they succeed or fail together. The new holon is ``isPartOf`` the parent and
    each moved subject ``isPartOf`` the new holon; subjects keep their IRIs. It inherits
    the parent's read restriction. Refused (409) if a moved subject has a blank-node
    object, 404 if the parent owns no description of a subject. See
    :mod:`holonbridge.holon_extract` for what is and is not moved.
    """
    await _require_catalog_writer(conn, client, animus)
    try:
        done = await hx.extract(
            client,
            conn,
            holon,
            slug=body.slug,
            subjects=body.subjects,
            label=body.label,
            roles=body.roles,
            inherit_references=body.inherit_references,
        )
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    audit.annotate(graphs=[conn.catalog_graph, *done.holon.scope_graphs()])
    return {**done.as_dict(), "entry": _with_scope(done.holon)}


@router.post("/holon/{holon:path}/read-access")
async def set_read_access(
    holon: str, body: ReadAccessRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Restrict or reopen reads of a catalogued holon's graphs. Administrators only.

    A restricted holon's graphs -- through ``/sparql`` (named or scoped by ``holon``),
    ``GET /graph``, ``GET /holon`` and the other routes that authorise a query -- may be
    read by an administrator, by a person the holon names with ``holon:grantsRead``
    (written to the holons graph like ``grantsWrite``), or by a holder of a read
    delegation naming the graph. The holon's catalog entry stays listable: what is
    restricted is its content, not that it exists.
    """
    await _require_catalog_writer(conn, client, animus)
    try:
        entry = await hc.set_read_access(client, conn, holon, restricted=body.restricted)
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {"holon": entry.holon, "restricted": entry.restricted}


@router.post("/holon/{holon:path}/graph", status_code=status.HTTP_201_CREATED)
async def add_graph(
    holon: str, body: AddGraphRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Declare one more graph for a role on a catalogued holon. Administrators only."""
    await _require_catalog_writer(conn, client, animus)
    try:
        iri = await hc.add_graph(client, conn, holon, body.role)
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {"holon": holon, "role": body.role, "graph": iri}


@router.post("/graph/retire")
async def retire_graph(
    body: RetireGraphRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Retire a catalogued graph: it leaves every read scope but stays owned,
    and its data is untouched. Administrators only."""
    await _require_catalog_writer(conn, client, animus)
    try:
        await hc.retire_graph(client, conn, body.graph)
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {"graph": body.graph, "status": hc.RETIRED}


@router.post("/holon/{holon:path}/reference", status_code=status.HTTP_201_CREATED)
async def add_reference(
    holon: str, body: AddReferenceRequest, conn: ConnDep, client: ClientDep, animus: AnimusDep
) -> dict:
    """Let a holon see a graph it does not own, as a given role. Administrators only."""
    await _require_catalog_writer(conn, client, animus)
    try:
        ref = await hc.add_reference(
            client, conn, holon, body.graph, body.role, order=body.order
        )
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {
        "holon": holon,
        "reference": ref.iri,
        "graph": ref.graph,
        "role": ref.role,
        "order": ref.order,
    }


@router.delete("/holon/{holon:path}/reference")
async def remove_reference(
    holon: str,
    conn: ConnDep,
    client: ClientDep,
    animus: AnimusDep,
    reference: str = Query(..., description="The reference's IRI, from the holon's entry."),
) -> dict:
    """Remove one reference from a holon. Administrators only."""
    await _require_catalog_writer(conn, client, animus)
    try:
        await hc.remove_reference(client, conn, holon, reference)
    except hc.CatalogError as exc:
        raise _refused(exc) from exc
    except FusekiError as exc:
        raise HTTPException(exc.status or 502, detail=exc.as_dict()) from exc
    return {"holon": holon, "removed": reference}
