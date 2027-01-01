"""Running a stored query takes the access to do what it does.

A stored query runs as the bridge. A read may return only what the caller could read by sending
the same text themselves. An update may be given to people without giving them its graph, but only
where the definition says which graph that is. ``alice`` is an administrator and ``jane`` is not.
``test_stored_query_permissions_jena.py`` repeats this on a real Fuseki.
"""

from __future__ import annotations

import pytest

from holonbridge.params import Parameter, ParameterError, substitute_params

from .test_rule_permissions import allow
from .test_rule_validation import EX, make_world, triple, world  # noqa: F401

READ = "SELECT ?s ?o WHERE { GRAPH %s { ?s ?p ?o } }"
GRAPH = {"name": "g", "datatype": "xsd:anyURI"}


@pytest.fixture
def stored(world):  # noqa: F811
    world.private = world.graph("persona:advisor:user:alice")
    world.load(world.private, 'ex:diary ex:entry "mine" .')
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    return world


def register(world, sparql: str, *params: dict, qid="q", status=200, who="alice", **more):  # noqa: F811
    return world.call(
        "POST", "/named-query", status, who, id=qid, sparql=sparql, params=list(params), **more
    )


def push(world, sparql: str, *params: str, qid="q", vocabulary="hb") -> None:  # noqa: F811
    """Put a definition straight into the registry graph, past the checks of registration."""
    text = sparql.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    declared = "".join(
        f' ; hb:parameter [ hb:name "{p}" ; hb:datatype "xsd:anyURI" ]' for p in params
    )
    world.load(world.graph("named-queries"), f"""
        <urn:{world.ds}:query:{qid}> a <https://w3id.org/{vocabulary}/NamedQuery> ;
            hb:id "{qid}" ; hb:sparql "{text}" {declared} .""".replace("/hb/", "/holonbridge/"))


def run(world, status=200, who="jane", qid="q", graph=None, **params):  # noqa: F811
    return world.call(
        "POST", f"/named-query/{qid}/run", status, who,
        params=params, **({"graph": graph} if graph else {}),
    )


def rows(answer: dict) -> list[str]:
    return [row["o"]["value"] for row in answer["results"]["results"]["bindings"]]


# --- reading --------------------------------------------------------------------------------


def test_a_parameter_cannot_name_a_graph_the_caller_cannot_read(stored):
    register(stored, READ % "{{g}}", GRAPH)
    refused = run(stored, 403, g=stored.private)
    assert refused["error"] == "query_not_readable" and "mine" not in str(refused)
    run(stored, 403, g=stored.graph("audit"))
    run(stored, 403, g="urn:x-arq:UnionGraph")
    assert rows(run(stored, g=stored.source)) == ["on time"]
    assert rows(run(stored, who="alice", g=stored.private)) == ["mine"]


def test_nor_can_a_definition(stored):
    register(stored, READ % f"<{stored.private}>")
    run(stored, 403)
    assert rows(run(stored, who="alice")) == ["mine"]


def test_nor_can_its_target_graph_or_the_graph_of_the_request(stored):
    register(stored, "SELECT ?s ?o WHERE { ?s ?p ?o }", target_graph=stored.private)
    run(stored, 403)
    run(stored, 403, graph=stored.private)
    assert rows(run(stored, graph=stored.source)) == ["on time"]


@pytest.mark.parametrize("body", [
    READ % "?g",
    "SELECT ?s ?o WHERE { VALUES ?g { {{g}} } GRAPH ?g { ?s ?p ?o } }",
    "SELECT ?s ?o WHERE { GRAPH ?g { ?s ?p ?o } FILTER(STR(?g) = STR({{g}})) }",
])
def test_a_query_over_graphs_it_does_not_name_is_for_administrators(stored, body):
    register(stored, body, GRAPH)
    run(stored, 403, g=stored.private)
    run(stored, 403, g=stored.source)
    assert "mine" in rows(run(stored, who="alice", g=stored.private))


def test_a_values_query_is_held_to_the_same(stored):
    push(stored, READ % "?g", "g", vocabulary="hquery")
    run(stored, 403, g=stored.private)
    assert rows(run(stored, who="alice", g=stored.private)) == ["mine"]


def test_a_construct_is_held_to_the_same(stored):
    register(stored, "CONSTRUCT { ?s ?p ?o } WHERE { GRAPH {{g}} { ?s ?p ?o } }", GRAPH)
    run(stored, 403, g=stored.private)
    assert "on time" in run(stored, g=stored.source)["turtle"]


def test_a_dry_run_reads_nothing_and_needs_no_access(stored):
    register(stored, READ % "{{g}}", GRAPH)
    shown = stored.call(
        "POST", "/named-query/q/run", who="jane", params={"g": stored.private}, dry_run=True
    )
    assert shown["executed"] is False and "results" not in shown


def test_a_projection_is_held_to_what_its_query_reads(stored):
    register(stored, READ % "{{g}}", GRAPH)
    stored.call("POST", "/named-projection", id="p", named_query="q", prompt_text="{{result}}")
    path = "/named-projection/p/run"
    assert "mine" not in str(stored.call("POST", path, 403, "jane", params={"g": stored.private}))
    assert "on time" in stored.call("POST", path, who="jane", params={"g": stored.source})["result"]
    assert "mine" in stored.call("POST", path, params={"g": stored.private})["result"]


