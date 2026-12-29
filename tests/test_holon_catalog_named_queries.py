"""Per-holon named-query registries (holon catalog, Phase 6a).

A holon's registry is its own ``named-query`` graphs, then the ones it references,
then the dataset graph; an id found twice keeps the first and the shadowed one is
reported. A request naming no holon must read, write and cache exactly as before,
so most of these tests come in pairs: with a holon, and without.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import RDF, Dataset, Literal, URIRef

from holonbridge import holon_catalog as hc
from holonbridge import holon_registry as hr
from holonbridge.acl import Animus
from holonbridge.cache import RegistryCache
from holonbridge.config import Settings
from holonbridge.conn import Conn
from holonbridge.deps import (
    get_client,
    get_personas,
    get_registry,
    require_animus,
    require_conn,
)
from holonbridge.named_queries import load_holon_named_queries, load_named_queries
from holonbridge.persona_state import PersonaStore
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import named_queries as nq_routes

from ._identity import PERSON_IRI
from ._rdfstore import RdfStore
from .test_holon_catalog_scoped import ScopedStore

CONN = Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")
HB = "https://w3id.org/holonbridge/"
EX = "urn:ex:"
GUID_A = "11111111-2222-4333-8444-555555555555"
GUID_B = "66666666-7777-4888-8999-aaaaaaaaaaaa"
THING = f"{EX}Thing"
PERSON = PERSON_IRI
DATASET_REGISTRY = CONN.graph("named-queries")
SELECT_THINGS = f"SELECT ?s WHERE {{ ?s a <{THING}> }}"


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


class Store(ScopedStore):
    """``ScopedStore`` whose CONSTRUCT is scoped by dataset parameters too."""

    async def construct(self, conn, query, *, default_graph=None, timeout=None, default_graphs=None, named_graphs=None):
        if default_graphs is None and named_graphs is None:
            return await super().construct(conn, query, default_graph=default_graph)
        self.scopes.append({"default": list(default_graphs or []), "named": list(named_graphs or []), "construct": True})
        view = Dataset(default_union=False)
        for iri in named_graphs or ():
            for triple in self.ds.graph(URIRef(iri)):
                view.graph(URIRef(iri)).add(triple)
        for iri in default_graphs or ():
            for triple in self.ds.graph(URIRef(iri)):
                view.default_context.add(triple)
        return view.query(query).graph.serialize(format="turtle")


def _register(store, graph: str, query_id: str, sparql: str = SELECT_THINGS, *, label: str | None = None, iri: str | None = None) -> str:
    node = URIRef(iri or f"{HB}query/{query_id}@{graph}")
    g = store.ds.graph(URIRef(graph))
    g.add((node, RDF.type, URIRef(f"{HB}NamedQuery")))
    g.add((node, URIRef(f"{HB}id"), Literal(query_id)))
    g.add((node, URIRef(f"{HB}sparql"), Literal(sparql)))
    if label:
        g.add((node, URIRef(f"{HB}label"), Literal(label)))
    return str(node)


def _add_thing(store, graph: str, subject: str) -> None:
    store.ds.graph(URIRef(graph)).add((URIRef(subject), RDF.type, URIRef(THING)))


async def _world():
    """alpha: scene + named-query graphs, references beta's named-query graph.
    beta: scene + named-query graphs. The dataset registry has two queries."""
    store = Store()
    store.admin = True
    roles = ("scene", "named-query")
    a = await hc.create_entry(store, CONN, slug="alpha", guid=GUID_A, roles=roles)
    b = await hc.create_entry(store, CONN, slug="beta", guid=GUID_B, roles=roles)
    await hc.add_reference(store, CONN, a.holon, b.own("named-query")[0], "named-query")
    _register(store, a.own("named-query")[0], "a-only", label="alpha only")
    _register(store, a.own("named-query")[0], "shadowed", "SELECT ?x WHERE { BIND(1 AS ?x) } # alpha")
    _register(store, b.own("named-query")[0], "b-only")
    _register(store, b.own("named-query")[0], "shadowed", "SELECT ?x WHERE { BIND(2 AS ?x) } # beta")
    _register(store, DATASET_REGISTRY, "ds-only")
    _register(store, DATASET_REGISTRY, "shadowed", "SELECT ?x WHERE { BIND(3 AS ?x) } # dataset")
    _add_thing(store, a.own("scene")[0], f"{EX}a-thing")
    _add_thing(store, b.own("scene")[0], f"{EX}b-thing")
    _add_thing(store, CONN.scene_graph, f"{EX}dataset-thing")
    a = await hc.resolve(store, CONN, a.holon)
    b = await hc.resolve(store, CONN, b.holon)
    store.admin = False
    return store, a, b


def _app(store, tmp_path, *, cache=None):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(nq_routes.router)
    app.include_router(catalog_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON, real_person=PERSON)

    registry = cache or RegistryCache(ttl=60.0)
    app.state.cache = registry
    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    app.dependency_overrides[get_registry] = lambda: registry
    app.dependency_overrides[get_personas] = lambda: PersonaStore(tmp_path / "personas.json")
    return TestClient(app)


def _ids(resp) -> list[str]:
    return [q["id"] for q in resp.json()["queries"]]


def _grant_read(store, holon: str) -> None:
    store.ds.graph(URIRef(CONN.holons_graph)).add(
        (URIRef(holon), URIRef("https://w3id.org/holon/grantsRead"), URIRef(PERSON))
    )


def _subjects(resp) -> set[str]:
    return {b["s"]["value"] for b in resp.json()["results"]["results"]["bindings"]}


# --- which graphs ----------------------------------------------------------------------


async def test_a_holons_registry_is_own_then_referenced_then_dataset():
    store, a, b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "named-query")
    assert view is not None
    assert view.graphs == (a.own("named-query")[0], b.own("named-query")[0], DATASET_REGISTRY)
    assert [s.origin for s in view.sources] == [hr.OWN, hr.REFERENCED, hr.DATASET]
    assert view.own_graphs == (a.own("named-query")[0],)


async def test_a_holon_that_owns_nothing_for_the_role_still_reads_the_dataset_registry():
    store = Store()
    store.admin = True
    await hc.create_entry(store, CONN, slug="bare", guid=GUID_A)  # default roles: no named-query
    view = await hr.registry_view(store, CONN, "bare", "named-query")
    assert view is not None and view.graphs == (DATASET_REGISTRY,) and view.own_graphs == ()


async def test_an_unknown_holon_has_no_view():
    store, _a, _b = await _world()
    assert await hr.registry_view(store, CONN, "nobody", "named-query") is None


async def test_the_cache_kind_follows_the_sources_in_order():
    store, a, b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "named-query")
    kind = view.cache_kind("named-queries")
    assert kind.startswith(f"named-queries@{a.holon}@")
    await hc.add_graph(_admin(store), CONN, "alpha", "named-query")
    again = await hr.registry_view(store, CONN, "alpha", "named-query")
    assert again.cache_kind("named-queries") != kind


def _admin(store):
    store.admin = True
    return store


# --- merged loading --------------------------------------------------------------------


async def test_the_merged_load_keeps_the_first_definition_and_reports_the_rest():
    store, a, b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "named-query")
    result = await load_holon_named_queries(store, CONN, view.graphs)
    assert [q.id for q in result.queries] == ["a-only", "b-only", "ds-only", "shadowed"]
    shadowed = result.by_id("shadowed")
    assert "# alpha" in shadowed.sparql and shadowed.registry == a.own("named-query")[0]
    assert result.by_id("b-only").registry == b.own("named-query")[0]
    assert result.by_id("ds-only").registry == DATASET_REGISTRY
    assert len([w for w in result.warnings if "'shadowed'" in w]) == 2


async def test_a_plain_load_is_the_dataset_registry_alone():
    store, _a, _b = await _world()
    result = await load_named_queries(store, CONN)
    assert [q.id for q in result.queries] == ["ds-only", "shadowed"]
    assert all(q.registry == DATASET_REGISTRY for q in result.queries)


# --- reading through the routes --------------------------------------------------------


async def test_a_list_without_a_holon_is_the_dataset_registry_exactly(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).get("/named-queries").json()
    assert [q["id"] for q in body["queries"]] == ["ds-only", "shadowed"]
    assert "holon" not in body and "registries" not in body
    assert all("registry" not in q for q in body["queries"])


async def test_a_list_with_a_holon_is_its_merged_registry(tmp_path):
    store, a, b = await _world()
    resp = _app(store, tmp_path).get("/named-queries", params={"holon": "alpha"})
    body = resp.json()
    assert resp.status_code == 200 and _ids(resp) == ["a-only", "b-only", "ds-only", "shadowed"]
    assert body["holon"] == a.holon
    assert [r["origin"] for r in body["registries"]] == ["own", "referenced", "dataset"]
    by_id = {q["id"]: q["registry"] for q in body["queries"]}
    assert by_id["a-only"] == a.own("named-query")[0] and by_id["b-only"] == b.own("named-query")[0]
    assert any("'shadowed'" in w for w in body["warnings"])


async def test_a_holon_is_named_by_iri_or_slug(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    assert _ids(http.get("/named-queries", params={"holon": a.holon})) == _ids(
        http.get("/named-queries", params={"holon": "alpha"})
    )


async def test_an_unknown_holon_is_a_404_on_every_read(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.get("/named-queries", params={"holon": "nobody"}).status_code == 404
    assert http.get("/named-query/a-only", params={"holon": "nobody"}).status_code == 404
    assert http.get("/named-query/a-only/schema", params={"holon": "nobody"}).status_code == 404
    assert http.post("/named-query/a-only/run", json={"holon": "nobody"}).status_code == 404
    assert http.post("/named-queries/reload", params={"holon": "nobody"}).status_code == 404


async def test_get_resolves_a_shadowed_id_in_the_holons_own_registry(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    inside = http.get("/named-query/shadowed", params={"holon": "alpha"}).json()
    outside = http.get("/named-query/shadowed").json()
    assert "# alpha" in inside["sparql"] and inside["registry"] == a.own("named-query")[0]
    assert "# dataset" in outside["sparql"] and "registry" not in outside


async def test_a_query_only_the_holon_has_is_unknown_without_it(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.get("/named-query/a-only", params={"holon": "alpha"}).status_code == 200
    assert http.get("/named-query/a-only").status_code == 404
    # and a sibling's own query is not reachable from alpha's registry... except via the reference
    assert http.get("/named-query/b-only", params={"holon": "alpha"}).status_code == 200
    assert http.get("/named-query/a-only", params={"holon": "beta"}).status_code == 404


async def test_the_schema_route_takes_a_holon(tmp_path):
    store, _a, _b = await _world()
    resp = _app(store, tmp_path).get("/named-query/a-only/schema", params={"holon": "alpha"})
    assert resp.status_code == 200 and resp.json()["id"] == "a-only"


# --- the read gate ---------------------------------------------------------------------


async def test_a_restricted_holons_registry_is_refused_to_a_caller_without_a_grant(tmp_path):
    store, a, _b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    http = _app(store, tmp_path)
    for resp in (
        http.get("/named-queries", params={"holon": "alpha"}),
        http.get("/named-query/a-only", params={"holon": "alpha"}),
        http.get("/named-query/a-only/schema", params={"holon": "alpha"}),
        http.post("/named-query/a-only/run", json={"holon": "alpha"}),
    ):
        assert resp.status_code == 403 and "restricted holon" in resp.json()["detail"]
    # the dataset registry and an open holon beside it are unaffected
    assert http.get("/named-queries").status_code == 200
    assert http.get("/named-queries", params={"holon": "beta"}).status_code == 200
    _grant_read(store, a.holon)
    assert http.get("/named-queries", params={"holon": "alpha"}).status_code == 200


async def test_a_reference_into_a_restricted_holon_does_not_open_it(tmp_path):
    store, _a, _b = await _world()
    await hc.set_read_access(store, CONN, "beta", restricted=True)  # alpha references beta's registry
    resp = _app(store, tmp_path).get("/named-queries", params={"holon": "alpha"})
    assert resp.status_code == 403 and "restricted holon" in resp.json()["detail"]


async def test_the_gate_is_checked_on_every_request_not_once_per_cached_load(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.get("/named-queries", params={"holon": "alpha"}).status_code == 200  # loaded and cached
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    assert http.get("/named-queries", params={"holon": "alpha"}).status_code == 403


# --- running ---------------------------------------------------------------------------


async def test_a_holon_run_reads_the_holons_graphs_and_nothing_else(tmp_path):
    store, a, b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/named-query/a-only/run", json={"holon": "alpha"})
    assert resp.status_code == 200
    # alpha's own graphs and the graphs it references are the dataset; the dataset-wide scene is not
    assert _subjects(resp) == {f"{EX}a-thing"}
    scope = store.scopes[-1]
    assert set(scope["named"]) == set(a.scope_graphs()) and set(scope["default"]) == set(a.scope_graphs())
    assert CONN.scene_graph not in scope["named"]
    body = resp.json()
    assert body["holon"] == a.holon and set(body["scope"]) == set(a.scope_graphs())


async def test_a_run_without_a_holon_is_not_scoped(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/named-query/ds-only/run", json={})
    assert resp.status_code == 200
    assert not store.scopes
    assert "holon" not in resp.json() and "scope" not in resp.json()


async def test_a_graph_outside_the_holon_is_refused(tmp_path):
    store, a, b = await _world()
    http = _app(store, tmp_path)
    other = b.own("scene")[0]
    resp = http.post("/named-query/a-only/run", json={"holon": "alpha", "graph": other})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "graph_outside_holon"
    inside = http.post("/named-query/a-only/run", json={"holon": "alpha", "graph": a.own("scene")[0]})
    assert inside.status_code == 200 and store.scopes[-1]["default"] == [a.own("scene")[0]]


async def test_a_target_graph_outside_the_scope_falls_back_to_the_whole_scope(tmp_path):
    store, a, _b = await _world()
    _register(store, a.own("named-query")[0], "targeted", iri=f"{a.holon}:query:targeted")
    store.ds.graph(URIRef(a.own("named-query")[0])).add(
        (URIRef(f"{a.holon}:query:targeted"), URIRef(f"{HB}targetGraph"), URIRef(CONN.scene_graph))
    )
    http = _app(store, tmp_path)
    resp = http.post("/named-query/targeted/run", json={"holon": "alpha"})
    assert resp.status_code == 200
    assert set(store.scopes[-1]["default"]) == set(a.scope_graphs())  # not the dataset scene graph


async def test_a_scoped_construct_carries_the_dataset_parameters(tmp_path):
    store, a, _b = await _world()
    _register(store, a.own("named-query")[0], "shape", f"CONSTRUCT {{ ?s a <{THING}> }} WHERE {{ ?s a <{THING}> }}")
    resp = _app(store, tmp_path).post("/named-query/shape/run", json={"holon": "alpha"})
    assert resp.status_code == 200 and "turtle" in resp.json()
    assert store.scopes[-1]["construct"] and set(store.scopes[-1]["named"]) == set(a.scope_graphs())


async def test_a_store_without_dataset_parameters_is_refused_not_run_dataset_wide(tmp_path):
    store, _a, _b = await _world()
    other = Conn(base_url=CONN.base_url, dataset=CONN.dataset, overridden=False, bank_name="local", store_kind="fluree")
    http = _app(store, tmp_path)
    http.app.dependency_overrides[require_conn] = lambda: other
    resp = http.post("/named-query/a-only/run", json={"holon": "alpha"})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "holon_scope_unsupported"
    assert not store.scopes


async def test_a_restricted_graph_in_the_scope_refuses_the_run(tmp_path):
    store, a, b = await _world()
    # alpha's registry is open, but its scope also takes in a scene graph of restricted gamma
    store.admin = True
    g = await hc.create_entry(store, CONN, slug="gamma", guid="99999999-8888-4777-8666-555555555555")
    await hc.add_reference(store, CONN, a.holon, g.own("scene")[0], "scene")
    await hc.set_read_access(store, CONN, "gamma", restricted=True)
    store.admin = False
    http = _app(store, tmp_path)
    assert http.get("/named-queries", params={"holon": "alpha"}).status_code == 200  # registry reads are not gamma's
    resp = http.post("/named-query/a-only/run", json={"holon": "alpha"})
    assert resp.status_code == 403 and "restricted holon" in resp.json()["detail"]
    assert not store.scopes
    # a dry run reads nothing, so it is not refused
    assert http.post("/named-query/a-only/run", json={"holon": "alpha", "dry_run": True}).status_code == 200


async def test_an_update_is_not_scoped_but_still_comes_from_the_holons_registry(tmp_path):
    store, a, _b = await _world()
    target = a.own("scene")[0]
    _register(store, a.own("named-query")[0], "stamp", f"INSERT DATA {{ GRAPH <{target}> {{ <{EX}x> <{EX}p> 1 }} }}")
    http = _app(store, tmp_path)
    assert http.post("/named-query/stamp/run", json={}).status_code == 404  # not in the dataset registry
    resp = http.post("/named-query/stamp/run", json={"holon": "alpha"})
    assert resp.status_code == 200 and resp.json()["ok"] is True
    assert not store.scopes and "scope" not in resp.json()
    assert (URIRef(f"{EX}x"), URIRef(f"{EX}p"), Literal(1)) in store.ds.graph(URIRef(target))


async def test_a_dry_run_names_the_holon_and_runs_nothing(tmp_path):
    store, a, _b = await _world()
    resp = _app(store, tmp_path).post("/named-query/a-only/run", json={"holon": "alpha", "dry_run": True})
    assert resp.status_code == 200 and resp.json()["executed"] is False and resp.json()["holon"] == a.holon
    assert not store.scopes


# --- registering -----------------------------------------------------------------------


def _body(query_id="fresh", **kw):
    return {"id": query_id, "sparql": SELECT_THINGS, **kw}


async def test_registering_into_a_holon_writes_its_own_graph_under_a_holon_iri(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    resp = http.post("/named-query", json=_body(holon="alpha", label="Fresh"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["graph"] == a.own("named-query")[0] and body["holon"] == a.holon
    assert body["iri"] == f"{a.holon}:query:fresh"
    assert (URIRef(body["iri"]), RDF.type, URIRef(f"{HB}NamedQuery")) in store.ds.graph(URIRef(a.own("named-query")[0]))
    # nothing leaked into the dataset registry
    assert (None, URIRef(f"{HB}id"), Literal("fresh")) not in store.ds.graph(URIRef(DATASET_REGISTRY))
    assert http.get("/named-query/fresh", params={"holon": "alpha"}).status_code == 200
    assert http.get("/named-query/fresh").status_code == 404


async def test_registering_without_a_holon_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    body = _app(store, tmp_path).post("/named-query", json=_body()).json()
    assert body["graph"] == DATASET_REGISTRY and body["iri"] == f"{HB}query/fresh" and "holon" not in body


async def test_a_holon_with_no_named_query_graph_is_told_to_add_one(tmp_path):
    store = Store()
    store.admin = True
    await hc.create_entry(store, CONN, slug="bare", guid=GUID_A)
    before = len(store.updates)
    resp = _app(store, tmp_path).post("/named-query", json=_body(holon="bare"))
    assert resp.status_code == 409 and resp.json()["detail"]["error"] == "no_registry_graph"
    assert len(store.updates) == before


async def test_registering_again_overwrites_in_place(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    http.post("/named-query", json=_body(holon="alpha", label="one"))
    http.post("/named-query", json=_body(holon="alpha", label="two"))
    graph = store.ds.graph(URIRef(a.own("named-query")[0]))
    node = URIRef(f"{a.holon}:query:fresh")
    assert list(graph.objects(node, URIRef(f"{HB}label"))) == [Literal("two")]
    assert len(list(graph.subjects(URIRef(f"{HB}id"), Literal("fresh")))) == 1


async def test_an_existing_own_definition_is_overwritten_in_the_graph_it_lives_in(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    second = await hc.add_graph(store, CONN, "alpha", "named-query")
    hand_made = _register(store, second, "legacy", iri="urn:ex:hand-made-legacy")
    http = _app(store, tmp_path)
    resp = http.post("/named-query", json=_body("legacy", holon="alpha", label="rewritten"))
    assert resp.status_code == 200 and resp.json()["graph"] == second
    graph = store.ds.graph(URIRef(second))
    assert list(graph.objects(URIRef(hand_made), None)) == []  # the old node is gone, not duplicated
    assert len(list(graph.subjects(URIRef(f"{HB}id"), Literal("legacy")))) == 1
    assert not list(store.ds.graph(URIRef(a.own("named-query")[0])).subjects(URIRef(f"{HB}id"), Literal("legacy")))


async def test_registering_into_a_holon_needs_write_access_to_its_graph(tmp_path):
    store, a, _b = await _world()
    store.admin = False
    store.write_grant = False
    resp = _app(store, tmp_path).post("/named-query", json=_body(holon="alpha"))
    assert resp.status_code == 403 and a.own("named-query")[0] in resp.json()["detail"]
    assert not any("fresh" in u for u in store.updates)


async def test_a_holon_registration_shadows_an_inherited_one_for_that_holon_only(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    http.post("/named-query", json={"id": "b-only", "sparql": "SELECT ?x WHERE { BIND(9 AS ?x) } # mine", "holon": "alpha"})
    mine = http.get("/named-query/b-only", params={"holon": "alpha"}).json()
    assert "# mine" in mine["sparql"] and mine["registry"] == a.own("named-query")[0]
    theirs = http.get("/named-query/b-only", params={"holon": "beta"}).json()
    assert "# mine" not in theirs["sparql"]


async def test_the_cache_does_not_serve_a_stale_holon_view_after_a_registration(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    assert "fresh" not in _ids(http.get("/named-queries", params={"holon": "alpha"}))
    http.post("/named-query", json=_body(holon="alpha"))
    assert "fresh" in _ids(http.get("/named-queries", params={"holon": "alpha"}))


async def test_a_dataset_registration_also_refreshes_every_holons_view(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    assert "late" not in _ids(http.get("/named-queries", params={"holon": "alpha"}))
    http.post("/named-query", json=_body("late"))
    assert "late" in _ids(http.get("/named-queries", params={"holon": "alpha"}))


# --- deleting --------------------------------------------------------------------------


async def test_deleting_through_a_holon_removes_only_from_a_graph_it_owns(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    resp = http.delete("/named-query/a-only", params={"holon": "alpha"})
    assert resp.status_code == 200 and resp.json()["graph"] == a.own("named-query")[0]
    assert http.get("/named-query/a-only", params={"holon": "alpha"}).status_code == 404


async def test_an_inherited_or_dataset_query_cannot_be_deleted_through_a_holon(tmp_path):
    store, _a, b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    inherited = http.delete("/named-query/b-only", params={"holon": "alpha"})
    dataset = http.delete("/named-query/ds-only", params={"holon": "alpha"})
    for resp in (inherited, dataset):
        assert resp.status_code == 409 and resp.json()["detail"]["error"] == "not_own_registry"
    assert http.get("/named-query/b-only", params={"holon": "beta"}).status_code == 200
    assert http.get("/named-query/ds-only").status_code == 200


async def test_deleting_a_shadowing_definition_uncovers_the_inherited_one(tmp_path):
    store, a, b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    assert "# alpha" in http.get("/named-query/shadowed", params={"holon": "alpha"}).json()["sparql"]
    assert http.delete("/named-query/shadowed", params={"holon": "alpha"}).status_code == 200
    now = http.get("/named-query/shadowed", params={"holon": "alpha"}).json()
    assert "# beta" in now["sparql"] and now["registry"] == b.own("named-query")[0]


async def test_deleting_an_unknown_id_through_a_holon_is_a_404(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    assert _app(store, tmp_path).delete("/named-query/nope", params={"holon": "alpha"}).status_code == 404


async def test_deleting_through_a_holon_needs_replace_access_to_the_graph(tmp_path):
    store, a, _b = await _world()
    store.admin = False
    store.replace_grant = False
    resp = _app(store, tmp_path).delete("/named-query/a-only", params={"holon": "alpha"})
    assert resp.status_code == 403 and a.own("named-query")[0] in resp.json()["detail"]


async def test_deleting_without_a_holon_still_checks_permission_before_existence(tmp_path):
    store, _a, _b = await _world()
    store.admin = False
    store.replace_grant = False
    assert _app(store, tmp_path).delete("/named-query/nope").status_code == 403
    store.admin = True
    assert _app(store, tmp_path).delete("/named-query/nope").status_code == 404


# --- reloading -------------------------------------------------------------------------


async def test_reloading_through_a_holon_drops_its_cached_view(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    http.get("/named-queries", params={"holon": "alpha"})
    _register(store, DATASET_REGISTRY, "sneaked-in")
    assert "sneaked-in" not in _ids(http.get("/named-queries", params={"holon": "alpha"}))  # still cached
    resp = http.post("/named-queries/reload", params={"holon": "alpha"})
    assert resp.status_code == 200 and "count" not in resp.json() and resp.json()["holon"].startswith("urn:holon:")
    assert "sneaked-in" in _ids(http.get("/named-queries", params={"holon": "alpha"}))


async def test_a_plain_reload_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).post("/named-queries/reload").json()
    assert body["count"] == 2 and body["ok"] is True


# --- the cache -------------------------------------------------------------------------


async def test_invalidating_a_kind_drops_its_per_holon_family_and_nothing_else():
    cache = RegistryCache(ttl=60.0)
    loads = []

    async def loader(c, cn):
        loads.append(1)
        return object()

    for kind in ("named-queries", "named-queries@h@abc", "named-queries@h@def", "named-rules", "named-queries-extra"):
        await cache.get(None, CONN, kind=kind, loader=loader)
    assert len(loads) == 5
    cache.invalidate(CONN, "named-queries")
    for kind in ("named-queries", "named-queries@h@abc", "named-queries@h@def"):
        await cache.get(None, CONN, kind=kind, loader=loader)
    assert len(loads) == 8  # the three were reloaded
    for kind in ("named-rules", "named-queries-extra"):
        await cache.get(None, CONN, kind=kind, loader=loader)
    assert len(loads) == 8  # the other two were not touched


# --- MCP -------------------------------------------------------------------------------


async def test_mcp_forwards_the_holon(monkeypatch):
    from holonbridge_mcp.tools import named_queries as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_named_queries(holon="alpha")
    await tools.get_named_query("q", holon="alpha")
    await tools.get_named_query_schema("q", holon="alpha")
    await tools.run_named_query("q", holon="alpha", graph="urn:g")
    await tools.reload_named_queries(holon="alpha")
    await tools.register_named_query("q", "SELECT * {}", holon="alpha")
    await tools.delete_named_query("q", holon="alpha")
    assert seen[0] == ("GET", "/named-queries", None, {"holon": "alpha"})
    assert seen[1] == ("GET", "/named-query/q", None, {"holon": "alpha"})
    assert seen[2] == ("GET", "/named-query/q/schema", None, {"holon": "alpha"})
    assert seen[3][2] == {"params": {}, "dry_run": False, "graph": "urn:g", "holon": "alpha"}
    assert seen[4] == ("POST", "/named-queries/reload", None, {"holon": "alpha"})
    assert seen[5][2]["holon"] == "alpha"
    assert seen[6] == ("DELETE", "/named-query/q", None, {"holon": "alpha"})


async def test_mcp_without_a_holon_sends_what_it_always_did(monkeypatch):
    from holonbridge_mcp.tools import named_queries as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_named_queries()
    await tools.get_named_query("q")
    await tools.run_named_query("q")
    await tools.register_named_query("q", "SELECT * {}")
    await tools.delete_named_query("q")
    assert seen[0] == ("GET", "/named-queries", None, None)
    assert seen[1] == ("GET", "/named-query/q", None, None)
    assert "holon" not in seen[2][2] and "holon" not in seen[3][2]
    assert seen[4] == ("DELETE", "/named-query/q", None, None)


# --- registering updates that take parameters ------------------------------------------

TASKS = "urn:ex:g:tasks"
PARAM_UPDATE = (
    f"INSERT {{ GRAPH <{TASKS}> {{ ?t <urn:ex:title> ?title ; <urn:ex:dependsOn> {{{{target}}}} . }} }}\n"
    "WHERE { BIND(IRI(CONCAT(\"urn:ex:task:\", STR({{id}}))) AS ?t) BIND(STR({{title}}) AS ?title) }"
)
PARAM_SPECS = [
    {"name": "id", "required": True},
    {"name": "title", "required": True},
    {"name": "target", "datatype": "IRI", "required": True},
]


async def test_an_update_with_bare_placeholders_registers_and_runs(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    http = _app(store, tmp_path)
    resp = http.post(
        "/named-query",
        json={"id": "add-task", "sparql": PARAM_UPDATE, "params": PARAM_SPECS, "holon": "alpha"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["kind"] == "update"
    run = http.post(
        "/named-query/add-task/run",
        json={
            "holon": "alpha",
            "params": {"id": "t1", "title": 'Say "hi"', "target": "urn:ex:task:t0"},
        },
    )
    assert run.status_code == 200, run.text
    graph = store.ds.graph(URIRef(TASKS))
    assert (URIRef("urn:ex:task:t1"), URIRef("urn:ex:title"), Literal('Say "hi"')) in graph
    assert (URIRef("urn:ex:task:t1"), URIRef("urn:ex:dependsOn"), URIRef("urn:ex:task:t0")) in graph


async def test_a_parameterised_update_still_needs_write_access_to_its_graphs(tmp_path):
    store, _a, _b = await _world()
    store.admin = False
    store.denied_write_graphs = {TASKS}
    resp = _app(store, tmp_path).post(
        "/named-query",
        json={"id": "add-task", "sparql": PARAM_UPDATE, "params": PARAM_SPECS, "holon": "alpha"},
    )
    assert resp.status_code == 403 and TASKS in resp.json()["detail"]
    assert not any("add-task" in u for u in store.updates)


async def test_a_parameter_that_names_a_graph_is_refused_even_to_an_admin(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    resp = _app(store, tmp_path).post(
        "/named-query",
        json={
            "id": "anywhere",
            "sparql": "INSERT DATA { GRAPH {{g}} { <urn:ex:s> <urn:ex:p> <urn:ex:o> } }",
            "params": [{"name": "g", "datatype": "IRI"}],
            "holon": "alpha",
        },
    )
    assert resp.status_code == 403 and "supplies a graph name" in resp.json()["detail"]
    assert not any("anywhere" in u for u in store.updates)


async def test_an_update_whose_graph_is_a_variable_is_refused_even_to_an_admin(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    resp = _app(store, tmp_path).post(
        "/named-query",
        json={
            "id": "dynamic",
            "sparql": (
                "INSERT { GRAPH ?g { <urn:ex:s> <urn:ex:p> <urn:ex:o> } } "
                f"WHERE {{ VALUES ?g {{ <{TASKS}> }} }}"
            ),
            "holon": "alpha",
        },
    )
    assert resp.status_code == 403 and "name each graph" in resp.json()["detail"]


async def test_a_quoted_placeholder_is_refused_with_a_hint(tmp_path):
    store, _a, _b = await _world()
    store.admin = True
    resp = _app(store, tmp_path).post(
        "/named-query",
        json={
            "id": "quoted",
            "sparql": f'INSERT DATA {{ GRAPH <{TASKS}> {{ <urn:ex:s> <urn:ex:p> "{{{{x}}}}" }} }}',
            "params": [{"name": "x"}],
            "holon": "alpha",
        },
    )
    assert resp.status_code == 403 and "write it bare" in resp.json()["detail"]


async def test_a_named_query_reads_evidence_only_when_it_names_it(tmp_path):
    store, a, _b = await _world()
    evidence = await hc.add_graph(store, CONN, a.holon, "evidence")
    _add_thing(store, evidence, f"{EX}a-claim")
    http = _app(store, tmp_path)
    plain = http.post("/named-query/a-only/run", json={"holon": "alpha"})
    named = http.post("/named-query/a-only/run", json={"holon": "alpha", "graph": evidence})
    assert plain.status_code == named.status_code == 200, plain.text + named.text
    assert f"{EX}a-claim" not in plain.text and f"{EX}a-claim" in named.text
