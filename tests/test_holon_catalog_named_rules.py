"""Per-holon named-rule registries (holon catalog, Phase 6b).

A holon's rules live in its ``reactor`` graphs (with its triggers); the dataset
keeps them in ``named-rules``, which is the last place a holon looks. A rule run
for a holon reads only the holon's graphs and writes only into graphs it owns.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import RDF, Literal, URIRef

from holonbridge import holon_catalog as hc
from holonbridge import holon_registry as hr
from holonbridge.acl import Animus
from holonbridge.cache import RegistryCache
from holonbridge.config import Settings
from holonbridge.deps import (
    get_client,
    get_personas,
    get_registry,
    require_animus,
    require_conn,
)
from holonbridge.named_rules import load_holon_named_rules, load_named_rules
from holonbridge.persona_state import PersonaStore
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import named_rules as rules_routes

from .test_holon_catalog_named_queries import (
    CONN,
    EX,
    GUID_A,
    GUID_B,
    PERSON,
    THING,
    Store,
    _add_thing,
    _grant_read,
    _subjects,
)

HB = "https://w3id.org/holonbridge/"
DATASET_RULES = CONN.graph("named-rules")
SEEN = f"{EX}seen"
DERIVE = f"CONSTRUCT {{ ?s <{SEEN}> true }} WHERE {{ ?s a <{THING}> }}"


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


def _rule(store, graph: str, rule_id: str, target: str, construct: str = DERIVE, *, order: int | None = None) -> str:
    node = URIRef(f"{HB}rule/{rule_id}@{graph}")
    g = store.ds.graph(URIRef(graph))
    g.add((node, RDF.type, URIRef(f"{HB}NamedRule")))
    g.add((node, URIRef(f"{HB}id"), Literal(rule_id)))
    g.add((node, URIRef(f"{HB}construct"), Literal(construct)))
    g.add((node, URIRef(f"{HB}targetGraph"), URIRef(target)))
    g.add((node, URIRef(f"{HB}writeMode"), Literal("Append")))
    if order is not None:
        g.add((node, URIRef(f"{HB}order"), Literal(order)))
    return str(node)


async def _world():
    """alpha: scene + reactor, references beta's reactor graph. beta: scene + reactor."""
    store = Store()
    store.admin = True
    roles = ("scene", "reactor")
    a = await hc.create_entry(store, CONN, slug="alpha", guid=GUID_A, roles=roles)
    b = await hc.create_entry(store, CONN, slug="beta", guid=GUID_B, roles=roles)
    await hc.add_reference(store, CONN, a.holon, b.own("reactor")[0], "reactor")
    a_scene, b_scene = a.own("scene")[0], b.own("scene")[0]
    _rule(store, a.own("reactor")[0], "a-rule", a_scene, order=2)
    _rule(store, a.own("reactor")[0], "shadowed", a_scene, "CONSTRUCT { ?s <urn:ex:p> 1 } WHERE { ?s a <urn:ex:Thing> } # alpha")
    _rule(store, b.own("reactor")[0], "b-rule", b_scene, order=1)
    _rule(store, b.own("reactor")[0], "shadowed", b_scene, "CONSTRUCT { ?s <urn:ex:p> 2 } WHERE { ?s a <urn:ex:Thing> } # beta")
    _rule(store, DATASET_RULES, "ds-rule", CONN.graph("scene"))
    _rule(store, DATASET_RULES, "shadowed", CONN.graph("scene"), "CONSTRUCT { ?s <urn:ex:p> 3 } WHERE { ?s a <urn:ex:Thing> } # dataset")
    _add_thing(store, a_scene, f"{EX}a-thing")
    _add_thing(store, b_scene, f"{EX}b-thing")
    _add_thing(store, CONN.scene_graph, f"{EX}dataset-thing")
    a = await hc.resolve(store, CONN, a.holon)
    b = await hc.resolve(store, CONN, b.holon)
    store.admin = False
    return store, a, b


def _app(store, tmp_path):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(rules_routes.router)
    app.include_router(catalog_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON, real_person=PERSON)

    registry = RegistryCache(ttl=60.0)
    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    app.dependency_overrides[get_registry] = lambda: registry
    app.dependency_overrides[get_personas] = lambda: PersonaStore(tmp_path / "personas.json")
    return TestClient(app)


def _ids(resp) -> list[str]:
    return [r["id"] for r in resp.json()["rules"]]


def _written(store, graph: str) -> set[str]:
    return {str(s) for s in store.ds.graph(URIRef(graph)).subjects(URIRef(SEEN), None)}


# --- which graphs ---------------------------------------------------------------------


async def test_a_holons_rules_come_from_its_reactor_graphs_then_the_datasets_rule_graph():
    store, a, b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "reactor", dataset_graph=DATASET_RULES)
    assert view.graphs == (a.own("reactor")[0], b.own("reactor")[0], DATASET_RULES)
    default = await hr.registry_view(store, CONN, "alpha", "reactor")
    assert default.graphs[-1] == CONN.graph("named-triggers")  # without the override: the trigger graph


