"""Find the catalogued holon that holds a resource which has no catalog entry.

A holon's own scene graphs often describe resources that are not holons in their
own right: a to-do holon's tasks, for example, live in its scene graph, joined to
the list and to each other by sub-properties of ``holon:isPartOf``
(``chloe:isTaskIn``, ``chloe:subtaskOf``). Such a resource has no catalog entry,
so ``GET /holon`` on it used to take the dataset-wide path and find nothing: no
state and no neighbours. :func:`resolve_holder` finds the holon to read it from
instead, and ``routes/holon_routes.py`` reads it under that holon's graphs.
"""

from __future__ import annotations

from .conn import Conn
from .fuseki import FusekiClient
from .holon_catalog import HolonGraphs, safe_graph, snapshot


async def resolve_holder(client: FusekiClient, conn: Conn, iri: str) -> HolonGraphs | None:
    """The catalogued holon that holds ``iri`` as a member resource, or ``None``.

    The rule is deliberately narrow, so nothing readable before changes:

    - ``iri`` must be the subject of a triple in an *active own scene graph* of a
      catalogued holon (the graphs ``get_holon`` reads a catalogued holon's state
      and structure from).
    - If the dataset-wide holons or scene graph also describes ``iri``, the answer
      is ``None``: the resource keeps the dataset-wide read it always had.
    - If more than one holon holds it, the answer is ``None`` too, rather than a
      guess between them.

    The caller must still apply the holon read gate to the holder's graphs, as it
    does for a catalogued holon read directly.
    """
    if not safe_graph(iri):
        return None
    rows = await client.select(
        conn, f"SELECT DISTINCT ?g WHERE {{ GRAPH ?g {{ <{iri}> ?p ?o }} }}"
    )
    graphs = {
        b["g"]["value"]
        for b in rows.get("results", {}).get("bindings", [])
        if "g" in b
    }
    if not graphs or graphs & {conn.holons_graph, conn.scene_graph}:
        return None
    snap = await snapshot(client, conn)
    holders: set[str] = set()
    for graph in graphs:
        owner = snap.owner.get(graph)
        entry = snap.entries.get(owner) if owner else None
        if entry is not None and not entry.implicit and graph in entry.own("scene"):
            holders.add(entry.holon)
    if len(holders) != 1:
        return None
    return snap.entries[holders.pop()]
