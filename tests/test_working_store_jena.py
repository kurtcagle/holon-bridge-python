"""Working stores against a real Jena Fuseki (``pytest -m jena``).

Skipped unless a Jena is configured -- see ``tests/jena_support.py``. What only a real one can
show: that its N-Triples can be read back, that its blank-node labels hold still between two
reads, that ``DELETE DATA`` finds a triple by the lexical form it was written in, and that RDF
1.2 reifiers survive the trip. If the server also hosts a second dataset, set
``HOLONBRIDGE_TEST_JENA_SECOND`` to its name to run the cross-dataset test, and use one with
a ``/shacl`` endpoint to run the SHACL test (``HOLONBRIDGE_TEST_JENA_SHACL=1``).
"""

from __future__ import annotations

import os

import httpx
import pytest

pytest.importorskip("pyoxigraph")

from fastapi.testclient import TestClient  # noqa: E402

from holonbridge.config import Settings  # noqa: E402
from holonbridge.server import create_app  # noqa: E402

from . import jena_support as js  # noqa: E402
from .test_jena_acl_lane import jena_server  # noqa: E402, F401
from .test_working_store import ADMIN, IDENTITIES, SHAPES, TOKENS, XSD, Api  # noqa: E402

pytestmark = pytest.mark.jena

DS = js.DATASET
SECOND = os.environ.get("HOLONBRIDGE_TEST_JENA_SECOND", "").strip()
G = f"urn:{DS}:trains"
EX = "urn:example:"


class Server:
    def __init__(self, url):
        self.url = url

    def update(self, text, ds=DS):
        r = httpx.post(f"{self.url}/{ds}/update", content=text.encode(),
                       headers={"Content-Type": "application/sparql-update"})
        assert r.status_code < 300, r.text

    def load(self, graph, turtle, ds=DS):
        r = httpx.post(f"{self.url}/{ds}/data", params={"graph": graph}, content=turtle.encode(),
                       headers={"Content-Type": "text/turtle"})
        assert r.status_code < 300, r.text

    def lines(self, graph=G, ds=DS):
        r = httpx.get(f"{self.url}/{ds}/data", params={"graph": graph},
                      headers={"Accept": "application/n-triples"})
        return set() if r.status_code == 404 else set(r.text.strip().splitlines())


@pytest.fixture
def server(jena_server):  # noqa: F811
    s = Server(jena_server.url)
    for ds in filter(None, (DS, SECOND)):
        s.update("DROP ALL", ds)
        s.load(f"urn:{ds}:holons", IDENTITIES.format(ds=ds, who="alice"), ds)
        s.load(f"urn:{ds}:holons", ADMIN.format(ds=ds, who="alice"), ds)
    s.load(G, f"""
        PREFIX ex: <{EX}> PREFIX xsd: <{XSD}>
        ex:t1 a ex:Train ; ex:name "Elizabeth"@en-GB ; ex:cars "09"^^xsd:integer ;
              ex:fare "1.50"^^xsd:decimal ; ex:at "2026-01-01T00:00:00.000Z"^^xsd:dateTime ;
              ex:load "1.0E0"^^xsd:double ; ex:stop [ ex:n 1 ] .
        ex:t1 ex:serves ex:whitechapel {{| ex:source ex:tfl |}} .
        ex:t2 a ex:Train ; ex:name "Mildmay\\n\\"\u00e9\U0001f686" .
    """)
    return s


@pytest.fixture
def alice(server, tmp_path, monkeypatch):
    monkeypatch.setenv("HOLONBRIDGE_PERSONA_STATE_FILE", str(tmp_path / "persona.json"))
    monkeypatch.setenv("HOLONBRIDGE_FOCUS_STATE_FILE", str(tmp_path / "focus.json"))
    settings = Settings(
        fuseki_url=server.url, fuseki_dataset=DS, identity_tokens=TOKENS, bearer_token=None,
        config_path=tmp_path / "none.json", working_store_dir=tmp_path / "working",
    )
    with TestClient(create_app(settings)) as client:
        yield Api(client)


def test_a_copy_of_a_real_graph_has_no_changes(alice, server):
    assert alice.out(G)["triples"] == len(server.lines())
    assert not alice.changes(G)["changed"]


def test_untouched_triples_stay_exactly_as_they_were(alice, server):
    before = server.lines()
    alice.out(G)
    alice.update(f"INSERT DATA {{ GRAPH <{G}> {{ <{EX}t3> a <{EX}Train> }} }}")
    assert alice.push(G)["pushed"]
    after = server.lines()
    assert before < after and len(after - before) == 1
    assert not alice.changes(G)["changed"]


@pytest.mark.parametrize("prop", ["cars", "fare", "at", "load", "name"])
def test_a_removal_finds_the_literal_as_fuseki_holds_it(alice, server, prop):
    alice.out(G)
    alice.update(f"DELETE WHERE {{ GRAPH <{G}> {{ <{EX}t1> <{EX}{prop}> ?o }} }}")
    assert alice.push(G)["pushed"]
    assert not [x for x in server.lines() if x.startswith(f"<{EX}t1> <{EX}{prop}>")]
    assert not alice.changes(G)["changed"]