async def test_the_merged_load_keeps_the_first_rule_and_the_declared_order():
    store, a, b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "reactor", dataset_graph=DATASET_RULES)
    result = await load_holon_named_rules(store, CONN, view.graphs)
    assert [r.id for r in result.rules] == ["b-rule", "a-rule", "ds-rule", "shadowed"]  # order 1, 2, then by id
    assert "# alpha" in result.by_id("shadowed").construct
    assert result.by_id("b-rule").registry == b.own("reactor")[0]
    assert len([w for w in result.warnings if "'shadowed'" in w]) == 2


async def test_a_plain_load_is_the_dataset_rule_graph_alone():
    store, _a, _b = await _world()
    result = await load_named_rules(store, CONN)
    assert [r.id for r in result.rules] == ["ds-rule", "shadowed"]
    assert all(r.registry == DATASET_RULES for r in result.rules)


# --- reading --------------------------------------------------------------------------


async def test_a_list_without_a_holon_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).get("/named-rules").json()
    assert [r["id"] for r in body["rules"]] == ["ds-rule", "shadowed"]
    assert "holon" not in body and all("registry" not in r for r in body["rules"])


async def test_a_list_with_a_holon_is_its_merged_registry(tmp_path):
    store, a, b = await _world()
    resp = _app(store, tmp_path).get("/named-rules", params={"holon": "alpha"})
    body = resp.json()
    assert resp.status_code == 200 and _ids(resp) == ["b-rule", "a-rule", "ds-rule", "shadowed"]
    assert body["holon"] == a.holon
    assert [r["origin"] for r in body["registries"]] == ["own", "referenced", "dataset"]
    assert {r["id"]: r["registry"] for r in body["rules"]}["b-rule"] == b.own("reactor")[0]
    assert any("'shadowed'" in w for w in body["warnings"])


