"""Working-store tools: a private place to change graphs before pushing the changes back.

The store lives on the bridge, one per person and MCP instance (``HOLONBRIDGE_INSTANCE``), and
survives restarts. This process keeps no state of its own.
"""

from __future__ import annotations

from ..session import _call, mcp


@mcp.tool()
async def get_working_store() -> dict:
    """What your working store holds: working copies and where each came from, private graphs,
    and how many copies have been made, pushed and discarded.

    A working store is your own RDF store beside Fuseki. Copy graphs in with
    ``check_out_graph``, change them with ``update_working_store``, see what changed with
    ``compare_working_graph``, and send it back with ``push_working_graph``. Nothing in Fuseki
    changes until you push. Administrators only.
    """
    return await _call("GET", "/working")


@mcp.tool()
async def check_out_graph(graph_iri: str, discard_changes: bool = False) -> dict:
    """Copy a graph from the current dataset into your working store, under the same IRI.

    Copies from several datasets can sit side by side: switch dataset and check out again. A
    graph that does not exist yet gives an empty copy, which is how you start a new one.
    Checking out a graph you already have refreshes it, and is refused if the copy has changes
    you never pushed, unless ``discard_changes`` is true (which loses them: ask first).

    Event, fluent and scene graphs can be copied and changed here, but not pushed: fluent state
    changes through ``update_fluent``.
    """
    body = {"graph": graph_iri, "discard_changes": discard_changes}
    return await _call("POST", "/working/check-out", json_body=body)


@mcp.tool()
async def query_working_store(query: str) -> dict:
    """Run a SPARQL SELECT, ASK, CONSTRUCT or DESCRIBE over your working store.

    With no ``GRAPH`` clause it reads every graph in the store merged, so it can join copies
    from different datasets. ``truncated`` is true if there were more results than returned.
    ``SERVICE`` is refused. Numbers, booleans and dates may be shown in a normal form
    (``1.50`` as ``1.5``); the original is not altered by that.
    """
    return await _call("POST", "/working/query", json_body={"query": query})


@mcp.tool()
async def update_working_store(update: str) -> dict:
    """Run a SPARQL update on your working store. Changes nothing in Fuseki.

    Name a graph for every change, e.g. ``INSERT DATA { GRAPH <urn:...> { ... } }``. Changing a
    working copy proposes a change to its original. Any other graph is private: a place for
    notes and trials that is never pushed. ``LOAD`` and ``SERVICE`` are refused.
    """
    return await _call("POST", "/working/update", json_body={"update": update})


@mcp.tool()
async def compare_working_graph(graph_iri: str, limit: int = 100) -> dict:
    """What a working copy adds and removes, compared with the graph as it was copied.

    ``blockedByBlankNodes`` lists changes that cannot be pushed because they touch a blank node
    the original already has.
    """
    return await _call("GET", "/working/changes", params={"graph": graph_iri, "limit": limit})


@mcp.tool()
async def push_working_graph(
    graph_iri: str, dry_run: bool = False, force_shrink: bool = False
) -> dict:
    """Send a working copy's changes to the dataset it was copied from, all or nothing.

    Only the added and removed triples are sent. Refused, with nothing written, if the original
    has changed since it was copied, if the result breaks the dataset's SHACL shapes, if you may
    not write there, or if the change touches an existing blank node or an inactive holon.
    ``dry_run`` runs every check without writing. ``force_shrink`` allows a push that removes
    over 90% of the graph; ask the person first.

    It goes to the copy's own dataset even if another one is selected now.
    """
    body = {"graph": graph_iri, "dry_run": dry_run, "force_shrink": force_shrink}
    return await _call("POST", "/working/push", json_body=body)


@mcp.tool()
async def discard_working_graph(graph_iri: str = "", everything: bool = False) -> dict:
    """Throw away one graph from your working store, or all of it with ``everything=true``.

    Unpushed changes and private graphs are lost for good; ask the person first. Fuseki is not
    affected.
    """
    body = {"graph": graph_iri or None, "everything": everything}
    return await _call("POST", "/working/discard", json_body=body)
