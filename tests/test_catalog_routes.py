"""Route tests for /catalog and for ``POST /holon`` writing into a catalogued holon.

The app is built around just the catalog and holon routers, with the three
request dependencies overridden. The store is ``RdfStore``, which runs the
SPARQL the routes generate against a real in-memory dataset, so a holon created
by one request is genuinely there for the next.
"""

from __future__ import annotations

import pytest
from rdflib import Literal, URIRef
from fastapi import FastAPI
from fastapi.testclient import TestClient

from holonbridge import holon_catalog as hc
from holonbridge.acl import Animus
from holonbridge.config import Settings
from holonbridge.conn import Conn
from holonbridge.deps import get_client, require_animus, require_conn
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import holon_routes

from ._rdfstore import RdfStore
from ._identity import PERSON_IRI

DATABOOK = """---
title: A holon payload
---

```turtle
<urn:ex:thing> a <urn:ex:Thing> ; <urn:ex:name> "thing" .
```
"""

DATABOOK_WITH_GRAPH = """---
title: A holon payload
graph:
  named_graph: urn:ex:frontmatter-graph
---

```turtle
<urn:ex:thing> a <urn:ex:Thing> .
```
"""


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


@pytest.fixture
def store() -> RdfStore:
    s = RdfStore()
    s.admin = True
    return s


@pytest.fixture
def conn() -> Conn:
    return Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")


@pytest.fixture
def client(store, conn):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(catalog_routes.router)
    app.include_router(holon_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON_IRI, real_person=PERSON_IRI)

    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    return TestClient(app)