def test_escapes_and_wide_characters_survive(alice, server):
    alice.out(G)
    alice.update(
        f"DELETE {{ GRAPH <{G}> {{ <{EX}t2> <{EX}name> ?n }} }} "
        f"INSERT {{ GRAPH <{G}> {{ <{EX}t2> <{EX}alias> ?n }} }} "
        f"WHERE {{ GRAPH <{G}> {{ <{EX}t2> <{EX}name> ?n }} }}"
    )
    alice.push(G)
    got = alice.rows(f"SELECT ?n {{ <{EX}t2> <{EX}alias> ?n }}")
    assert got == [{"n": 'Mildmay\n"\u00e9\U0001f686'}]


def test_a_new_annotation_arrives_as_a_reifier(alice, server):
    alice.out(G)
    alice.update(f"INSERT DATA {{ GRAPH <{G}> {{ <{EX}a> <{EX}b> <{EX}c> {{| <{EX}by> <{EX}k> |}} }} }}")
    alice.push(G)
    q = f"SELECT ?k WHERE {{ GRAPH <{G}> {{ ?r <http://www.w3.org/1999/02/22-rdf-syntax-ns#reifies> <<( <{EX}a> <{EX}b> <{EX}c> )>> ; <{EX}by> ?k }} }}"
    r = httpx.post(f"{server.url}/{DS}/query", data={"query": q},
                   headers={"Accept": "application/sparql-results+json"})
    assert [b["k"]["value"] for b in r.json()["results"]["bindings"]] == [f"{EX}k"]


def test_a_ground_triple_term_can_be_removed_when_its_reifier_has_an_iri(alice, server):
    server.load(G, f"<{EX}x> <{EX}y> <{EX}z> ~ <{EX}r1> {{| <{EX}by> <{EX}k> |}} .")
    alice.out(G)
    alice.update(f"DELETE WHERE {{ GRAPH <{G}> {{ <{EX}r1> ?p ?o }} }}")
    assert alice.push(G)["removed"] == 2
    assert not [x for x in server.lines() if f"<{EX}r1>" in x]


def test_changing_a_blank_node_is_refused_and_writes_nothing(alice, server):
    alice.out(G)
    alice.update(f"DELETE WHERE {{ GRAPH <{G}> {{ ?b <{EX}n> 1 }} }}")
    before = server.lines()
    assert alice.push(G, 409)["error"] == "blank_nodes"
    assert server.lines() == before


def test_a_move_upstream_stops_the_push(alice, server):
    alice.out(G)
    alice.update(f"INSERT DATA {{ GRAPH <{G}> {{ <{EX}t3> a <{EX}Train> }} }}")
    server.update(f"INSERT DATA {{ GRAPH <{G}> {{ <{EX}t9> a <{EX}Train> }} }}")
    before = server.lines()
    assert alice.push(G, 409)["error"] == "original_moved"
    assert server.lines() == before


@pytest.mark.skipif(not SECOND, reason="set HOLONBRIDGE_TEST_JENA_SECOND")
def test_two_datasets(alice, server):
    other = Api(alice.client, dataset=SECOND)
    graph = f"urn:{SECOND}:list"
    server.load(graph, f"<{EX}b1> <{EX}about> <{EX}t1> .", SECOND)
    alice.out(G)
    other.out(graph)
    assert alice.rows(f"SELECT ?b {{ ?b <{EX}about> ?t . ?t <{EX}serves> ?s }}")
    alice.update(f"INSERT DATA {{ GRAPH <{graph}> {{ <{EX}b2> <{EX}about> <{EX}t2> }} }}")
    assert alice.push(graph)["dataset"] == SECOND
    assert len(server.lines(graph, SECOND)) == 2


@pytest.mark.skipif(not os.environ.get("HOLONBRIDGE_TEST_JENA_SHACL"), reason="needs /shacl")
def test_shacl_runs_in_jena_on_the_result(alice, server):
    server.update(f"DELETE WHERE {{ GRAPH <{G}> {{ ?s <{EX}name> ?o }} }}")
    server.load(G, f'<{EX}t1> <{EX}name> "Elizabeth" .')
    server.load(f"urn:{DS}:shacl", SHAPES)
    alice.out(G)
    alice.update(f"DELETE WHERE {{ GRAPH <{G}> {{ <{EX}t1> <{EX}name> ?o }} }}")
    before = server.lines()
    assert alice.push(G, 422)["error"] == "shacl_violation"
    assert server.lines() == before
    alice.update(f'INSERT DATA {{ GRAPH <{G}> {{ <{EX}t1> <{EX}name> "Lizzie" }} }}')
    assert alice.push(G)["validated"]
