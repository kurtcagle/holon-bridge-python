"""Holon catalog tools: list, read and change which holons a dataset has and
which graphs make up each one.

Thin wrappers over ``/catalog`` on the REST bridge; all authorisation lives
there. Reading is open to any identified caller. Creating a holon, declaring
or retiring a graph, and adding or removing a reference are administrator-only
for now.

A catalogued holon owns any number of top-level graphs per role (shape, scene,
event, fluent, named-query, reactor) and may *reference* graphs it does not
own, so inheriting a shared ontology or a parent's shapes is an explicit edge,
never implied. A dataset with no catalogued holons behaves as it always has.
"""

from __future__ import annotations

from urllib.parse import quote

from ..session import mcp, _call


def _path(holon: str) -> str:
    return quote(holon, safe=":")


@mcp.tool()
async def list_catalog_holons() -> dict:
    """List this dataset's catalogued holons, each with its graphs and
    references, plus ``implicit_root``: what a holon that is not in the
    catalog resolves to (today's dataset-wide graphs, with 'fluent' sharing
    the events graph).

    Not every holon needs to be catalogued. A holon earns an entry when it
    wants graphs of its own or wants to inherit from other graphs on purpose.
    """
    return await _call("GET", "/catalog/holons")


@mcp.tool()
async def get_catalog_holon(holon: str) -> dict:
    """One catalogued holon, by IRI or slug: its graphs per role (with
    ordinal and active/retired status), its references, and ``read_scope``,
    the graphs it reads for each role with its own first and inherited ones
    after. A graph is listed here whether or not anything has been written to
    it yet.
    """
    return await _call("GET", f"/catalog/holon/{_path(holon)}")


@mcp.tool()
async def create_catalog_holon(
    slug: str,
    label: str | None = None,
    roles: list[str] | None = None,
    restricted: bool = False,
) -> dict:
    """Catalogue a new holon. Administrator-only.

    The bridge mints the identity: ``urn:holon:{slug}-{uuid}``, and each graph
    as ``{holon}:g:{role}:{n}``. ``slug`` is 1-64 characters of lowercase
    letters, digits and single hyphens, and unique in the dataset. ``roles``
    defaults to scene, fluent and event; it must include 'scene' and may use
    shape, scene, event, fluent, named-query, reactor, report and evidence.
    An evidence graph holds what has arrived and not been vetted: a query scoped
    to the holon reads it only when it names the graph.

    Declaring a graph costs nothing: it exists in the store only once
    something is written to it, via ``create_holon`` with ``holon`` and
    ``role``. Fluent and event are separate graphs for a new holon.

    ``restricted=True`` makes the holon read-gated from the start; see
    ``set_holon_read_access``.
    """
    body: dict = {"slug": slug}
    if label is not None:
        body["label"] = label
    if roles is not None:
        body["roles"] = roles
    if restricted:
        body["restricted"] = True
    return await _call("POST", "/catalog/holon", json_body=body)


@mcp.tool()
async def add_holon_graph(holon: str, role: str) -> dict:
    """Declare one more graph for a role on a catalogued holon and return its
    IRI. Administrator-only. Ordinals only go up: a retired graph's number is
    never reused.
    """
    return await _call("POST", f"/catalog/holon/{_path(holon)}/graph", json_body={"role": role})


@mcp.tool()
async def retire_holon_graph(graph: str) -> dict:
    """Retire a catalogued graph. Administrator-only.

    It drops out of every read scope but stays owned (nobody else can claim
    its IRI) and its data is untouched. A holon's last active scene graph
    cannot be retired.
    """
    return await _call("POST", "/catalog/graph/retire", json_body={"graph": graph})


