"""Named-rule tools, plus the raw graph_op these write modes are built from."""

from __future__ import annotations

from ..session import mcp, _call


@mcp.tool()
async def list_named_rules(rule_status: str | None = None, holon: str | None = None) -> dict:
    """List registered named rules with their target graphs and write modes.

    Filter by ``Active``, ``Suspended``, or ``Deprecated``. Rules run in
    declared ``order``; a rule with no order runs after those that have one.
    ``validateWith`` lists the shapes graphs a rule's result must meet.

    ``holon`` (IRI or slug of a catalogued holon) lists that holon's rules: those
    in the reactor graphs it owns, then those it references, then the dataset's.
    An id in more than one keeps the first, and the shadowed one is reported in
    ``warnings``. See ``list_catalog_holons``.
    """
    params = {
        k: v for k, v in {"rule_status": rule_status, "holon": holon}.items() if v
    }
    return await _call("GET", "/named-rules", params=params or None)


@mcp.tool()
async def get_named_rule(rule_id: str, holon: str | None = None) -> dict:
    """Full definition of one named rule, including its CONSTRUCT body.

    ``holon`` resolves the id in that holon's registry instead of the dataset's."""
    return await _call(
        "GET", f"/named-rule/{rule_id}", params={"holon": holon} if holon else None
    )


@mcp.tool()
async def run_named_rule(
    rule_id: str,
    params: dict | None = None,
    write_mode: str | None = None,
    target_graph: str | None = None,
    dry_run: bool = False,
    holon: str | None = None,
) -> dict:
    """Run a named rule, materialising its CONSTRUCT into the target graph.

    ``write_mode`` overrides the rule's own: ``Append`` adds, ``Replace``
    makes the target exactly this output, ``Sync`` reconciles — inserting what
    is newly derived and removing what the rule no longer derives. Sync is the
    mode that makes a rule safely re-runnable. Supply ``$this`` in ``params``
    to bind a focus node. Suspended and deprecated rules are refused.

    You need write access to the graph this run writes (replace access too for
    ``Replace``, ``Sync`` and ``Supersede``) and read access to what the rule
    reads; a 403 says which is missing.

    A rule with ``validateWith`` is checked against those SHACL shapes before it
    writes. A violation is a 422, nothing is written, and the answer says what
    broke. Warnings don't stop it and come back under ``validation``.

    ``target_graph`` overrides the rule's own registered target for this run
    only. Point a rule at a scratch graph to materialise its output somewhere
    inspectable without touching what it would normally write to — useful for
    seeing what a rule would produce, or for running a reduction rule against
    a candidate state before deciding whether to commit it.

    ``holon`` (IRI or slug of a catalogued holon) finds the rule in that holon's
    registry and runs it for the holon: the CONSTRUCT reads only the holon's
    graphs and the ones it references (Fuseki only), and the target must be an
    active graph the holon owns (400 otherwise).
    """
    body: dict = {
        "params": params or {},
        "write_mode": write_mode,
        "target_graph": target_graph,
        "dry_run": dry_run,
    }
    if holon is not None:
        body["holon"] = holon
    return await _call("POST", f"/named-rule/{rule_id}/run", json_body=body)


@mcp.tool()
async def run_all_named_rules(
    params: dict | None = None, stop_on_error: bool = True, holon: str | None = None
) -> dict:
    """Fire every active rule once, in order.

    A single pass, not a fixpoint. A self-feeding rule — transitive closure,
    for instance — needs calling repeatedly until ``triplesAdded`` is zero.

    ``holon`` runs that holon's rules, each as for ``run_named_rule`` with
    ``holon``; a rule aimed outside the holon's own graphs is reported in ``errors``.
    """
    body: dict = {"params": params or {}, "stop_on_error": stop_on_error}
    if holon is not None:
        body["holon"] = holon
    return await _call("POST", "/named-rules/run", json_body=body)


@mcp.tool()
async def reload_named_rules(holon: str | None = None) -> dict:
    """Re-read the named-rule registry, discarding the cached copy.

    ``holon`` names a catalogued holon whose merged registry to drop as well."""
    return await _call(
        "POST", "/named-rules/reload", params={"holon": holon} if holon else None
    )


@mcp.tool()
async def graph_op(
    operation: str, target: str, source: str | None = None, silent: bool = True
) -> dict:
    """Run a SPARQL graph-management operation.

    One of ``clear``, ``drop``, ``create`` (target only) or ``copy``, ``move``,
    ``add`` (source and target). These are what the rule write modes are built
    from, and are available directly.
    """
    return await _call(
        "POST",
        "/graph-op",
        json_body={
            "operation": operation,
            "target": target,
            "source": source,
            "silent": silent,
        },
    )
