"""Per-holon portals (holon catalog, Phase 6d).

A holon's portals live in the ``reactor`` graphs it owns, beside its rules and triggers.
They merge like the other registries (own graphs, then referenced ones, then the
dataset's ``portals``); only a portal in an own graph is changed through the holon; a
portal governs the position property of fluents written through its holon, and a
crossing through a holon reads and writes that holon's fluent graphs and runs its lock
over the holon's scope. Pipelines are deferred and not covered.

Real ``traverse``, ``update_fluent`` and ``sequence.mint`` against rdflib's SPARQL engine
with the default graph NOT a union for scoped reads; SHACL is stubbed to conform.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from rdflib import Literal, URIRef
from rdflib.namespace import RDF

from holonbridge import fluent as fluent_mod
from holonbridge import fluent_transaction as tx_mod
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
from holonbridge.named_queries import load_holon_named_queries
from holonbridge.persona_state import PersonaStore
from holonbridge.portal import (
    governing_portals,
    load_holon_portals,
    load_portals,
    portal_node,
    portal_registry_graphs,
    registration_update,
    render_portal_turtle,
)
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import portals as portal_routes

from .test_fluent_ledger_race import CONFORMS, HEVT, HOLON
from .test_holon_catalog_named_queries import (
    CONN,
    EX,
    GUID_A,
    GUID_B,
    PERSON,
    Store as BaseStore,
    _grant_read,
    _register,
)

GUID_C = "99999999-aaaa-4bbb-8ccc-dddddddddddd"
GUID_D = "88888888-aaaa-4bbb-8ccc-dddddddddddd"
DATASET_PORTALS = CONN.graph("portals")
DATASET_QUERIES = CONN.graph("named-queries")
ANN = f"{EX}ann"
LOC = f"{EX}ann-loc"
LOCATED_IN = f"{EX}locatedIn"
CALAIS = f"{EX}Calais"
DOVER = f"{EX}Dover"
PASSPORT = f"{EX}hasPassport"
HAS_PASSPORT = f"SELECT ?ok WHERE {{ ?who <{PASSPORT}> ?ok }}"
ALWAYS_SHUT = "SELECT ?ok WHERE { BIND(false AS ?ok) }"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    hc._cache._entries.clear()

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(fluent_mod, "_evaluate_state_triggers", noop)
    monkeypatch.setattr(tx_mod, "_evaluate_state_triggers", noop)
    yield
    hc._cache._entries.clear()


class Store(BaseStore):
    """The scoped store, able to take fluent writes (SHACL stubbed to conform)."""

    async def shacl_validate(self, conn, *, target_graph: str, shapes_turtle: str) -> str:
        return CONFORMS

    async def get_graph(self, conn, graph_iri: str) -> str:
        return "" if graph_iri == conn.shapes_graph else await super().get_graph(conn, graph_iri)


def _portal_turtle(node, pid, *, frm=CALAIS, to=DOVER, lock="has-passport", boundary=None, status="Active"):
    return render_portal_turtle(
        node=node, portal_id=pid, from_holon=frm, to_holon=to, position_property=LOCATED_IN,
        lock=lock, effect=None, boundary_shapes=boundary, status=status, label=None,
        description=None, registered_by=PERSON, registered_at="2026-12-03T00:00:00+00:00",
    )


def _put_portal(store, graph: str, pid: str, *, node: str | None = None, **over) -> str:
    node = node or f"urn:hb:portal:{pid}@{graph}"
    store.ds.update(registration_update(graph, node, _portal_turtle(node, pid, **over)))
    return node


def _add(store, graph: str, s: str, p: str, o) -> None:
    store.ds.graph(URIRef(graph)).add((URIRef(s), URIRef(p), o if not isinstance(o, str) else URIRef(o)))


async def _world():
    """alpha: scene, fluent, event, reactor, named-query; references beta's reactor and
    named-query graphs. beta: reactor and named-query. gamma: a scene graph and a reactor
    graph but no fluent graph. delta: named-query graph only (unreferenced).

    alpha's scene holds Ann, her position fluent (at Calais) and her passport. The dataset
    graphs hold decoys: a different lock under the same id, and a passport only outside
    alpha's scope."""
    store = Store()
    store.admin = True
    a = await hc.create_entry(
        store, CONN, slug="alpha", guid=GUID_A, roles=("scene", "fluent", "event", "reactor", "named-query")
    )
    b = await hc.create_entry(store, CONN, slug="beta", guid=GUID_B, roles=("scene", "reactor", "named-query"))
    await hc.create_entry(store, CONN, slug="gamma", guid=GUID_C, roles=("scene", "reactor"))
    d = await hc.create_entry(store, CONN, slug="delta", guid=GUID_D, roles=("scene", "named-query"))
    await hc.add_reference(store, CONN, a.holon, b.own("reactor")[0], "reactor")
    await hc.add_reference(store, CONN, a.holon, b.own("named-query")[0], "named-query")
    a_scene, a_react, b_react = a.own("scene")[0], a.own("reactor")[0], b.own("reactor")[0]

    _register(store, b.own("named-query")[0], "has-passport", HAS_PASSPORT)
    _register(store, b.own("named-query")[0], "beta-only", HAS_PASSPORT)
    _register(store, DATASET_QUERIES, "has-passport", ALWAYS_SHUT)
    _register(store, d.own("named-query")[0], "hidden", HAS_PASSPORT)

    _put_portal(store, a_react, "gate")
    _put_portal(store, b_react, "gate", to=f"{EX}Elsewhere")
    _put_portal(store, b_react, "b-door")
    _put_portal(store, DATASET_PORTALS, "gate", to=f"{EX}Nowhere")
    _put_portal(store, DATASET_PORTALS, "ds-door")

    _add(store, a_scene, ANN, f"{EX}position", LOC)
    _add(store, a_scene, LOC, f"{HOLON}fluentProperty", LOCATED_IN)
    _add(store, a_scene, LOC, f"{HOLON}currentValue", CALAIS)
    _add(store, a_scene, LOC, f"{HOLON}currentAssertion", "urn:ex:assertion:seed")
    _add(store, a_scene, ANN, PASSPORT, Literal(True))
    _add(store, a.own("fluent")[0], "urn:ex:assertion:seed", f"{HEVT}forFluent", LOC)
    _add(store, a.own("fluent")[0], "urn:ex:assertion:seed", f"{HEVT}hasValue", CALAIS)
    _add(store, CONN.ontology_graph, LOCATED_IN, f"{HOLON}fluentOperationMode", f"{HOLON}SetValueMode")
    a = await hc.resolve(store, CONN, a.holon)
    b = await hc.resolve(store, CONN, b.holon)
    store.admin = False
    return store, a, b