@mcp.tool()
async def adopt_catalog_holon(
    slug: str,
    label: str | None = None,
    roles: list[str] | None = None,
    graphs: dict[str, list[str]] | None = None,
    restricted: bool = False,
) -> dict:
    """Catalogue a holon over graphs the dataset already has, so nothing moves.
    Administrator-only.

    With no ``graphs`` the holon owns the dataset's own scene, events, shape,
    named-query and trigger graphs (``event`` and ``fluent`` share the events graph):
    the dataset's implicit root made explicit, with a minted ``urn:holon:{slug}-{uuid}``.
    Use it to name an existing dataset such as ``ds:chloe`` so queries can be scoped to
    it, reads restricted, it exported, or subordinate holons extracted from it with
    ``extract_catalog_holon``. ``roles`` limits which of the dataset's own graphs are
    adopted (must include 'scene'); ``graphs`` (role -> existing graph IRIs) replaces or
    adds graphs for a role. Refused if another holon already owns a graph or if it is a
    bridge system graph (registries, catalog, ontology, taxonomy, audit).

    Existing subjects are not rewritten: their IRIs and graphs stay as they are.
    ``restricted=True`` gates the adopted graphs for everyone but administrators and
    named readers, so use it deliberately on a whole dataset.
    """
    body: dict = {"slug": slug}
    if label is not None:
        body["label"] = label
    if roles is not None:
        body["roles"] = roles
    if graphs is not None:
        body["graphs"] = graphs
    if restricted:
        body["restricted"] = True
    return await _call("POST", "/catalog/adopt", json_body=body)


@mcp.tool()
async def extract_catalog_holon(
    holon: str,
    slug: str,
    subjects: list[str],
    label: str | None = None,
    roles: list[str] | None = None,
    inherit_references: bool = True,
) -> dict:
    """Move a set of subjects out of a catalogued holon into a new, subordinate
    holon. Administrator-only.

    Every triple with one of ``subjects`` as its subject moves from the parent's own
    scene graphs into the new holon's first scene graph, and the fluent ledger entries
    of any of them move from the parent's fluent graphs into the new holon's fluent
    graph. Subject IRIs do not change. In the same single update the new holon is
    catalogued and linked: it is ``isPartOf`` the parent, and each moved subject is
    ``isPartOf`` it. The new holon inherits the parent's read restriction and, unless
    ``inherit_references`` is false, a copy of its references.

    Refused if a subject has a blank-node object (nothing is moved), if the parent has
    no description of a subject, or if the slug is taken. Not done: renaming, moving
    event/shape graphs, firing fluent triggers, leaving a portal behind.
    """
    body: dict = {"slug": slug, "subjects": subjects, "inherit_references": inherit_references}
    if label is not None:
        body["label"] = label
    if roles is not None:
        body["roles"] = roles
    return await _call("POST", f"/catalog/holon/{_path(holon)}/extract", json_body=body)


@mcp.tool()
async def set_holon_read_access(holon: str, restricted: bool) -> dict:
    """Restrict (``restricted=True``) or reopen reads of a catalogued holon's
    graphs. Administrator-only.

    A restricted holon's graphs can then be read only by an administrator, a
    person the holon names with ``holon:grantsRead`` in the holons graph, or
    the holder of a read delegation naming the graph. The holon stays listed;
    its content is what is gated. Default for a new holon: open.
    """
    return await _call(
        "POST", f"/catalog/holon/{_path(holon)}/read-access", json_body={"restricted": restricted}
    )


@mcp.tool()
async def add_holon_reference(
    holon: str, graph: str, role: str, order: int | None = None
) -> dict:
    """Let a catalogued holon see a graph it does not own, as ``role``.
    Administrator-only.

    ``role`` is one of shape, scene, event, fluent, named-query, reactor,
    evidence, ontology or taxonomy. Lower ``order`` means higher precedence among the
    holon's references; the default is after the last. Refused if the graph
    is the holon's own, if the same (graph, role) is already referenced, or
    if it would make the holon depend on itself through other holons.
    """
    body: dict = {"graph": graph, "role": role}
    if order is not None:
        body["order"] = order
    return await _call("POST", f"/catalog/holon/{_path(holon)}/reference", json_body=body)


@mcp.tool()
async def remove_holon_reference(holon: str, reference: str) -> dict:
    """Remove one reference from a catalogued holon. Administrator-only.
    ``reference`` is the reference IRI shown in the holon's entry.
    """
    return await _call(
        "DELETE", f"/catalog/holon/{_path(holon)}/reference", params={"reference": reference}
    )
