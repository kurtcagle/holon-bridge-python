"""Running a rule takes the access to do what the rule does.

A rule runs as the bridge. So whoever runs it must be able to write the graph the run writes, in
the way its write mode does, and to read what its CONSTRUCT reads. ``alice`` is an administrator
and ``jane`` is not. ``test_rule_permissions_jena.py`` repeats this on a real Fuseki.
"""

from __future__ import annotations

import pytest

from .test_rule_validation import EX, PREFIXES, make_world, triple, world  # noqa: F401

RAW = 'ex:t1 ex:raw "on time" .'
STAGE = """
    ex:first a build:Stage ; build:id "first" ; build:transformer "rule" ; build:rule "derive" ;
        build:order 1 .
"""


def allow(world, graph: str, *how: str) -> None:  # noqa: F811
    for predicate in how:
        world.load(
            world.graph("holons"),
            f"<{graph}> <https://w3id.org/holon/{predicate}> <urn:{world.ds}:person:jane> .",
        )


@pytest.fixture
def rules(world):  # noqa: F811
    world.load(world.source, RAW)
    world.rule(shapes=[])
    return world


# --- writing --------------------------------------------------------------------------------


def test_reaching_a_rule_is_not_enough_to_run_it(rules):
    assert rules.target in rules.run(403, who="jane")
    assert rules.lines() == set()


def test_write_access_to_the_target_is_enough_to_append(rules):
    allow(rules, rules.target, "grantsWrite")
    assert rules.run(who="jane")["triplesAdded"] == 1
    assert rules.lines() == {triple("t1", "on time")}


@pytest.mark.parametrize("mode", ["Replace", "Sync", "Supersede", "replace"])
def test_a_mode_that_rewrites_the_graph_needs_replace_access_too(rules, mode):
    rules.load(rules.target, 'ex:t9 ex:status "late" .')
    allow(rules, rules.target, "grantsWrite")
    rules.run(403, who="jane", write_mode=mode)
    assert rules.lines() == {triple("t9", "late")}
    allow(rules, rules.target, "grantsReplace")
    rules.run(who="jane", write_mode=mode)
    assert triple("t1", "on time") in rules.lines()


def test_the_mode_of_the_rule_itself_counts_when_the_request_names_none(world):  # noqa: F811
    world.load(world.source, RAW)
    world.rule(shapes=[], mode="Replace")
    allow(world, world.target, "grantsWrite")
    world.run(403, who="jane")
    world.run(who="jane", write_mode="Append")


@pytest.mark.parametrize("mode", ["Append", "Replace"])
def test_another_target_needs_access_of_its_own(rules, mode):
    private = rules.graph("persona:advisor:user:alice")
    rules.load(private, 'ex:diary ex:entry "mine" .')
    allow(rules, rules.target, "grantsWrite", "grantsReplace")
    for graph in (private, rules.graph("holons"), rules.graph("named-rules")):
        before = rules.lines(graph)
        rules.run(403, who="jane", target_graph=graph, write_mode=mode)
        assert rules.lines(graph) == before


@pytest.mark.parametrize("who", ["alice", "jane"])
def test_a_target_that_is_no_graph_is_refused_to_everybody(rules, who):
    rules.load(rules.graph("other"), RAW)
    for target in (
        f"urn:x> ; DROP GRAPH <{rules.graph('other')}> ; CREATE GRAPH <urn:x",
        "relative",
        "http://example.org/a/../b",
    ):
        rules.run(403, who=who, target_graph=target)
    assert rules.lines(rules.graph("other"))


def test_an_administrator_needs_no_grants_but_cannot_write_the_audit_log(rules):
    rules.run(write_mode="Replace")
    rules.run(403, target_graph=rules.graph("audit"))


# --- reading --------------------------------------------------------------------------------


def test_a_rule_does_not_read_for_somebody_what_they_cannot_read(world):  # noqa: F811
    private = world.graph("persona:advisor:user:alice")
    world.load(private, 'ex:diary ex:raw "mine" .')
    world.rule(shapes=[], body=(
        f"CONSTRUCT {{ ?s <{EX}status> ?o }} WHERE {{ GRAPH <{private}> {{ ?s <{EX}raw> ?o }} }}"
    ))
    allow(world, world.target, "grantsWrite")
    assert world.run(403, who="jane")["error"] == "rule_not_readable"
    assert world.lines() == set()
    world.run()