def test_a_hook_is_held_to_what_its_query_reads(stored):
    register(stored, "CONSTRUCT { ?s ?p ?o } WHERE { GRAPH {{g}} { ?s ?p ?o } }", GRAPH)
    register(stored, "CONSTRUCT { ?s ?p ?o } WHERE { GRAPH <%s> { ?s ?p ?o } }" % stored.private,
             qid="fixed")
    register(stored, "CONSTRUCT { ?s ?p ?o } WHERE { GRAPH <%s> { ?s ?p ?o FILTER(?s != {{not}}) } }"
             % stored.source, {"name": "not", "datatype": "xsd:anyURI"}, qid="open")
    allow(stored, stored.graph("projections"), "grantsWrite")
    jane = {"who": "jane"}
    stored.call("POST", "/projection/hook", 403, id="no", target="x", named_query="fixed", **jane)
    for hook in ("q", "open"):
        stored.call("POST", "/projection/hook", id=hook, target="x", named_query=hook, **jane)
    stored.call("POST", "/projection/hook/q/run", 403, params={"g": stored.private}, **jane)
    mine = stored.call("POST", "/projection/hook/open/run", params={"not": "urn:x"}, **jane)
    assert "on time" in str(stored.call("GET", f"/projection/delivery/{mine['deliveryId']}", **jane))
    # Which graph alice's run read is not in the record, so only an administrator may collect it.
    hers = stored.call("POST", "/projection/hook/q/run", params={"g": stored.private})
    stored.call("GET", f"/projection/delivery/{hers['deliveryId']}", 403, **jane)
    assert "mine" in str(stored.call("GET", f"/projection/delivery/{hers['deliveryId']}"))


# --- writing --------------------------------------------------------------------------------

MARK = "INSERT { GRAPH %s { {{s}} <urn:example:status> \"done\" } } WHERE { }"
SUBJECT = {"name": "s", "datatype": "xsd:anyURI"}


def test_people_can_be_given_an_update_without_its_graph(stored):
    register(stored, MARK % f"<{stored.target}>", SUBJECT)
    run(stored, s=f"{EX}t1")
    assert stored.lines() == {triple("t1", "done")}


def test_but_a_value_cannot_pick_the_graph_for_them(stored):
    push(stored, MARK % "{{g}}", "g", "s")
    for graph in (stored.target, stored.private, stored.graph("holons")):
        before = stored.lines(graph)
        assert run(stored, 403, g=graph, s=f"{EX}t1")["error"] == "update_not_allowed"
        assert stored.lines(graph) == before
    allow(stored, stored.target, "grantsWrite")
    run(stored, g=stored.target, s=f"{EX}t1")
    assert stored.lines() == {triple("t1", "done")}


def test_not_even_one_the_definition_names_elsewhere(stored):
    body = MARK.replace("WHERE { }", f"WHERE {{ GRAPH <{stored.source}> {{ ?x ?y ?z }} }}")
    push(stored, body % "{{g}}", "g", "s")
    before = stored.lines(stored.source)
    run(stored, 403, g=stored.source, s=f"{EX}t1")
    assert stored.lines(stored.source) == before


def test_a_graph_picked_by_a_variable_is_refused_to_everybody(stored):
    push(stored, (MARK % "?g").replace("WHERE { }", "WHERE { VALUES ?g { {{g}} } }"), "g", "s")
    for who in ("alice", "jane"):
        run(stored, 403, who, g=stored.target, s=f"{EX}t1")
    assert stored.lines() == set()


# --- values ----------------------------------------------------------------------------------

QUOTED = """INSERT { GRAPH <%s> { ?s <urn:example:status> "done" } }
WHERE { GRAPH <%s> { ?s <urn:example:raw> ?o FILTER(STR(?s) = REPLACE('{{s}}', '"', '')) } }"""


def test_an_update_with_its_placeholder_in_quotes_still_finds_its_subject(stored):
    register(stored, QUOTED % (stored.target, stored.source), {"name": "s"})
    run(stored, s=f"{EX}it's")
    assert stored.lines() == set()
    run(stored, s=f"{EX}t1")
    assert stored.lines() == {triple("t1", "done")}


@pytest.mark.parametrize("text", ["it's", 'a "b" c', "\\", "\\'", "'", "x\ny", "'''", "{{t}}", "#"])
@pytest.mark.parametrize("wrap", ["%s", "REPLACE('%s', '^\"|\"$', '')", "REPLACE('''%s''', '^\"|\"$', '')"])
def test_any_text_arrives_as_it_was_given(stored, text, wrap):
    body = 'SELECT ?s ?o WHERE { BIND(%s AS ?o) }' % (wrap % "{{t}}")
    register(stored, body, {"name": "t"})
    assert rows(run(stored, t=text)) == [text]


@pytest.mark.parametrize("before", ["# don't\n", "# don't\r", "<urn:it's> ", "ex:it\\'s ", "?a < ?b "])
def test_a_quote_elsewhere_in_the_query_changes_nothing(before):
    assert substitute_params(before + "{{t}}", {"t": "it's"}).sparql == before + '"it\'s"'


def test_a_term_in_double_quotes_is_refused_and_a_number_is_not():
    with pytest.raises(ParameterError, match="inside quotes"):
        substitute_params('"{{t}}"', {"t": "a"})
    assert substitute_params('"{{t}}"', {"t": 5}).sparql == '"5"'


def test_an_iri_with_an_apostrophe_stays_inside_too():
    declared = {"t": Parameter(name="t", datatype="xsd:anyURI")}
    assert substitute_params("'{{t}}'", {"t": "urn:a'b"}, declared).sparql == r"'<urn:a\'b>'"
    assert substitute_params("{{t}}", {"t": "urn:a'b"}, declared).sparql == "<urn:a'b>"