def _app(store, tmp_path, *, conn=CONN):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(portal_routes.router)
    app.include_router(catalog_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON, real_person=PERSON)

    registry = RegistryCache(ttl=60.0)
    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    app.dependency_overrides[get_registry] = lambda: registry
    app.dependency_overrides[get_personas] = lambda: PersonaStore(tmp_path / "personas.json")
    return TestClient(app)


def _ids(resp) -> list[str]:
    return [p["id"] for p in resp.json()["portals"]]


def _value(store, graph: str, fluent: str = LOC) -> str | None:
    rows = list(store.ds.graph(URIRef(graph)).objects(URIRef(fluent), URIRef(f"{HOLON}currentValue")))
    return str(rows[0]) if rows else None


# --- which graphs ---------------------------------------------------------------------


async def test_the_merged_load_keeps_the_first_portal_and_records_where_it_came_from():
    store, a, b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "reactor", dataset_graph=DATASET_PORTALS)
    result = await load_holon_portals(store, CONN, view.graphs)
    assert [p.id for p in result.portals] == ["b-door", "ds-door", "gate"]
    gate = result.by_id("gate")
    assert gate.registry == a.own("reactor")[0] and gate.to_holon == DOVER
    assert result.by_id("b-door").registry == b.own("reactor")[0]
    assert result.by_id("ds-door").registry == DATASET_PORTALS
    shadowed = [w for w in result.warnings if "shadowed" in w]
    assert len(shadowed) == 2 and all("'gate'" in w for w in shadowed)