def test_a_parameter_cannot_name_a_graph_the_caller_cannot_read(world):  # noqa: F811
    private = world.graph("persona:advisor:user:alice")
    world.load(private, 'ex:diary ex:raw "mine" .')
    world.load(world.source, RAW)
    world.rule(
        shapes=[],
        body=f"CONSTRUCT {{ ?s <{EX}status> ?o }} WHERE {{ GRAPH {{{{from}}}} {{ ?s <{EX}raw> ?o }} }}",
        extra='; hb:parameter [ hb:name "from" ; hb:datatype "xsd:anyURI" ]',
    )
    allow(world, world.target, "grantsWrite")
    world.run(403, who="jane", params={"from": private})
    assert world.lines() == set()
    world.run(who="jane", params={"from": world.source})
    assert world.lines() == {triple("t1", "on time")}


# --- the other ways to run one --------------------------------------------------------------


def test_run_all_runs_what_the_caller_may_and_reports_the_rest(rules):
    rules.rule("second", shapes=[], target=rules.graph("open"))
    allow(rules, rules.graph("open"), "grantsWrite")
    done = rules.call("POST", "/named-rules/run", who="jane", stop_on_error=False)
    assert [r["ruleId"] for r in done["results"]] == ["second"]
    assert [e["ruleId"] for e in done["errors"]] == ["derive"]
    assert rules.lines() == set()


def _pipeline(world, manifest: str) -> None:  # noqa: F811
    world.call("POST", "/pipeline", id="nightly", manifest=PREFIXES + manifest)


def test_a_pipeline_is_refused_before_its_first_stage_runs(rules):
    """The first stage would be allowed; the second would not."""
    rules.rule("second", shapes=[], target=rules.graph("closed"))
    _pipeline(rules, STAGE + """
        ex:second a build:Stage ; build:id "last" ; build:transformer "rule" ;
            build:rule "second" ; build:order 2 .""")
    allow(rules, rules.target, "grantsWrite")
    done = rules.call("POST", "/pipeline-run", who="jane", pipeline="nightly", wait=True)
    assert done["status"] == "Failed" and "nothing was run" in done["error"]
    assert rules.graph("closed") in done["error"] and done["stages"] == []
    assert rules.lines() == set()
    allow(rules, rules.graph("closed"), "grantsWrite")
    done = rules.call("POST", "/pipeline-run", who="jane", pipeline="nightly", wait=True)
    assert [s["status"] for s in done["stages"]] == ["Completed", "Completed"]


def test_the_target_a_pipeline_stage_names_is_the_one_checked(rules):
    _pipeline(rules, STAGE.replace(
        "build:order 1", f"build:order 1 ; build:targetGraph <{rules.graph('closed')}>"
    ))
    allow(rules, rules.target, "grantsWrite")
    done = rules.call("POST", "/pipeline-run", who="jane", pipeline="nightly", wait=True)
    assert done["status"] == "Failed" and rules.lines(rules.graph("closed")) == set()


def test_ingest_cannot_be_used_to_start_a_pipeline_past_the_check(rules):
    _pipeline(rules, STAGE)
    allow(rules, rules.graph("open"), "grantsWrite")
    done = rules.call(
        "POST", "/ingest", who="jane", turtle=f"{triple('x', 'y')} .",
        graph_iri=rules.graph("open"), pipeline="nightly", wait=True,
    )
    assert done["status"] == "Failed" and "nothing was run" in done["error"]
    assert rules.lines() == set()


@pytest.mark.parametrize("path", ["/pipeline-run", "/ingest"])
def test_a_pipeline_out_of_reach_reads_as_unknown(rules, path):
    _pipeline(rules, STAGE)
    allow(rules, rules.target, "grantsWrite")
    (entry,) = rules.call("GET", "/pipelines")["pipelines"]
    rules.load(rules.graph("holons"), f"""
        <urn:{rules.ds}:toolset:ops> a <https://w3id.org/holon/Toolset> .
        <{entry["graph"]}> <https://w3id.org/holon/isPartOf> <urn:{rules.ds}:toolset:ops> .""")
    body = {"turtle": f"{triple('x', 'y')} .", "graph_iri": rules.target} if path == "/ingest" else {}
    detail = rules.call("POST", path, 404, who="jane", pipeline="nightly", wait=True, **body)
    assert detail["error"] == "unknown_pipeline"
    assert triple("t1", "on time") not in rules.lines()
