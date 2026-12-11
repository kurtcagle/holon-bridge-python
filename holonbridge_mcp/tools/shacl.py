"""P2 SHACL tools."""

from __future__ import annotations

from .. import session
from ..session import mcp, _call


@mcp.tool()
async def validate_turtle(
    turtle: str,
    shapes_graph: str | None = None,
    target_graph: str | None = None,
    mode: str = "auto",
    context: bool = True,
    merge_context: bool = False,
    dataset: str | None = None,
) -> dict:
    """Validate Turtle against a shapes graph already in the store.

    Passing ``target_graph`` validates the payload merged with that graph and
    reports only newly introduced violations, which is what the write path
    does. Without it, the payload is validated in isolation — useful, but it
    will flag cross-references the target graph would have satisfied.

    With no ``shapes_graph`` named, the dataset's context shapes graph
    (``urn:{dataset}:shacl-context``), if it has one, is also run against the
    target merged with the dataset's ontology and taxonomy, as the write path does
    (``context=False`` turns that off). ``merge_context=True`` instead
    validates the named ``shapes_graph`` against the target with the ontology
    merged in -- for trying a context pack before it is installed. Which
    graphs are merged is the dataset's choice; a request cannot name others.

    ``dataset`` (optional) sends this one call to the named dataset, ahead of
    your saved ``switch_dataset`` choice, without changing that choice. The
    bridge checks your access to the dataset you name, as for any call.
    """
    with session.dataset_for_call(dataset):
        return await _call(
            "POST",
            "/validate",
            json_body={
                "turtle": turtle,
                "shapes_graph": shapes_graph,
                "target_graph": target_graph,
                "mode": mode,
                "context": context,
                "merge_context": merge_context,
            },
        )


@mcp.tool()
async def get_report_graph(holon: str | None = None) -> dict:
    """Where a validation report for ``holon`` (IRI or slug) is stored.

    A catalogued holon keeps its reports in its own ``report`` graph;
    with no ``holon`` the answer is the dataset's
    ``urn:{dataset}:validation-reports``. ``declared`` is false for a holon
    created before the role existed -- add one with
    ``add_holon_graph(holon, role='report')``. Writes nothing.
    """
    return await _call(
        "GET", "/validation-report/location", params={"holon": holon} if holon else None
    )


@mcp.tool()
async def record_validation_report(
    target_graphs: list[str],
    holon: str | None = None,
    shapes_graph: str | list[str] | None = None,
    context_graphs: list[str] | None = None,
    merge_context: bool = False,
) -> dict:
    """Validate graphs as they stand in the store and keep the report.

    Unlike ``validate_turtle`` (a preview of a write, nothing kept), this
    checks the *current* state of ``target_graphs`` -- several are merged into
    a scratch copy first, so data, a draft graph and a decision log are
    validated as one body of data -- and appends the SHACL report to the
    holon's report graph (see ``get_report_graph``). Reports are never
    overwritten: "the current one" is the latest ``dcterms:created`` for a
    validated graph and shapes graph. Returns the report IRI, the graph it was
    written to, ``conforms`` and the violation and warning counts.

    ``holon`` (IRI or slug) chooses the report graph, supplies the default
    shapes (its own shape graphs and those it references) and limits which
    graphs the request may name to its own scope. ``context_graphs`` are
    merged read-only for shapes that need an ontology or taxonomy visible;
    ``merge_context=True`` adds the dataset's own. Needs write access to the
    report graph and read access to every graph named.
    """
    body: dict = {
        "target_graphs": target_graphs,
        "holon": holon,
        "shapes_graph": shapes_graph,
        "context_graphs": context_graphs or [],
        "merge_context": merge_context,
    }
    return await _call("POST", "/validation-report", json_body=body)