async def test_an_incomplete_portal_in_a_holon_graph_is_skipped_with_a_warning_in_the_merged_load():
    store, a, b = await _world()
    broken = "urn:hb:portal:broken"
    _add(store, a.own("reactor")[0], broken, str(RDF.type), "https://w3id.org/holonbridge/Portal")
    _add(store, a.own("reactor")[0], broken, "https://w3id.org/holonbridge/id", Literal("broken"))
    view = await hr.registry_view(store, CONN, "alpha", "reactor", dataset_graph=DATASET_PORTALS)
    result = await load_holon_portals(store, CONN, view.graphs)
    assert result.by_id("broken") is None and result.by_id("gate") is not None
    assert any("broken" in w and "shadowed" not in w for w in result.warnings)


async def test_a_plain_load_is_the_dataset_portal_graph_alone():
    store, _a, _b = await _world()
    result = await load_portals(store, CONN)
    assert [p.id for p in result.portals] == ["ds-door", "gate"]
    assert result.by_id("gate").to_holon == f"{EX}Nowhere"
    assert {p.registry for p in result.portals} == {DATASET_PORTALS}


async def test_the_graphs_that_govern_a_holons_writes_are_own_then_referenced_then_dataset():
    store, a, b = await _world()
    assert await portal_registry_graphs(store, CONN, "alpha") == (
        a.own("reactor")[0], b.own("reactor")[0], DATASET_PORTALS,
    )
    assert await portal_registry_graphs(store, CONN, None) == (DATASET_PORTALS,)
    assert await portal_registry_graphs(store, CONN, "nobody") == (DATASET_PORTALS,)


# --- governing ------------------------------------------------------------------------


async def test_a_holons_portal_governs_a_fluent_written_through_that_holon():
    store, a, _b = await _world()
    graphs = await portal_registry_graphs(store, CONN, "alpha")
    scene = a.own("scene")[0]
    assert sorted(await governing_portals(store, CONN, LOC, (scene,), graphs)) == ["b-door", "ds-door", "gate"]


async def test_a_holon_portal_does_not_govern_a_dataset_wide_write():
    store, a, _b = await _world()
    # a world with only alpha's own portal and nothing in the dataset graph
    store.ds.graph(URIRef(DATASET_PORTALS)).remove((None, None, None))
    store.ds.graph(URIRef(CONN.holons_graph)).add((URIRef(LOC), URIRef(f"{HOLON}fluentProperty"), URIRef(LOCATED_IN)))
    scene = a.own("scene")[0]
    through_alpha = await governing_portals(
        store, CONN, LOC, (scene,), await portal_registry_graphs(store, CONN, "alpha")
    )
    assert "gate" in through_alpha
    assert await governing_portals(store, CONN, LOC) == []


async def test_a_dataset_portal_still_governs_a_holons_fluents():
    store, a, _b = await _world()
    store.ds.graph(URIRef(a.own("reactor")[0])).remove((None, None, None))
    store.ds.graph(URIRef(await _b_react(store))).remove((None, None, None))
    governed = await governing_portals(
        store, CONN, LOC, (a.own("scene")[0],), await portal_registry_graphs(store, CONN, "alpha")
    )
    assert sorted(governed) == ["ds-door", "gate"]


async def _b_react(store) -> str:
    return (await hc.resolve(store, CONN, "beta")).own("reactor")[0]


async def _only_alphas_portal(store) -> None:
    """Leave alpha's own "gate" as the only portal anywhere."""
    for graph in (DATASET_PORTALS, await _b_react(store)):
        store.ds.graph(URIRef(graph)).remove((None, None, None))


async def test_a_fluent_update_through_a_governed_holon_is_refused_with_409():
    from holonbridge.fluent import Operation
    from holonbridge.routes import fluent as fluent_routes

    store, a, _b = await _world()
    await _only_alphas_portal(store)  # so nothing else could be what refuses the write
    body = fluent_routes.UpdateFluentRequest(
        fluent=LOC, operation=Operation.SET, value=DOVER, is_iri=True, holon="alpha"
    )
    with pytest.raises(HTTPException) as err:
        await fluent_routes.update(body, CONN, store, SimpleNamespace(person=PERSON), Settings())
    assert err.value.status_code == 409 and err.value.detail["error"] == "portal_governed"
    assert err.value.detail["portals"] == ["gate"]
    assert _value(store, a.own("scene")[0]) == CALAIS