async def test_get_resolves_a_shadowed_id_in_the_holons_registry(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    inside = http.get("/named-rule/shadowed", params={"holon": "alpha"}).json()
    outside = http.get("/named-rule/shadowed").json()
    assert "# alpha" in inside["construct"] and inside["registry"] == a.own("reactor")[0]
    assert "# dataset" in outside["construct"]
    assert http.get("/named-rule/a-rule").status_code == 404


async def test_an_unknown_holon_is_a_404_on_every_route(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.get("/named-rules", params={"holon": "nobody"}).status_code == 404
    assert http.get("/named-rule/a-rule", params={"holon": "nobody"}).status_code == 404
    assert http.post("/named-rule/a-rule/run", json={"holon": "nobody"}).status_code == 404
    assert http.post("/named-rules/run", json={"holon": "nobody"}).status_code == 404
    assert http.post("/named-rules/reload", params={"holon": "nobody"}).status_code == 404


async def test_a_restricted_holons_rules_are_refused_without_a_grant(tmp_path):
    store, a, _b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    http = _app(store, tmp_path)
    for resp in (
        http.get("/named-rules", params={"holon": "alpha"}),
        http.get("/named-rule/a-rule", params={"holon": "alpha"}),
        http.post("/named-rule/a-rule/run", json={"holon": "alpha"}),
        http.post("/named-rules/run", json={"holon": "alpha"}),
    ):
        assert resp.status_code == 403 and "restricted holon" in resp.json()["detail"]
    assert http.get("/named-rules").status_code == 200
    _grant_read(store, a.holon)
    assert http.get("/named-rules", params={"holon": "alpha"}).status_code == 200


# --- running --------------------------------------------------------------------------


async def test_a_holon_run_reads_the_holons_graphs_and_writes_into_its_own(tmp_path):
    store, a, b = await _world()
    resp = _app(store, tmp_path).post("/named-rule/a-rule/run", json={"holon": "alpha"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["executed"] is True and body["holon"] == a.holon
    # only alpha's own scene graph was read: the dataset-wide and beta's things are not derived
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing"}
    assert set(store.scopes[-1]["named"]) == set(a.scope_graphs()) and store.scopes[-1]["construct"]
    assert _written(store, b.own("scene")[0]) == set() and _written(store, CONN.scene_graph) == set()


async def test_a_run_without_a_holon_is_unscoped_and_unchanged(tmp_path):
    store, _a, _b = await _world()
    resp = _app(store, tmp_path).post("/named-rule/ds-rule/run", json={})
    assert resp.status_code == 200 and "holon" not in resp.json()
    assert not store.scopes
    assert _written(store, CONN.scene_graph) >= {f"{EX}dataset-thing"}


async def test_a_holon_run_aimed_outside_the_holon_is_refused_before_anything_is_written(tmp_path):
    store, a, b = await _world()
    http = _app(store, tmp_path)
    before = len(store.updates)
    # a dataset rule found through the holon registry still targets the dataset scene graph
    resp = http.post("/named-rule/ds-rule/run", json={"holon": "alpha"})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "target_outside_holon"
    # the holon's own rule pointed elsewhere by override
    other = http.post("/named-rule/a-rule/run", json={"holon": "alpha", "target_graph": b.own("scene")[0]})
    assert other.status_code == 400 and other.json()["detail"]["error"] == "target_outside_holon"
    dry = http.post("/named-rule/ds-rule/run", json={"holon": "alpha", "dry_run": True})
    assert dry.status_code == 400
    assert len(store.updates) == before and not store.scopes


async def test_an_override_into_a_graph_the_holon_owns_is_allowed(tmp_path):
    store, a, _b = await _world()
    event = a.own("reactor")[0]  # an own graph of another role is still its own
    resp = _app(store, tmp_path).post(
        "/named-rule/a-rule/run", json={"holon": "alpha", "target_graph": event}
    )
    assert resp.status_code == 200 and _written(store, event) == {f"{EX}a-thing"}


async def test_a_retired_graph_is_not_a_target(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    extra = await hc.add_graph(store, CONN, "alpha", "scene")
    await hc.retire_graph(store, CONN, extra)
    store.admin = False
    resp = _app(store, tmp_path).post("/named-rule/a-rule/run", json={"holon": "alpha", "target_graph": extra})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "target_outside_holon"


async def test_a_dry_run_names_the_holon_and_writes_nothing(tmp_path):
    store, a, _b = await _world()
    resp = _app(store, tmp_path).post("/named-rule/a-rule/run", json={"holon": "alpha", "dry_run": True})
    assert resp.status_code == 200 and resp.json()["executed"] is False and resp.json()["holon"] == a.holon
    assert not store.scopes


async def test_a_store_without_dataset_parameters_is_refused(tmp_path):
    store, _a, _b = await _world()
    from holonbridge.conn import Conn

    other = Conn(base_url=CONN.base_url, dataset=CONN.dataset, overridden=False, bank_name="local", store_kind="fluree")
    http = _app(store, tmp_path)
    http.app.dependency_overrides[require_conn] = lambda: other
    resp = http.post("/named-rule/a-rule/run", json={"holon": "alpha"})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "holon_scope_unsupported"


async def test_run_all_with_a_holon_runs_its_rules_and_reports_those_aimed_outside(tmp_path):
    store, a, _b = await _world()
    resp = _app(store, tmp_path).post("/named-rules/run", json={"holon": "alpha", "stop_on_error": False})
    body = resp.json()
    assert resp.status_code == 200 and body["holon"] == a.holon
    # b-rule targets beta's graph and ds-rule the dataset's: both refused, a-rule and the shadowing rule ran
    ran = {r["ruleId"] for r in body["results"]}
    failed = {e["ruleId"] for e in body["errors"]}
    assert ran == {"a-rule", "shadowed"} and failed == {"b-rule", "ds-rule"}
    assert all(e["detail"]["error"] == "target_outside_holon" for e in body["errors"])
    assert _written(store, CONN.scene_graph) == set()


async def test_run_all_without_a_holon_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).post("/named-rules/run", json={}).json()
    assert body["ran"] == 2 and "holon" not in body and not store.scopes


# --- reload and MCP -------------------------------------------------------------------


async def test_reloading_through_a_holon_drops_its_cached_view(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    http.get("/named-rules", params={"holon": "alpha"})
    _rule(store, DATASET_RULES, "sneaked-in", CONN.graph("scene"))
    assert "sneaked-in" not in _ids(http.get("/named-rules", params={"holon": "alpha"}))
    resp = http.post("/named-rules/reload", params={"holon": "alpha"})
    assert resp.status_code == 200 and "count" not in resp.json()
    assert "sneaked-in" in _ids(http.get("/named-rules", params={"holon": "alpha"}))


async def test_a_plain_reload_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).post("/named-rules/reload").json()
    assert body["count"] == 2 and body["ok"] is True


async def test_mcp_forwards_the_holon(monkeypatch):
    from holonbridge_mcp.tools import named_rules as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_named_rules(holon="alpha")
    await tools.get_named_rule("r", holon="alpha")
    await tools.run_named_rule("r", holon="alpha")
    await tools.run_all_named_rules(holon="alpha")
    await tools.reload_named_rules(holon="alpha")
    assert seen[0] == ("GET", "/named-rules", None, {"holon": "alpha"})
    assert seen[1] == ("GET", "/named-rule/r", None, {"holon": "alpha"})
    assert seen[2][2]["holon"] == "alpha" and seen[3][2]["holon"] == "alpha"
    assert seen[4] == ("POST", "/named-rules/reload", None, {"holon": "alpha"})


async def test_mcp_without_a_holon_sends_what_it_always_did(monkeypatch):
    from holonbridge_mcp.tools import named_rules as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_named_rules()
    await tools.get_named_rule("r")
    await tools.run_named_rule("r")
    await tools.run_all_named_rules()
    await tools.reload_named_rules()
    assert seen[0] == ("GET", "/named-rules", None, None)
    assert seen[1] == ("GET", "/named-rule/r", None, None)
    assert "holon" not in seen[2][2] and "holon" not in seen[3][2]
    assert seen[4] == ("POST", "/named-rules/reload", None, None)
