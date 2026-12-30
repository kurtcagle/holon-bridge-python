"""``/databook`` routes: conversion both ways, and reading a stored DataBook back.

The real router runs with the three request dependencies overridden, against an
in-memory store that honours ``default_graph`` the way Fuseki's
``default-graph-uri`` does, so a document stored in one graph is not visible
from another.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import RDF, URIRef

from holonbridge import databook_rdf as dr
from holonbridge.acl import Animus
from holonbridge.config import Settings
from holonbridge.conn import Conn
from holonbridge.deps import get_client, require_animus, require_conn
from holonbridge.routes import databook_docs

from ._identity import PERSON_IRI
from ._rdfstore import RdfStore

DOC = "https://example.org/databooks/routes-v1"
GRAPH = "urn:rt:databooks"

BOOK = """\
---
id: https://example.org/databooks/routes-v1
title: Routes
---

# Intro

Before the data.

<!-- databook:id: data -->
<!-- mode=printed -->
```turtle
<urn:ex:a> <urn:ex:b> "c" .
```

Between.

<!-- databook:id: q -->
```sparql
SELECT * WHERE { ?s ?p ?o }
```

```python
print("after")
```
"""


class GraphAwareStore(RdfStore):
    """RdfStore, but a query given ``default_graph`` sees only that graph."""

    async def select(self, conn, query, *, default_graph=None):
        infra = self.infra_select(query)
        if infra is not None or not default_graph:
            return await super().select(conn, query)
        result = self.ds.graph(URIRef(default_graph)).query(query)
        return json.loads(result.serialize(format="json"))

    async def construct(self, conn, query, *, default_graph=None, timeout=None, accept="text/turtle"):
        source = self.ds.graph(URIRef(default_graph)) if default_graph else self.ds
        return source.query(query).graph.serialize(format="turtle")


@pytest.fixture
def store() -> GraphAwareStore:
    s = GraphAwareStore()
    s.admin = True
    return s


@pytest.fixture
def client(store):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(databook_docs.router)
    conn = Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON_IRI, real_person=PERSON_IRI)

    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    return TestClient(app)


def stored(store, text: str = BOOK, graph: str = GRAPH, **kw) -> str:
    rdf = dr.to_rdf(text, **kw)
    store.add_turtle(graph, rdf.graph.serialize(format="turtle"))
    return rdf.doc_iri


# --- conversion ------------------------------------------------------------------


def test_to_rdf_describes_the_document(client):
    r = client.post("/databook/to-rdf", json={"databook": BOOK})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["doc_iri"] == DOC and body["format"] == "turtle"
    assert body["segments"] == 5 and body["prose"] == 2
    assert [(b["id"], b["lang"]) for b in body["blocks"]] == [
        ("data", "turtle"),
        ("q", "sparql"),
        (None, "python"),
    ]
    assert body["blocks"][0]["directives"] == {"mode": "printed"}
    assert "dbk:sequence" in body["rdf"]


def test_to_rdf_then_from_rdf_is_the_canonical_document(client):
    rdf = client.post("/databook/to-rdf", json={"databook": BOOK}).json()["rdf"]
    back = client.post("/databook/from-rdf", json={"rdf": rdf})
    assert back.status_code == 200, back.text
    assert back.json()["databook"] == BOOK


def test_payload_graphs_come_back_as_trig_and_still_round_trip(client):
    book = BOOK.replace("mode=printed", "mode=merged")  # a printed block is not data
    body = client.post(
        "/databook/to-rdf", json={"databook": book, "parse_payloads": True}
    ).json()
    assert body["format"] == "trig"
    assert body["payload_graphs"] == [f"{DOC}#data/graph"]
    back = client.post("/databook/from-rdf", json={"rdf": body["rdf"], "format": "trig"})
    assert back.json()["databook"] == book


def test_to_rdf_refuses_an_unterminated_fence(client):
    r = client.post("/databook/to-rdf", json={"databook": "```turtle\n<urn:a> <urn:b> <urn:c> ."})
    assert r.status_code == 400 and "unterminated" in r.json()["detail"]


def test_to_rdf_refuses_an_unsafe_doc_iri(client):
    r = client.post("/databook/to-rdf", json={"databook": "x\n", "doc_iri": "urn:a> <b"})
    assert r.status_code == 400


def test_from_rdf_refuses_rdf_that_is_not_a_databook(client):
    r = client.post("/databook/from-rdf", json={"rdf": "<urn:a> <urn:b> <urn:c> ."})
    assert r.status_code == 400 and "exactly one" in r.json()["detail"]


def test_from_rdf_refuses_unparseable_rdf(client):
    r = client.post("/databook/from-rdf", json={"rdf": "this is not turtle"})
    assert r.status_code == 400 and "could not parse" in r.json()["detail"]


# --- reading back from the store -------------------------------------------------


def test_render_returns_the_stored_document(client, store):
    stored(store)
    r = client.get("/databook/render", params={"graph": GRAPH})
    assert r.status_code == 200, r.text
    assert r.json()["databook"] == BOOK
    assert r.json()["doc_iri"] == DOC


def test_render_does_not_see_other_graphs(client, store):
    stored(store, graph="urn:rt:elsewhere")
    r = client.get("/databook/render", params={"graph": GRAPH})
    assert r.status_code == 404 and r.json()["detail"]["error"] == "no_databook"


def test_render_with_two_documents_asks_which(client, store):
    stored(store)
    stored(store, "Other.\n", doc_iri="urn:rt:other")
    r = client.get("/databook/render", params={"graph": GRAPH})
    assert r.status_code == 409
    assert sorted(r.json()["detail"]["documents"]) == [DOC, "urn:rt:other"]
    pick = client.get("/databook/render", params={"graph": GRAPH, "doc": "urn:rt:other"})
    assert pick.status_code == 200 and pick.json()["databook"] == "Other.\n"


def test_render_refuses_a_document_with_two_sequences(client, store):
    stored(store)
    store.graph(GRAPH).add((URIRef(DOC), dr.DBK.sequence, RDF.nil))
    r = client.get("/databook/render", params={"graph": GRAPH})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "malformed_databook"


def test_merging_the_same_document_twice_is_caught_not_papered_over(client, store):
    stored(store)
    stored(store)  # fresh blank-node list cells: a second sequence
    r = client.get("/databook/render", params={"graph": GRAPH})
    assert r.status_code == 422


def test_sequence_lists_segments_in_order_with_derived_index(client, store):
    stored(store)
    r = client.get("/databook/sequence", params={"graph": GRAPH})
    assert r.status_code == 200, r.text
    segments = r.json()["segments"]
    assert [s["index"] for s in segments] == list(range(5))
    assert [s["type"] for s in segments] == ["Prose", "Block", "Prose", "Block", "Block"]
    assert segments[1]["segment"] == f"{DOC}#data"


def test_reads_go_through_the_read_acl_and_name_the_graph(client, store, monkeypatch):
    stored(store)
    probes: list[str] = []

    async def deny(query_fn, holons, *, person, sparql_text, persona_of_graph):
        probes.append(sparql_text)
        return SimpleNamespace(allowed=False, reason="no read grant")

    monkeypatch.setattr(databook_docs, "authorize_query", deny)
    for path in ("/databook/render", "/databook/sequence"):
        r = client.get(path, params={"graph": GRAPH})
        assert r.status_code == 403 and "no read grant" in r.text
    assert probes and all(f"<{GRAPH}>" in p for p in probes)


def test_unsafe_graph_iri_is_refused(client):
    r = client.get("/databook/render", params={"graph": "urn:a> } . DROP ALL #"})
    assert r.status_code == 400


# --- storing ---------------------------------------------------------------------

EDITED = BOOK.replace("Before the data.", "Before the data, now with an extra clause.")


def put(client, text: str = BOOK, graph: str = GRAPH, **kw):
    return client.post("/databook/store", json={"databook": text, "graph_iri": graph, **kw})


def test_store_writes_the_document_and_it_reads_back(client, store):
    r = put(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["doc_iri"] == DOC and body["replaced"] is False and body["segments"] == 5
    assert client.get("/databook/render", params={"graph": GRAPH}).json()["databook"] == BOOK
    seq = client.get("/databook/sequence", params={"graph": GRAPH}).json()["segments"]
    assert [s["index"] for s in seq] == [0, 1, 2, 3, 4]


def test_storing_an_edited_version_replaces_it_in_place(client, store):
    put(client)
    r = put(client, EDITED)
    assert r.status_code == 200 and r.json()["replaced"] is True
    stored_doc = client.get("/databook/render", params={"graph": GRAPH})
    assert stored_doc.status_code == 200 and stored_doc.json()["databook"] == EDITED
    assert len(list(store.graph(GRAPH).objects(URIRef(DOC), dr.DBK.sequence))) == 1


def test_storing_the_same_document_twice_leaves_one_sequence(client, store):
    put(client)
    assert put(client).status_code == 200
    assert len(list(store.graph(GRAPH).objects(URIRef(DOC), dr.DBK.sequence))) == 1
    assert client.get("/databook/render", params={"graph": GRAPH}).status_code == 200


def test_store_refuses_a_graph_holding_other_content_and_writes_nothing(client, store):
    store.add_turtle(GRAPH, "<urn:ex:thing> <urn:ex:name> \"mine\" .")
    r = put(client)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "graph_not_dedicated" and detail["foreign_subjects"] == ["urn:ex:thing"]
    assert len(store.graph(GRAPH)) == 1


def test_store_refuses_a_graph_holding_a_different_document(client, store):
    stored(store, "Other.\n", doc_iri="urn:rt:other")
    before = len(store.graph(GRAPH))
    r = put(client)
    assert r.status_code == 409
    assert "urn:rt:other" in r.json()["detail"]["foreign_subjects"]
    assert len(store.graph(GRAPH)) == before


def test_store_needs_the_replace_grant(client, store):
    store.admin = False
    store.replace_grant = False
    r = put(client)
    assert r.status_code == 403
    assert len(store.graph(GRAPH)) == 0


def test_store_needs_read_access_to_look_first(client, store, monkeypatch):
    async def deny(query_fn, holons, *, person, sparql_text, persona_of_graph):
        return SimpleNamespace(allowed=False, reason="no read grant")

    monkeypatch.setattr(databook_docs, "authorize_query", deny)
    assert put(client).status_code == 403
    assert len(store.graph(GRAPH)) == 0


def test_store_treats_a_missing_graph_as_empty(client, store, monkeypatch):
    from holonbridge.fuseki import FusekiError

    async def missing(conn, graph_iri, **kw):
        raise FusekiError(404, "no such graph")

    monkeypatch.setattr(store, "get_graph", missing)
    assert put(client).status_code == 200


def test_store_refuses_an_unparseable_databook_and_an_unsafe_graph(client, store):
    assert put(client, "```turtle\n<urn:a> <urn:b> <urn:c> .").status_code == 400
    assert put(client, graph="urn:a> } . DROP ALL #").status_code == 400
    assert len(store.graph(GRAPH)) == 0