async def test_a_batch_through_a_governed_holon_is_refused_whole():
    from holonbridge.fluent import Operation
    from holonbridge.routes import fluent as fluent_routes

    store, a, _b = await _world()
    await _only_alphas_portal(store)
    body = fluent_routes.UpdateFluentsRequest(
        holon="alpha",
        operations=[fluent_routes.FluentOperationItem(fluent=LOC, operation=Operation.SET, value=DOVER, is_iri=True)],
    )
    with pytest.raises(HTTPException) as err:
        await fluent_routes.update_many(body, CONN, store, SimpleNamespace(person=PERSON), Settings())
    assert err.value.status_code == 409 and err.value.detail["error"] == "portal_governed"
    assert _value(store, a.own("scene")[0]) == CALAIS


# --- reading the registry -------------------------------------------------------------


async def test_a_list_without_a_holon_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).get("/portals").json()
    assert [p["id"] for p in body["portals"]] == ["ds-door", "gate"]
    assert "holon" not in body and "registries" not in body
    assert all("registry" not in p and "owned" not in p for p in body["portals"])


async def test_a_list_with_a_holon_shows_the_merged_view_and_which_are_its_own(tmp_path):
    store, a, b = await _world()
    body = _app(store, tmp_path).get("/portals", params={"holon": "alpha"}).json()
    assert body["holon"] == a.holon
    assert [p["id"] for p in body["portals"]] == ["b-door", "ds-door", "gate"]
    owned = {p["id"]: p["owned"] for p in body["portals"]}
    assert owned == {"b-door": False, "ds-door": False, "gate": True}
    where = {p["id"]: p["registry"] for p in body["portals"]}
    assert where == {"b-door": b.own("reactor")[0], "ds-door": DATASET_PORTALS, "gate": a.own("reactor")[0]}
    assert [r["graph"] for r in body["registries"]] == [a.own("reactor")[0], b.own("reactor")[0], DATASET_PORTALS]
    active = _app(store, tmp_path).get("/portals", params={"holon": "alpha", "portal_status": "Suspended"})
    assert _ids(active) == []