def create(client, slug="todo", **extra):
    response = client.post("/catalog/holon", json={"slug": slug, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def graph_of(entry, role, index=0):
    return [g["iri"] for g in entry["graphs"] if g["role"] == role][index]


# --- reads ----------------------------------------------------------------------


def test_an_empty_catalog_lists_nothing_and_shows_the_implicit_root(client, conn):
    out = client.get("/catalog/holons").json()
    assert out["count"] == 0 and out["holons"] == []
    assert out["catalog_graph"] == conn.catalog_graph
    root = out["implicit_root"]
    assert root["implicit"] is True
    graphs = {(g["role"], g["iri"]) for g in root["graphs"]}
    assert ("scene", conn.graph("scene")) in graphs
    assert ("fluent", conn.graph("events")) in graphs and ("event", conn.graph("events")) in graphs


def test_anyone_identified_may_read_the_catalog(client, store):
    create(client)
    store.admin = False
    assert client.get("/catalog/holons").json()["count"] == 1
    assert client.get("/catalog/holon/todo").status_code == 200


def test_an_unknown_holon_is_a_404(client):
    response = client.get("/catalog/holon/ghost")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "not_catalogued"


# --- create ---------------------------------------------------------------------


def test_create_mints_an_identity_and_declares_the_default_graphs(client):
    entry = create(client, label="To-Do")
    assert entry["slug"] == "todo" and entry["label"] == "To-Do" and entry["implicit"] is False
    assert entry["holon"].startswith("urn:holon:todo-")
    assert {g["role"] for g in entry["graphs"]} == {"scene", "fluent", "event", "report"}
    assert graph_of(entry, "scene") == f"{entry['holon']}:g:scene:1"
    assert [s["source"] for s in entry["read_scope"]["scene"]] == ["own"]


def test_a_holon_can_be_read_by_iri_or_by_slug(client):
    entry = create(client)
    by_slug = client.get("/catalog/holon/todo").json()
    by_iri = client.get(f"/catalog/holon/{entry['holon']}").json()
    assert by_slug["holon"] == by_iri["holon"] == entry["holon"]


def test_create_honours_requested_roles(client):
    entry = create(client, roles=["scene", "shape"])
    assert sorted(g["role"] for g in entry["graphs"]) == ["scene", "shape"]


@pytest.mark.parametrize(
    "payload, status, code",
    [
        ({"slug": "Bad Slug"}, 400, "bad_slug"),
        ({"slug": "x", "roles": ["shape"]}, 400, "scene_required"),
        ({"slug": "x", "roles": ["scene", "nope"]}, 400, "bad_role"),
    ],
)
def test_create_refuses_bad_input(client, payload, status, code):
    response = client.post("/catalog/holon", json=payload)
    assert response.status_code == status
    assert response.json()["detail"]["error"] == code


def test_a_duplicate_slug_is_a_409(client):
    create(client)
    response = client.post("/catalog/holon", json={"slug": "todo"})
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "slug_taken"


def test_a_missing_slug_is_a_422(client):
    assert client.post("/catalog/holon", json={}).status_code == 422


# --- who may change the catalog ---------------------------------------------------


@pytest.mark.parametrize(
    "method, path, payload",
    [
        ("post", "/catalog/holon", {"slug": "x"}),
        ("post", "/catalog/holon/x/graph", {"role": "scene"}),
        ("post", "/catalog/graph/retire", {"graph": "urn:g:x"}),
        ("post", "/catalog/holon/x/reference", {"graph": "urn:g:x", "role": "shape"}),
    ],
)
def test_changing_the_catalog_needs_an_administrator(client, store, conn, method, path, payload):
    store.admin = False
    response = getattr(client, method)(path, json=payload)
    assert response.status_code == 403
    assert "catalog" in response.json()["detail"]
    assert store.updates == [], "a refused change must not touch the store"


def test_removing_a_reference_needs_an_administrator(client, store):
    store.admin = False
    response = client.delete("/catalog/holon/x/reference", params={"reference": "urn:r"})
    assert response.status_code == 403
    assert store.updates == []


def test_a_write_grant_does_not_make_someone_a_catalog_writer(client, store):
    store.admin = False
    store.write_grant = True
    store.replace_grant = True
    assert client.post("/catalog/holon", json={"slug": "x"}).status_code == 403


def test_nothing_but_the_catalog_graph_is_written_by_a_catalog_change(client, store, conn):
    entry = create(client)
    populated = {str(g.identifier) for g in store.ds.graphs() if len(g)}
    assert populated == {conn.catalog_graph}
    for graph in entry["graphs"]:
        assert len(store.graph(graph["iri"])) == 0


# --- graphs ---------------------------------------------------------------------


def test_add_graph_and_retire_it(client):
    entry = create(client)
    added = client.post("/catalog/holon/todo/graph", json={"role": "scene"})
    assert added.status_code == 201
    second = added.json()["graph"]
    assert second == f"{entry['holon']}:g:scene:2"

    assert client.post("/catalog/graph/retire", json={"graph": second}).json()["status"] == "retired"
    scope = client.get("/catalog/holon/todo").json()["read_scope"]["scene"]
    assert [s["graph"] for s in scope] == [graph_of(entry, "scene")]


def test_the_last_scene_graph_cannot_be_retired(client):
    entry = create(client)
    response = client.post("/catalog/graph/retire", json={"graph": graph_of(entry, "scene")})
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "scene_required"


def test_graph_changes_on_an_unknown_holon_or_graph_are_404(client):
    assert client.post("/catalog/holon/ghost/graph", json={"role": "scene"}).status_code == 404
    assert client.post("/catalog/graph/retire", json={"graph": "urn:g:ghost"}).status_code == 404


def test_add_graph_refuses_a_dataset_role(client):
    create(client)
    response = client.post("/catalog/holon/todo/graph", json={"role": "ontology"})
    assert response.status_code == 400 and response.json()["detail"]["error"] == "bad_role"


# --- references -----------------------------------------------------------------


def test_add_list_and_remove_a_reference(client, conn):
    create(client, "parent")
    create(client, "child")
    added = client.post(
        "/catalog/holon/child/reference", json={"graph": conn.ontology_graph, "role": "ontology"}
    )
    assert added.status_code == 201, added.text
    ref = added.json()["reference"]

    entry = client.get("/catalog/holon/child").json()
    assert [r["graph"] for r in entry["references"]] == [conn.ontology_graph]
    assert [s["source"] for s in entry["read_scope"]["ontology"]] == ["referenced"]

    removed = client.delete("/catalog/holon/child/reference", params={"reference": ref})
    assert removed.status_code == 200
    assert client.get("/catalog/holon/child").json()["references"] == []


def test_reference_refusals_carry_their_codes(client):
    parent = create(client, "parent")
    child = create(client, "child")
    parent_scene = graph_of(parent, "scene")
    child_scene = graph_of(child, "scene")

    own = client.post("/catalog/holon/parent/reference", json={"graph": parent_scene, "role": "scene"})
    assert (own.status_code, own.json()["detail"]["error"]) == (400, "own_graph")

    assert client.post(
        "/catalog/holon/child/reference", json={"graph": parent_scene, "role": "scene"}
    ).status_code == 201
    again = client.post("/catalog/holon/child/reference", json={"graph": parent_scene, "role": "scene"})
    assert (again.status_code, again.json()["detail"]["error"]) == (409, "duplicate_reference")

    cycle = client.post("/catalog/holon/parent/reference", json={"graph": child_scene, "role": "scene"})
    assert (cycle.status_code, cycle.json()["detail"]["error"]) == (400, "reference_cycle")

    bad = client.post("/catalog/holon/child/reference", json={"graph": parent_scene, "role": "nope"})
    assert (bad.status_code, bad.json()["detail"]["error"]) == (400, "bad_role")


def test_a_reference_order_below_one_is_a_422(client):
    create(client)
    response = client.post(
        "/catalog/holon/todo/reference", json={"graph": "urn:g:x", "role": "shape", "order": 0}
    )
    assert response.status_code == 422


def test_removing_a_reference_that_is_not_there_is_a_404(client):
    create(client)
    response = client.delete("/catalog/holon/todo/reference", params={"reference": "urn:r:none"})
    assert response.status_code == 404


# --- POST /holon into a catalogued holon -----------------------------------------


def push(client, **extra):
    databook = extra.pop("databook", DATABOOK)
    return client.post("/holon", json={"databook": databook, **extra})


def test_holon_and_role_write_into_the_holons_first_graph_for_that_role(client, store):
    entry = create(client)
    response = push(client, holon="todo", role="scene")
    assert response.status_code == 200, response.text
    scene = graph_of(entry, "scene")
    assert len(store.graph(scene)) == 2
    # Nothing leaked into a dataset-wide graph, or into the holon's other graphs.
    assert len(store.graph("urn:rt:scene")) == 0
    assert len(store.graph(graph_of(entry, "event"))) == 0


def test_the_graph_appears_in_the_store_only_when_it_is_first_written(client, store):
    entry = create(client)
    event = graph_of(entry, "event")
    assert len(store.graph(event)) == 0
    push(client, holon=entry["holon"], role="event")
    assert len(store.graph(event)) == 2


def test_role_wins_over_the_databooks_own_graph(client, store):
    entry = create(client)
    response = push(client, databook=DATABOOK_WITH_GRAPH, holon="todo", role="scene")
    assert response.status_code == 200, response.text
    assert len(store.graph(graph_of(entry, "scene"))) == 1
    assert len(store.graph("urn:ex:frontmatter-graph")) == 0


def test_a_named_graph_must_be_one_the_holon_owns(client, store):
    create(client)
    other = create(client, "notes")
    for target in ("urn:ex:somewhere-else", graph_of(other, "scene")):
        response = push(client, holon="todo", graph_iri=target)
        assert response.status_code == 400, response.text
        assert response.json()["detail"]["error"] == "not_owned"
    assert len(store.graph("urn:ex:somewhere-else")) == 0


def test_create_holon_passes_on_what_the_reader_warned_about(client, store):
    older = DATABOOK_WITH_GRAPH.replace("```turtle\n", "```turtle\n<!-- databook:id: data -->\n")
    response = push(client, databook=older, holon="todo", role="scene", block_id="data")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sourceBlock"] == "data" and body["warnings"][0].startswith("W_OLDER_FORM")
    assert "warnings" not in push(client, databook=DATABOOK_WITH_GRAPH, holon="todo", role="scene").json()


def test_the_databooks_graph_must_also_be_owned_when_a_holon_is_named(client):
    create(client)
    response = push(client, databook=DATABOOK_WITH_GRAPH, holon="todo")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "not_owned"


def test_an_owned_graph_may_be_named_directly(client, store):
    entry = create(client)
    second = client.post("/catalog/holon/todo/graph", json={"role": "scene"}).json()["graph"]
    response = push(client, holon="todo", role="scene", graph_iri=second)
    assert response.status_code == 200, response.text
    assert len(store.graph(second)) == 2
    assert len(store.graph(graph_of(entry, "scene"))) == 0


def test_a_role_that_does_not_match_the_named_graph_is_refused(client):
    entry = create(client)
    response = push(client, holon="todo", role="event", graph_iri=graph_of(entry, "scene"))
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "role_mismatch"


def test_a_retired_graph_is_not_written_to(client, store):
    entry = create(client)
    event = graph_of(entry, "event")
    client.post("/catalog/graph/retire", json={"graph": event})
    response = push(client, holon="todo", graph_iri=event)
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "graph_retired"
    assert len(store.graph(event)) == 0


def test_a_role_the_holon_has_no_active_graph_for_is_a_409_not_a_redirect(client, store):
    create(client, roles=["scene"])
    response = push(client, holon="todo", role="event")
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "no_graph_for_role"
    assert all(len(g) == 0 for g in store.ds.graphs() if str(g.identifier) != "urn:rt:catalog")


def test_an_unknown_holon_is_a_404(client):
    response = push(client, holon="ghost", role="scene")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "not_catalogued"


def test_a_role_without_a_holon_is_a_400(client):
    assert push(client, role="scene").status_code == 400


def test_an_unknown_role_is_a_400(client):
    create(client)
    response = push(client, holon="todo", role="ontology")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "bad_role"


def test_without_a_holon_nothing_about_post_holon_changes(client, store):
    response = push(client, graph_iri="urn:ex:plain")
    assert response.status_code == 200, response.text
    assert len(store.graph("urn:ex:plain")) == 2
    # And the databook's own graph is still honoured.
    assert push(client, databook=DATABOOK_WITH_GRAPH).status_code == 200
    assert len(store.graph("urn:ex:frontmatter-graph")) == 1
    # And with no graph at all it is still refused.
    assert push(client).status_code == 400


# --- GET /graphs annotates graphs a holon owns --------------------------------


async def test_graph_listing_annotates_owned_graphs(client, store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid="11111111-2222-4333-8444-555555555555")
    scene = entry.own("scene")[0]
    store.ds.graph(URIRef(scene)).add((URIRef("urn:ex:a"), URIRef("urn:ex:p"), Literal("x")))
    store.ds.graph(URIRef(conn.holons_graph)).add((URIRef("urn:ex:b"), URIRef("urn:ex:p"), Literal("y")))

    from holonbridge.routes import graphs as graph_routes

    app = FastAPI()
    app.include_router(graph_routes.router)
    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    http = TestClient(app)

    listing = {g["graph"]: g for g in http.get("/graphs").json()["graphs"]}
    assert listing[scene]["holon"] == entry.holon
    assert listing[scene]["holonRole"] == "scene"
    assert listing[scene]["graphStatus"] == "active"
    assert listing[conn.catalog_graph]["holonRole"] == "catalog"
    # an unowned dataset-wide graph is listed exactly as before
    assert set(listing[conn.holons_graph]) == {"graph", "triples"}


async def test_graph_listing_is_unchanged_without_a_catalog(store, conn):
    store.ds.graph(URIRef(conn.holons_graph)).add((URIRef("urn:ex:b"), URIRef("urn:ex:p"), Literal("y")))
    from holonbridge.routes import graphs as graph_routes

    app = FastAPI()
    app.include_router(graph_routes.router)
    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    body = TestClient(app).get("/graphs").json()
    assert body["graphs"] == [{"graph": conn.holons_graph, "triples": 1}]
