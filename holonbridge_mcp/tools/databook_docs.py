"""DataBook documents as RDF: convert in both directions, read one back from the store."""

from __future__ import annotations

from ..session import mcp, _call


@mcp.tool()
async def databook_to_rdf(
    databook: str,
    doc_iri: str | None = None,
    parse_payloads: bool = False,
) -> dict:
    """Describe a whole DataBook as RDF, keeping prose and blocks in order.

    Unlike ``create_holon``, which lifts one Turtle block out and drops the rest,
    this keeps the document: frontmatter, every Markdown passage, and every
    fenced block whatever its language (Turtle, SPARQL, Python, JSON...). The
    order is an ``rdf:List`` on the document node, so it survives storage and can
    be queried. Each block keeps its ``databook:id``, other header comments, and
    ``mode=...`` directives.

    Returns ``rdf`` (Turtle), the ``doc_iri``, and a summary of the blocks. Store
    it with ``store_databook``, not ``push_turtle``: merging the same document twice
    adds a second sequence. The round trip
    through ``rdf_to_databook`` is canonical rather than byte-exact: line endings,
    blank lines between segments and header-comment order are normalised;
    every block's source and every prose passage come back unchanged.

    ``parse_payloads=True`` also parses each RDF block into a named graph
    (the result is TriG, for inspection; do not push that). A block marked
    ``mode=printed``, ``hidden`` or ``reference`` is left as text.
    """
    return await _call(
        "POST",
        "/databook/to-rdf",
        json_body={"databook": databook, "doc_iri": doc_iri, "parse_payloads": parse_payloads},
    )


@mcp.tool()
async def rdf_to_databook(
    rdf: str,
    format: str = "turtle",
    doc_iri: str | None = None,
) -> dict:
    """Render the DataBook that an RDF description (from ``databook_to_rdf``) stands for.

    ``format`` is ``turtle`` or ``trig``. Give ``doc_iri`` when the RDF describes
    more than one document. Only the source-of-truth triples are read, so the
    derived ones (title, payload graphs) can be edited without effect.
    """
    return await _call(
        "POST",
        "/databook/from-rdf",
        json_body={"rdf": rdf, "format": format, "doc_iri": doc_iri},
    )


@mcp.tool()
async def render_stored_databook(graph: str, doc: str | None = None) -> dict:
    """Read a DataBook stored in ``graph`` and render it back to Markdown.

    ``doc`` is the document IRI; omit it when the graph holds exactly one (a 409
    lists the candidates when it holds several). Subject to the same read
    permissions as ``get_graph``.
    """
    return await _call("GET", "/databook/render", params={"graph": graph, "doc": doc})


@mcp.tool()
async def get_databook_sequence(graph: str, doc: str | None = None) -> dict:
    """List a stored DataBook's segments (prose and blocks) in document order.

    The index is worked out from the stored list at query time; no position is
    stored. Use it to find where a block sits without rendering the document.
    """
    return await _call("GET", "/databook/sequence", params={"graph": graph, "doc": doc})


@mcp.tool()
async def store_databook(databook: str, graph_iri: str, doc_iri: str | None = None) -> dict:
    """Store a whole DataBook, prose and blocks in order, in a graph dedicated to it.

    Replaces what the document left in ``graph_iri`` before, so storing an edited
    version updates it in place. The graph must be empty or hold only this
    document; if it holds anything else the call is refused (409, with the first
    foreign subjects) and nothing is written. Needs the replace grant on the
    graph. Read it back with ``render_stored_databook`` or list its segments with
    ``get_databook_sequence``.
    """
    return await _call(
        "POST",
        "/databook/store",
        json_body={"databook": databook, "graph_iri": graph_iri, "doc_iri": doc_iri},
    )