async def test_get_resolves_in_the_holons_registry(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    inside = http.get("/portal/gate", params={"holon": "alpha"}).json()
    assert inside["to"] == DOVER and inside["owned"] is True and inside["holon"] == a.holon
    assert http.get("/portal/gate").json()["to"] == f"{EX}Nowhere"
    assert http.get("/portal/b-door").status_code == 404  # not a dataset portal
    assert http.get("/portal/b-door", params={"holon": "alpha"}).json()["owned"] is False


async def test_an_unknown_holon_is_a_404_on_every_route(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    reg = {"id": "x", "from": CALAIS, "to": DOVER, "position_property": LOCATED_IN, "holon": "nobody"}
    for resp in (
        http.get("/portals", params={"holon": "nobody"}),
        http.get("/portal/gate", params={"holon": "nobody"}),
        http.post("/portal", json=reg),
        http.post("/portal/gate/status", json={"status": "Suspended", "holon": "nobody"}),
        http.delete("/portal/gate", params={"holon": "nobody"}),
        http.post("/portal/gate/traverse", json={"traveller": ANN, "holon": "nobody"}),
    ):
        assert resp.status_code == 404 and resp.json()["detail"]["error"] == "unknown_holon"


async def test_a_restricted_holons_portals_are_refused_without_a_grant(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    store.admin = False
    http = _app(store, tmp_path)
    for resp in (
        http.get("/portals", params={"holon": "alpha"}),
        http.get("/portal/gate", params={"holon": "alpha"}),
        http.post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"}),
    ):
        assert resp.status_code == 403 and "restricted holon" in resp.json()["detail"]
    assert http.get("/portals").status_code == 200
    _grant_read(store, a.holon)
    assert http.get("/portals", params={"holon": "alpha"}).status_code == 200


# --- registering ----------------------------------------------------------------------


def _reg(pid="new", **over) -> dict:
    body = {
        "id": pid, "from": CALAIS, "to": DOVER, "position_property": LOCATED_IN,
        "lock": "has-passport", "holon": "alpha",
    }
    body.update(over)
    return body


async def test_registering_in_a_holon_writes_its_own_reactor_graph_under_a_holon_node(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/portal", json=_reg())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["holon"] == a.holon and body["graph"] == a.own("reactor")[0]
    assert body["iri"] == f"{a.holon}:portal:new"
    assert (URIRef(body["iri"]), None, None) in store.ds.graph(URIRef(a.own("reactor")[0]))
    assert (URIRef(body["iri"]), None, None) not in store.ds.graph(URIRef(DATASET_PORTALS))
    assert "new" in _ids(http.get("/portals", params={"holon": "alpha"}))
    assert "new" not in _ids(http.get("/portals"))  # not a dataset portal


async def test_registering_again_overwrites_in_place(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    http.post("/portal", json=_reg())
    http.post("/portal", json=_reg(to=f"{EX}Calais2"))
    stored = store.ds.graph(URIRef(a.own("reactor")[0]))
    nodes = {s for s in stored.subjects(URIRef("https://w3id.org/holonbridge/id"), Literal("new"))}
    assert len(nodes) == 1
    assert http.get("/portal/new", params={"holon": "alpha"}).json()["to"] == f"{EX}Calais2"


async def test_registering_over_a_hand_authored_portal_replaces_it(tmp_path):
    store, a, _b = await _world()  # "gate" is hand-authored in alpha's graph under another IRI
    http = _app(store, tmp_path)
    resp = http.post("/portal", json=_reg("gate", to=f"{EX}Replaced"))
    assert resp.status_code == 200, resp.text
    stored = store.ds.graph(URIRef(a.own("reactor")[0]))
    nodes = list(stored.subjects(URIRef("https://w3id.org/holonbridge/id"), Literal("gate")))
    assert [str(n) for n in nodes] == [f"{a.holon}:portal:gate"]
    assert http.get("/portal/gate", params={"holon": "alpha"}).json()["to"] == f"{EX}Replaced"


async def test_registering_shadows_an_inherited_portal_without_touching_it(tmp_path):
    store, a, b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/portal", json=_reg("b-door", to=f"{EX}Mine"))
    assert resp.status_code == 200 and resp.json()["graph"] == a.own("reactor")[0]
    assert http.get("/portal/b-door", params={"holon": "alpha"}).json()["owned"] is True
    assert http.get("/portal/b-door", params={"holon": "beta"}).json()["to"] == DOVER


async def test_a_holon_without_a_reactor_graph_cannot_register(tmp_path):
    store, _a, _b = await _world()
    resp = _app(store, tmp_path).post("/portal", json=_reg(holon="delta", lock=None))
    assert resp.status_code == 409 and resp.json()["detail"]["error"] == "no_registry_graph"


async def test_a_lock_the_holon_can_see_through_its_references_is_accepted(tmp_path):
    store, _a, _b = await _world()  # has-passport lives in beta's graph, which alpha references
    assert _app(store, tmp_path).post("/portal", json=_reg()).status_code == 200


async def test_a_lock_only_the_holons_registry_has_is_resolved_there_and_not_in_the_dataset(tmp_path):
    store, _a, _b = await _world()  # "beta-only" is in beta's graph alone
    http = _app(store, tmp_path)
    assert http.post("/portal", json=_reg(lock="beta-only")).status_code == 200
    assert http.post("/portal", json=_reg("ds", holon=None, lock="beta-only")).status_code == 400


async def test_a_lock_the_holon_cannot_see_is_refused(tmp_path):
    store, a, _b = await _world()  # "hidden" is in delta's graph, which alpha does not reference
    resp = _app(store, tmp_path).post("/portal", json=_reg(lock="hidden"))
    assert resp.status_code == 400, resp.text
    ids = set(store.ds.graph(URIRef(a.own("reactor")[0])).objects(None, URIRef("https://w3id.org/holonbridge/id")))
    assert Literal("new") not in ids


async def test_boundary_shapes_must_be_a_graph_in_the_holons_scope(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    outside = http.post("/portal", json=_reg(boundary_shapes=f"{EX}somewhere-else"))
    assert outside.status_code == 400 and outside.json()["detail"]["error"] == "graph_outside_holon"
    inside = http.post("/portal", json=_reg("with-shapes", boundary_shapes=a.own("scene")[0]))
    assert inside.status_code == 200, inside.text


async def test_registering_in_a_holon_needs_write_access_to_its_graph(tmp_path):
    store, a, _b = await _world()
    store.write_grant = False
    resp = _app(store, tmp_path).post("/portal", json=_reg())
    assert resp.status_code == 403 and a.own("reactor")[0] in resp.json()["detail"]
    ids = set(store.ds.graph(URIRef(a.own("reactor")[0])).objects(None, URIRef("https://w3id.org/holonbridge/id")))
    assert Literal("new") not in ids


async def test_a_dataset_registration_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/portal", json=_reg(holon=None, lock=None))
    assert resp.status_code == 200 and resp.json()["graph"] == DATASET_PORTALS
    assert "holon" not in resp.json() and resp.json()["iri"] == portal_node(CONN, "new")
    assert "new" in _ids(http.get("/portals"))


# --- status and delete ----------------------------------------------------------------


async def test_status_and_delete_act_on_a_portal_in_an_own_graph(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    changed = http.post("/portal/gate/status", json={"status": "Suspended", "holon": "alpha"})
    assert changed.status_code == 200 and changed.json()["holon"] == a.holon
    assert http.get("/portal/gate", params={"holon": "alpha"}).json()["status"] == "Suspended"
    assert http.get("/portal/gate").json()["status"] == "Active"  # the dataset's own "gate"
    gone = http.delete("/portal/gate", params={"holon": "alpha"})
    assert gone.status_code == 200
    # alpha's own "gate" is gone, so beta's (referenced) one now answers for the id
    assert http.get("/portal/gate", params={"holon": "alpha"}).json()["to"] == f"{EX}Elsewhere"


async def test_an_inherited_or_dataset_portal_is_not_the_holons_to_change(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    before = len(list(store.ds.quads()))
    for pid in ("b-door", "ds-door"):
        status_resp = http.post(f"/portal/{pid}/status", json={"status": "Suspended", "holon": "alpha"})
        assert status_resp.status_code == 409 and status_resp.json()["detail"]["error"] == "not_own_registry"
        gone = http.delete(f"/portal/{pid}", params={"holon": "alpha"})
        assert gone.status_code == 409 and gone.json()["detail"]["error"] == "not_own_registry"
    assert len(list(store.ds.quads())) == before
    assert http.get("/portal/b-door", params={"holon": "beta"}).json()["status"] == "Active"


async def test_a_dataset_status_and_delete_are_unchanged(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.post("/portal/ds-door/status", json={"status": "Suspended"}).status_code == 200
    assert http.delete("/portal/ds-door").status_code == 200
    assert _ids(http.get("/portals")) == ["gate"]


# --- crossing -------------------------------------------------------------------------


async def test_crossing_through_a_holon_moves_the_traveller_in_the_holons_graphs(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    before = len(store.ds.graph(URIRef(CONN.graph("events")))), len(store.ds.graph(URIRef(CONN.scene_graph)))
    resp = http.post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["holon"] == a.holon and {u["fluent"] for u in body["updates"]} == {LOC}
    assert _value(store, a.own("scene")[0]) == DOVER
    ledger = store.ds.graph(URIRef(a.own("fluent")[0]))
    assert len(list(ledger.subjects(URIRef(f"{HEVT}forFluent"), URIRef(LOC)))) == 2
    assert (len(store.ds.graph(URIRef(CONN.graph("events")))), len(store.ds.graph(URIRef(CONN.scene_graph)))) == before


async def test_the_crossing_checks_write_access_on_the_holons_graphs_not_the_datasets(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    store.denied_write_graphs = {CONN.graph("events"), CONN.scene_graph}  # the dataset-wide ones
    assert http.post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"}).status_code == 200
    store.ds.graph(URIRef(a.own("scene")[0])).set((URIRef(LOC), URIRef(f"{HOLON}currentValue"), URIRef(CALAIS)))
    store.denied_write_graphs = {a.own("fluent")[0]}  # alpha's ledger
    resp = http.post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code == 403 and a.own("fluent")[0] in resp.json()["detail"]


async def test_the_lock_is_the_one_in_the_holons_registry_not_the_datasets(tmp_path):
    store, a, _b = await _world()
    view = await hr.registry_view(store, CONN, "alpha", "named-query")
    merged = await load_holon_named_queries(store, CONN, view.graphs)
    assert merged.by_id("has-passport").sparql == HAS_PASSPORT  # beta's; the dataset's is ALWAYS_SHUT
    # and that is what the crossing used: the dataset's lock would have kept the door shut
    resp = _app(store, tmp_path).post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code == 200


async def test_the_lock_runs_over_the_holons_scope_and_cannot_see_outside_it(tmp_path):
    store, a, _b = await _world()
    scene = store.ds.graph(URIRef(a.own("scene")[0]))
    scene.remove((URIRef(ANN), URIRef(PASSPORT), None))
    _add(store, CONN.holons_graph, ANN, PASSPORT, Literal(True))  # outside alpha's scope
    resp = _app(store, tmp_path).post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code != 200 and resp.json()["detail"]["error"] == "locked"
    assert _value(store, a.own("scene")[0]) == CALAIS
    assert any(s["named"] == list(a.scope_graphs()) for s in store.scopes)


async def test_an_inherited_portal_can_be_crossed_through_the_inheritor(tmp_path):
    store, a, _b = await _world()
    resp = _app(store, tmp_path).post("/portal/b-door/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code == 200, resp.text
    assert _value(store, a.own("scene")[0]) == DOVER


async def test_a_holon_without_a_fluent_graph_cannot_take_a_crossing(tmp_path):
    store, _a, _b = await _world()
    gamma = await hc.resolve(store, CONN, "gamma")
    _put_portal(store, gamma.own("reactor")[0], "g-door", lock=None)
    resp = _app(store, tmp_path).post("/portal/g-door/traverse", json={"traveller": ANN, "holon": "gamma"})
    assert resp.status_code == 409 and resp.json()["detail"]["error"] == "no_graph_for_role"


async def test_a_store_that_cannot_take_dataset_parameters_is_refused(tmp_path):
    store, a, _b = await _world()
    conn = dataclasses.replace(CONN, store_kind="fluree")
    resp = _app(store, tmp_path, conn=conn).post(
        "/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"}
    )
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "holon_scope_unsupported"
    assert _value(store, a.own("scene")[0]) == CALAIS


async def test_crossing_through_a_holon_needs_write_access_to_its_graphs(tmp_path):
    store, a, _b = await _world()
    store.write_grant = False
    resp = _app(store, tmp_path).post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code == 403
    assert _value(store, a.own("scene")[0]) == CALAIS


async def test_the_position_is_read_from_the_holons_scene_not_the_datasets_holons_graph(tmp_path):
    store, a, _b = await _world()
    # a decoy position fluent for Ann in the dataset-wide graph must not make the position ambiguous
    _add(store, CONN.holons_graph, ANN, f"{EX}position", f"{EX}decoy-loc")
    _add(store, CONN.holons_graph, f"{EX}decoy-loc", f"{HOLON}fluentProperty", LOCATED_IN)
    resp = _app(store, tmp_path).post("/portal/gate/traverse", json={"traveller": ANN, "holon": "alpha"})
    assert resp.status_code == 200, resp.text


# --- MCP ------------------------------------------------------------------------------


async def test_mcp_forwards_the_holon(monkeypatch):
    from holonbridge_mcp.tools import portals as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_portals(holon="alpha")
    await tools.list_portals(portal_status="Active", holon="alpha")
    await tools.register_portal("p", CALAIS, DOVER, LOCATED_IN, holon="alpha")
    await tools.set_portal_status("p", "Suspended", holon="alpha")
    await tools.delete_portal("p", holon="alpha")
    await tools.traverse_portal("p", ANN, holon="alpha")
    assert seen[0] == ("GET", "/portals", None, {"holon": "alpha"})
    assert seen[1][3] == {"portal_status": "Active", "holon": "alpha"}
    assert seen[2][2]["holon"] == "alpha"
    assert seen[3] == ("POST", "/portal/p/status", {"status": "Suspended", "holon": "alpha"}, None)
    assert seen[4] == ("DELETE", "/portal/p", None, {"holon": "alpha"})
    assert seen[5][2]["holon"] == "alpha"


async def test_mcp_without_a_holon_sends_what_it_always_did(monkeypatch):
    from holonbridge_mcp.tools import portals as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_portals()
    await tools.list_portals(portal_status="Active")
    await tools.register_portal("p", CALAIS, DOVER, LOCATED_IN)
    await tools.set_portal_status("p", "Suspended")
    await tools.delete_portal("p")
    await tools.traverse_portal("p", ANN)
    assert seen[0] == ("GET", "/portals", None, None)
    assert seen[1] == ("GET", "/portals", None, {"portal_status": "Active"})
    assert "holon" not in seen[2][2]
    assert seen[3] == ("POST", "/portal/p/status", {"status": "Suspended"}, None)
    assert seen[4] == ("DELETE", "/portal/p", None, None)
    assert "holon" not in seen[5][2]
