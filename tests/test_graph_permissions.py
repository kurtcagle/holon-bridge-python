"""A signed-in person reaches no graph they may not, whatever the request looks like.

Jane has no role. Bob's private graph holds ``SECRET``. Each case is a request that got at that
graph, through the real routes, before the change of 2026-12-29. Two backends run every case:
pyoxigraph (always), and a real Jena in the ``-m jena`` lane, which also runs each raw query and
update itself first, to show that the text still does what the case says.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

ox = pytest.importorskip("pyoxigraph")

from fastapi.testclient import TestClient  # noqa: E402

from holonbridge.acl import check_replace, check_write  # noqa: E402
from holonbridge.config import Settings  # noqa: E402
from holonbridge.server import create_app  # noqa: E402
from holonbridge.trigger_authz import PROBE_FOCUS, TriggerDenied, authorize_reads  # noqa: E402

from . import jena_support as js  # noqa: E402
from ._oxfuseki import OxFuseki  # noqa: E402
from .test_jena_acl_lane import jena_server  # noqa: E402, F401
from .test_working_store import ADMIN, IDENTITIES, TOKEN_OF, TOKENS  # noqa: E402

DS = "acl"
HOLONS = f"urn:{DS}:holons"
BOB = f"urn:{DS}:persona:p:user:bob:notes"
OWN = f"urn:{DS}:persona:p:user:jane:notes"
OPEN = f"urn:{DS}:scene"
NOTE = '<urn:r:{who}> <urn:says> "{what}" .'
HB = "https://w3id.org/holonbridge/"
SH = "http://www.w3.org/ns/shacl#"
TRIPLE_TERM = "<<( <urn:a> <urn:b> <urn:c> )>>"


class World:
    def __init__(self, client: TestClient, add, get, server: str = "") -> None:
        self.client, self.add, self.get, self.server = client, add, get, server

    def post(self, path: str, who: str = "jane", **body):
        headers = {"Authorization": f"Bearer {TOKEN_OF[who]}"}
        return self.client.post(path, json=body, headers=headers)

    def read(self, path: str, **params):
        headers = {"Authorization": f"Bearer {TOKEN_OF['jane']}"}
        return self.client.get(path, params=params, headers=headers)

    def grant(self, graph: str, kind: str = "grantsWrite") -> None:
        self.add(HOLONS, f"<{graph}> <https://w3id.org/holon/{kind}> <urn:{DS}:person:jane> .")

    def nothing_leaked(self, response) -> None:
        assert "SECRET" not in response.text
        assert "SECRET" in self.get(BOB), "Bob's graph was changed"
        assert "SECRET" not in self.get(OWN) + self.get(OPEN)


def _fill(add) -> None:
    for who in ("jane", "bob", "alice"):
        add(HOLONS, IDENTITIES.format(ds=DS, who=who))
    add(HOLONS, ADMIN.format(ds=DS, who="alice"))
    add(BOB, NOTE.format(who="bob", what="SECRET"))
    add(OWN, NOTE.format(who="jane", what="mine"))
    add(OPEN, NOTE.format(who="all", what="public"))


@pytest.fixture(params=["pyoxigraph", pytest.param("jena", marks=pytest.mark.jena)])
def world(request, monkeypatch, tmp_path):
    monkeypatch.setenv("HOLONBRIDGE_PERSONA_STATE_FILE", str(tmp_path / "persona.json"))
    monkeypatch.setenv("HOLONBRIDGE_FOCUS_STATE_FILE", str(tmp_path / "focus.json"))
    settings = {"fuseki_dataset": DS, "identity_tokens": TOKENS, "bearer_token": None,
                "config_path": tmp_path / "none.json"}
    if request.param == "jena":
        if js.DATASET != DS:
            pytest.skip(f"needs a dataset named {DS}")
        server = request.getfixturevalue("jena_server")
        server.reset()
        data, turtle = f"{server.url}/{DS}/data", {"Content-Type": "text/turtle"}

        def add(graph, text):
            httpx.post(data, params={"graph": graph}, content=text, headers=turtle).raise_for_status()

        def get(graph):
            return httpx.get(data, params={"graph": graph}, headers={"Accept": "text/turtle"}).text

        _fill(add)
        with TestClient(create_app(Settings(fuseki_url=server.url, **settings))) as client:
            yield World(client, add, get, f"{server.url}/{DS}")
        return
    store = OxFuseki()
    monkeypatch.setattr("holonbridge.server.make_client", lambda *a, **k: store)
    _fill(lambda graph, text: store.add(DS, graph, text))
    with TestClient(create_app(Settings(**settings))) as client:
        yield World(client, lambda g, t: store.add(DS, g, t), lambda g: "\n".join(store.lines(DS, g)))


# --- queries ---------------------------------------------------------------------------------

READS = {
    "named outright": f"SELECT * {{ GRAPH <{BOB}> {{ ?s ?p ?o }} }}",
    "after a carriage return": f"SELECT * {{ # x\r GRAPH <{BOB}> {{ ?s ?p ?o }}\n }}",
    "glued to a keyword": f"SELECT * {{ ?z <urn:x>* trueGRAPH <{BOB}> {{ ?s ?p ?o }} }}",
    "in RDF 1.2 text": f"SELECT * {{ OPTIONAL {{ ?x ?y {TRIPLE_TERM} }} GRAPH <{BOB}> {{ ?s ?p ?o }} }}",
    "through BASE": f"BASE <{BOB}> SELECT * {{ GRAPH <> {{ ?s ?p ?o }} }}",
    "with an escape": f"SELECT * {{ GRAPH <{BOB.replace('bob', chr(92) + 'u0062ob')}> {{ ?s ?p ?o }} }}",
    "as FROM": f"SELECT * FROM <{BOB}> {{ ?s ?p ?o }}",
}


@pytest.mark.parametrize("query", READS.values(), ids=READS.keys())
def test_a_query_cannot_read_another_persons_graph(world, query):
    if world.server:
        raw = httpx.get(f"{world.server}/query", params={"query": query})
        assert "SECRET" in raw.text, "this text no longer proves anything"
    r = world.post("/sparql/select", query=query)
    assert r.status_code == 403, r.text
    world.nothing_leaked(r)


def test_describe_cannot_draw_on_every_graph(world):
    for query in ("DESCRIBE <urn:r:bob>", "DESCRIBE ?x { VALUES ?x { <urn:r:bob> } }"):
        if world.server:
            assert "SECRET" in httpx.get(f"{world.server}/query", params={"query": query}).text
        r = world.post("/sparql/construct", query=query)
        assert r.status_code == 403 and "FROM" in r.json()["detail"]


def test_describe_works_on_the_graphs_it_names(world):
    r = world.post("/sparql/construct", query=f"DESCRIBE <urn:r:all> FROM <{OPEN}>")
    assert r.status_code == 200 and "public" in r.text
    r = world.post("/sparql/construct", query=f"DESCRIBE <urn:r:bob> FROM <{OPEN}>")
    assert r.status_code == 200
    world.nothing_leaked(r)
    assert world.post("/sparql/construct", query=f"DESCRIBE <urn:r:bob> FROM <{BOB}>").status_code == 403


def test_service_cannot_ask_the_store_itself(world):
    server = world.server or "http://127.0.0.1:9/acl"
    query = f"SELECT * {{ SERVICE <{server}/query?default-graph-uri={BOB}> {{ ?s ?p ?o }} }}"
    r = world.post("/sparql/select", query=query)
    assert r.status_code == 403 and "admin-only" in r.json()["detail"]
    world.nothing_leaked(r)


@pytest.mark.parametrize("path", ["/sparql/select", "/sparql/construct"])
def test_the_graph_field_is_checked_like_a_graph_in_the_query(world, path):
    query = "SELECT * { ?s ?p ?o }" if path.endswith("select") else "CONSTRUCT WHERE { ?s ?p ?o }"
    r = world.post(path, query=query, graph=BOB)
    assert r.status_code == 403
    world.nothing_leaked(r)
    for odd in ("urn:x-arq:UnionGraph", "notes", "http://h.example/x/../y"):
        assert world.post(path, query=query, graph=odd).status_code == 403
    assert world.post(path, query=query, graph=OPEN).status_code == 200
    assert world.post(path, "alice", query=query, graph=BOB).status_code == 200


def test_an_admin_keeps_describe_and_service(world):
    assert world.post("/sparql/construct", "alice", query="DESCRIBE <urn:r:bob>").status_code == 200
    r = world.post("/sparql/select", "alice", query="SELECT * { SERVICE SILENT <http://127.0.0.1:9/x> { } }")
    assert r.status_code != 403


# --- updates ---------------------------------------------------------------------------------

NEW = f"INSERT DATA {{ GRAPH <{OWN}> {{ <urn:a> <urn:b> {TRIPLE_TERM} }} }}"
UPDATES = {
    "drop": f"DROP GRAPH <{BOB}>",
    "drop after a carriage return": f"INSERT DATA {{ GRAPH <{OWN}> {{ <urn:a> <urn:b> 1 }} }} # x\r; DROP GRAPH <{BOB}>",
    "copy after a carriage return": f"INSERT {{ GRAPH <{OWN}> {{ ?s ?p ?o }} }} WHERE {{ # x\r GRAPH <{BOB}> {{ ?s ?p ?o }}\n }}",
    "RDF 1.2 text, then DROP ALL": f"{NEW} ; DROP ALL",
    "RDF 1.2 text, then CLEAR NAMED": f"{NEW} ; CLEAR NAMED",
    "RDF 1.2 text, then MOVE": f"{NEW} ; MOVE <{BOB}> TO <{OWN}>",
    "RDF 1.2 text, then COPY": f"{NEW} ; COPY <{BOB}> TO <{OWN}>",
    "RDF 1.2 text, then the default graph": f"{NEW} ; INSERT DATA {{ <urn:a> <urn:b> 1 }}",
    "keywords with no space": f"INSERT DATA {{ GRAPH <{OWN}> {{ <urn:a> <urn:b> 1 }} }};DROPSILENTGRAPH<{BOB}>",
}


@pytest.mark.parametrize("update", UPDATES.values(), ids=UPDATES.keys())
def test_a_write_grant_on_one_graph_reaches_no_other(world, update):
    world.grant(OWN)
    r = world.post("/sparql/update", update=update)
    assert r.status_code == 403, r.text
    world.nothing_leaked(r)
    if world.server:
        headers = {"Content-Type": "application/sparql-update"}
        assert httpx.post(f"{world.server}/update", content=update.encode(), headers=headers).is_success


def test_a_granted_update_still_runs(world):
    world.grant(OWN)
    r = world.post("/sparql/update", update=NEW)
    assert r.status_code == 200, r.text
    assert "urn:c" in world.get(OWN)


# --- other requests that name a graph --------------------------------------------------------

BREAKOUT = f"urn:x> TO <urn:y> ; DROP GRAPH <{BOB}> ; COPY SILENT GRAPH <urn:z"


@pytest.mark.parametrize("mode", ["full", "delta"])
def test_validate_neither_runs_nor_reads_what_its_graph_field_says(world, mode):
    shape = f"<urn:sh> a <{SH}NodeShape> ; <{SH}targetSubjectsOf> <urn:says> ; <{SH}property> [ <{SH}path> <urn:says> ; <{SH}maxLength> 1 ] ."
    world.add(OPEN, shape)
    body = {"turtle": "<urn:a> <urn:b> 1 .", "shapes_graph": OPEN, "mode": mode}
    for graph, status in ((BREAKOUT, 400), (BOB, 403)):
        r = world.post("/validate", target_graph=graph, **body)
        assert r.status_code == status, r.text
        world.nothing_leaked(r)
    r = world.post("/validate", **{**body, "shapes_graph": BREAKOUT, "target_graph": OPEN})
    assert r.status_code == 400
    world.nothing_leaked(r)
    assert world.post("/validate", target_graph=OPEN, **body).status_code == 200
    world.grant(OWN)  # a writer sees the same report when they write
    assert world.post("/validate", target_graph=OWN, **body).status_code == 200


def test_a_shape_cannot_make_the_store_call_an_address(world):
    server = world.server or "http://127.0.0.1:9/acl"
    calls = f"SELECT $this ?value {{ SERVICE <{server}/query?default-%67raph-uri={BOB}> {{ ?s ?p ?value }} }}"
    harmless = "SELECT $this { $this <urn:is> <urn:OutOfService> . FILTER (1 = 2) } # no service"
    for text, status in ((calls, 400), (harmless, 200)):
        shapes = f"urn:{DS}:shapes:{status}"
        world.add(shapes, f"<urn:sh> a <{SH}NodeShape> ; <{SH}targetNode> <urn:a> ; "
                          f"<{SH}sparql> [ a <{SH}SPARQLConstraint> ; <{SH}select> \"\"\"{text}\"\"\" ] .")
        r = world.post("/validate", turtle="<urn:a> <urn:b> 1 .", shapes_graph=shapes, mode="full")
        assert r.status_code == status, r.text
        world.nothing_leaked(r)


def test_a_prefix_declaration_cannot_carry_a_query(world):
    declared = f'<urn:o> <{SH}declare> [ <{SH}prefix> "e" ; <{SH}namespace> "urn:e> SELECT * {{}}" ] .'
    world.add(OPEN, declared + f' <urn:sh> a <{SH}NodeShape> ; <{SH}targetNode> <urn:a> .')
    r = world.post("/validate", turtle="<urn:a> <urn:b> 1 .", shapes_graph=OPEN, mode="full")
    assert r.status_code == 400


@pytest.mark.parametrize("operation", ["copy", "add"])
def test_a_graph_operation_reads_only_what_its_caller_may(world, operation):
    for kind in ("grantsWrite", "grantsReplace"):
        world.grant(OWN, kind)
    for source, status in ((f"urn:x> TO <{OWN}> ; DROP GRAPH <{BOB}> ; ADD SILENT <urn:z", 400), (BOB, 403)):
        r = world.post("/graph-op", operation=operation, target=OWN, source=source)
        assert r.status_code == status, r.text
        world.nothing_leaked(r)
    assert world.post("/graph-op", operation=operation, target=OWN, source=OPEN).status_code == 200
    assert "public" in world.get(OWN)


def test_ingest_copies_only_a_graph_its_caller_may_read(world):
    world.grant(OWN)
    r = world.post("/ingest", source_graph=BOB, graph_iri=OWN)
    assert r.status_code == 403
    world.nothing_leaked(r)


@pytest.fixture
def stored_query(world):
    world.add(f"urn:{DS}:named-queries", f'<urn:q:all> a <{HB}NamedQuery> ; <{HB}id> "all" ; <{HB}sparql> "SELECT * {{ ?s ?p ?o }}" .')
    world.add(f"urn:{DS}:named-projections", f'<urn:pj> a <{HB}NamedProjection> ; <{HB}id> "all" ; <{HB}namedQuery> <urn:q:all> ; <{HB}promptText> "x {{{{result}}}}" .')


@pytest.mark.parametrize("kind", ["query", "projection"])
def test_the_caller_of_a_stored_query_cannot_point_it_at_any_graph(world, stored_query, kind):
    r = world.post(f"/named-{kind}/all/run", graph=BOB)
    assert r.status_code == 403, r.text
    world.nothing_leaked(r)
    r = world.post(f"/named-{kind}/all/run", graph=OPEN)
    assert r.status_code == 200 and "public" in r.text


def test_a_parameter_cannot_hide_an_update_from_registration(world):
    world.grant(f"urn:{DS}:named-queries")
    params = [{"name": "p", "datatype": "xsd:anyURI"}]
    r = world.post("/named-query", id="z", sparql=f"PREFIX a: {{{{p}}}} DROP GRAPH <{BOB}>", params=params)
    assert r.status_code == 403, r.text
    assert world.post("/named-query/z/run", params={"p": "urn:x:"}).status_code == 404
    world.nothing_leaked(r)


BREAKS = 'urn:x> ?p ?o . } } # "'


def test_an_id_in_a_request_cannot_change_the_query_built_from_it(world):
    sequence = f"urn:{DS}:sequences"
    for field in ("name", "prefix", "authorised_by"):
        r = world.post("/sequence/mint", **{"name": "n", "purpose": "test", field: BREAKS})
        assert r.status_code == 400, (field, r.text)
        assert "MintedIdentifier" not in world.get(sequence)
    assert world.post("/sequence/mint", name="n", purpose="test").status_code == 200
    assert world.read("/sequence/" + BREAKS.replace("#", "%23")).status_code in (400, 404)
    assert world.read("/holon", iri=BREAKS).status_code == 400
    world.grant(f"urn:{DS}:named-queries")
    r = world.post("/named-query", id="t", sparql="SELECT * { ?s ?p ?o }", target_graph=BREAKS)
    assert r.status_code == 400


# --- the checks themselves -------------------------------------------------------------------


@pytest.mark.parametrize("check", [check_write, check_replace])
@pytest.mark.parametrize("target", [
    f"{OWN}> <https://w3id.org/holon/grantsWrite> <urn:acl:person:jane> . <{BOB}",
    "http://h.example/a/../audit", "notes", "",
])
def test_a_target_that_is_not_one_plain_graph_is_refused_before_any_query(check, target):
    def never(_query):
        raise AssertionError("the grant query must not run")

    decision = asyncio.run(check(never, HOLONS, person="urn:acl:person:jane", target=target))
    assert not decision.allowed and "absolute IRI" in decision.reason


def test_a_stored_text_whose_focus_names_the_graph_is_refused():
    class Conn:
        holons_graph = HOLONS

        @staticmethod
        def persona_for_graph(_graph):
            return None

    async def nobody(_query):
        return {"boolean": False, "results": {"bindings": []}}

    def reads(sparql):
        return asyncio.run(authorize_reads(nobody, Conn, "urn:acl:person:jane", label="rule", ident="r", sparql=sparql))

    with pytest.raises(TriggerDenied) as refused:
        reads(f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH <{PROBE_FOCUS}> {{ ?s ?p ?o }} }}")
    assert refused.value.status == 403
    reads(f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH <{OPEN}> {{ <{PROBE_FOCUS}> ?p ?o . ?s ?p ?o }} }}")
