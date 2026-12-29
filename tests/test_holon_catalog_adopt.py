"""Adopt a dataset's existing graphs as a catalogued holon (catalog Phase 7).

No data moves. The holon owns the graphs the dataset already has, so everything the
catalog adds (scoped queries, read gate, export, extract) works on a dataset that was
built before the catalog existed.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Literal, URIRef

from holonbridge import audit
from holonbridge import fluent as fluent_mod
from holonbridge import holon_catalog as hc
from holonbridge import holon_extract as hx
from holonbridge.acl import Animus
from holonbridge.config import Settings
from holonbridge.conn import Conn
from holonbridge.deps import get_client, require_animus, require_conn
from holonbridge.fluent import FluentGraphs, Operation, update_fluent
from holonbridge.routes import catalog as catalog_routes

from ._identity import PERSON_IRI
from ._rdfstore import RdfStore

CONN = Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")
HOLON = "https://w3id.org/holon/"
EX = "urn:ex:"
TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
GUID = "11111111-2222-4333-8444-555555555555"
PROP = f"{EX}prop:score"
FLUENT = f"{EX}fluent:score"
ENGINE = f"{EX}engine"
CUSTOM = "urn:ex:graph:custom"

SCENE, EVENTS, SHACL = CONN.graph("scene"), CONN.graph("events"), CONN.graph("shacl")
QUERIES, TRIGGERS = CONN.graph("named-queries"), CONN.graph("named-triggers")


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    hc._cache._entries.clear()

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(fluent_mod, "_evaluate_state_triggers", noop)
    yield
    hc._cache._entries.clear()


def _t(store, graph, s, p, o):
    store.ds.graph(URIRef(graph)).add((URIRef(s), URIRef(p), o if not isinstance(o, str) else URIRef(o)))


def _triples(store, graph, subject=None):
    g = store.ds.graph(URIRef(graph))
    return set(g.triples((URIRef(subject) if subject else None, None, None)))


def _legacy_dataset() -> RdfStore:
    """A dataset built before the catalog: content in the dataset-wide graphs."""
    store = RdfStore()
    store.admin = True
    _t(store, SCENE, ENGINE, TYPE, f"{EX}Engine")
    _t(store, SCENE, ENGINE, f"{EX}label", Literal("engine"))
    _t(store, SCENE, FLUENT, f"{HOLON}fluentProperty", PROP)
    _t(store, SCENE, ENGINE, f"{EX}hasLocation", FLUENT)
    _t(store, CONN.ontology_graph, PROP, f"{HOLON}fluentOperationMode", f"{HOLON}SetValueMode")
    # a legacy write finds the fluent's declaration in the holons graph, the adopted
    # path in an adopted scene graph; this dataset declares it in both
    _t(store, CONN.holons_graph, FLUENT, f"{HOLON}fluentProperty", PROP)
    return store


def _everything_but_catalog(store):
    out = set()
    for g in store.ds.graphs():
        if str(g.identifier) != CONN.catalog_graph:
            out |= {(str(g.identifier), *t) for t in g}
    return out


async def test_the_default_adoption_is_the_implicit_root_made_explicit():
    store = _legacy_dataset()
    adopted = await hc.adopt_entry(store, CONN, slug="chloe", guid=GUID)
    root = hc.implicit_root(CONN)
    assert not adopted.implicit and adopted.holon == f"urn:holon:chloe-{GUID}"
    for role in hc.LEGACY_ROLE:
        assert adopted.own(role) == root.own(role), role
    assert adopted.own("event") == adopted.own("fluent") == (EVENTS,)
    assert adopted.own("scene") == (SCENE,)
    assert (await hc.resolve(store, CONN, "chloe")).holon == adopted.holon
    assert (await hc.owner_of(store, CONN, SCENE)) == adopted.holon


async def test_no_data_moves_and_nothing_is_written_outside_the_catalog():
    store = _legacy_dataset()
    before = _everything_but_catalog(store)
    await hc.adopt_entry(store, CONN, slug="chloe")
    assert _everything_but_catalog(store) == before
    assert _triples(store, CONN.catalog_graph)


async def test_a_fluent_write_through_the_adopted_holon_equals_a_legacy_write():
    legacy, adopted_store = _legacy_dataset(), _legacy_dataset()
    await update_fluent(legacy, CONN, fluent=FLUENT, operation=Operation.SET, value=1)
    await update_fluent(legacy, CONN, fluent=FLUENT, operation=Operation.SET, value=2)

    adopted = await hc.adopt_entry(adopted_store, CONN, slug="chloe")
    g = FluentGraphs.for_holon(CONN, adopted)
    await update_fluent(adopted_store, CONN, fluent=FLUENT, operation=Operation.SET, value=1, graphs=g)
    res = await update_fluent(adopted_store, CONN, fluent=FLUENT, operation=Operation.SET, value=2, graphs=g)
    assert res.superseded and res.old_value.lexical == "1"

    def shape(store):  # assertion IRIs and times differ run to run; compare the structure
        return {
            (graph, str(p))
            for graph, _s, p, _o in _everything_but_catalog(store)
        }

    assert shape(legacy) == shape(adopted_store)


async def test_a_fluent_declared_only_in_the_holons_graph_is_not_writable_through_the_adopted_holon():
    """Known limit. The legacy path reads a fluent's declaration from the dataset holons
    graph, a system graph no holon may own, so adopting does not bring it into scope.
    The declaration has to be copied into an adopted scene graph first."""
    store = _legacy_dataset()
    store.ds.graph(URIRef(SCENE)).remove((URIRef(FLUENT), URIRef(f"{HOLON}fluentProperty"), URIRef(PROP)))
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1)  # legacy still works
    adopted = await hc.adopt_entry(store, CONN, slug="chloe")
    with pytest.raises(fluent_mod.FluentError, match="fluentOperationMode"):
        await update_fluent(
            store, CONN, fluent=FLUENT, operation=Operation.SET, value=2,
            graphs=FluentGraphs.for_holon(CONN, adopted),
        )
    _t(store, SCENE, FLUENT, f"{HOLON}fluentProperty", PROP)  # the workaround
    res = await update_fluent(
        store, CONN, fluent=FLUENT, operation=Operation.SET, value=2,
        graphs=FluentGraphs.for_holon(CONN, adopted),
    )
    assert res.new_value.lexical == "2"


async def test_roles_limit_what_is_adopted_and_scene_is_required():
    store = _legacy_dataset()
    only = await hc.adopt_entry(store, CONN, slug="small", roles=["scene", "shape"])
    assert {g.role for g in only.graphs} == {"scene", "shape"}
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="noscene", roles=["event"])
    assert err.value.code == "scene_required"
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="odd", roles=["scene", "bogus"])
    assert err.value.code == "bad_role"


async def test_there_is_no_dataset_evidence_graph_to_adopt_but_one_can_be_named():
    store = _legacy_dataset()
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="odd", roles=["scene", "evidence"])
    assert err.value.code == "no_dataset_graph" and "name one in graphs" in str(err.value)
    adopted = await hc.adopt_entry(store, CONN, slug="fine", graphs={"evidence": [CUSTOM]})
    assert adopted.own("evidence") == (CUSTOM,) and CUSTOM not in adopted.default_graphs()


async def test_graphs_replace_a_role_and_can_add_one():
    store = _legacy_dataset()
    entry = await hc.adopt_entry(
        store, CONN, slug="mixed", roles=["scene", "event"], graphs={"scene": [CUSTOM], "shape": [SHACL]}
    )
    assert entry.own("scene") == (CUSTOM,)  # replaced, not appended to the dataset's own
    assert entry.own("event") == (EVENTS,)
    assert entry.own("shape") == (SHACL,)
    several = await hc.adopt_entry(
        store, CONN, slug="many", graphs={"scene": ["urn:ex:g:b", "urn:ex:g:a", "urn:ex:g:b"]}, roles=["scene"]
    )
    assert several.own("scene") == ("urn:ex:g:b", "urn:ex:g:a")  # order given, duplicates dropped


@pytest.mark.parametrize(
    "graph",
    [
        pytest.param(lambda: CONN.catalog_graph, id="catalog"),
        pytest.param(lambda: CONN.holons_graph, id="holons"),
        pytest.param(lambda: CONN.ontology_graph, id="ontology"),
        pytest.param(lambda: CONN.taxonomy_graph, id="taxonomy"),
        pytest.param(lambda: CONN.graph("named-rules"), id="rules-registry"),
        pytest.param(lambda: audit.audit_graph(CONN.holons_graph), id="audit"),
        pytest.param(lambda: audit.config_graph(CONN.holons_graph), id="audit-config"),
    ],
)
async def test_bridge_system_graphs_cannot_be_adopted(graph):
    store = _legacy_dataset()
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="bad", graphs={"scene": [graph()]})
    assert err.value.code == "system_graph" and err.value.status == 400
    assert await hc.resolve(store, CONN, "bad") is None


@pytest.mark.parametrize("graph", ["urn:ex:bad graph", "urn:ex:x>; DROP ALL", "nocolon", ""])
async def test_unsafe_graph_iris_are_refused(graph):
    store = _legacy_dataset()
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="bad", graphs={"scene": [graph]})
    assert err.value.code == "bad_iri"
    assert not store.updates


async def test_a_graph_another_holon_owns_is_refused_and_named():
    store = _legacy_dataset()
    first = await hc.adopt_entry(store, CONN, slug="chloe")
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="again")
    assert err.value.code == "graph_owned" and err.value.status == 409
    assert first.holon in str(err.value) and SCENE in str(err.value)
    made = await hc.create_entry(store, CONN, slug="car")
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="thief", graphs={"scene": [made.own("scene")[0]]}, roles=["scene"])
    assert err.value.code == "graph_owned"
    assert await hc.resolve(store, CONN, "again") is None


async def test_slug_taken_and_bad_slug():
    store = _legacy_dataset()
    await hc.adopt_entry(store, CONN, slug="chloe", roles=["scene"])
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="chloe", graphs={"scene": [CUSTOM]}, roles=["scene"])
    assert err.value.code == "slug_taken"
    with pytest.raises(hc.CatalogError) as err:
        await hc.adopt_entry(store, CONN, slug="Bad Slug")
    assert err.value.code == "bad_slug"


async def test_a_restricted_adoption_gates_the_adopted_graphs():
    store = _legacy_dataset()
    entry = await hc.adopt_entry(store, CONN, slug="chloe", restricted=True)
    assert entry.restricted
    assert not (await hc.adopt_entry(store, CONN, slug="open", graphs={"scene": [CUSTOM]}, roles=["scene"])).restricted


async def test_adoption_is_one_update_and_a_failed_update_leaves_no_trace():
    store = _legacy_dataset()
    await hc.adopt_entry(store, CONN, slug="chloe")
    assert len(store.updates) == 1
    fresh = _legacy_dataset()

    async def boom(conn, update):
        raise RuntimeError("store refused")

    fresh.update = boom
    with pytest.raises(RuntimeError):
        await hc.adopt_entry(fresh, CONN, slug="chloe")
    hc.invalidate(CONN)
    assert await hc.resolve(fresh, CONN, "chloe") is None


async def test_the_read_scope_of_an_adopted_dataset_is_its_own_graphs_plus_the_reference_defaults():
    store = _legacy_dataset()
    adopted = await hc.adopt_entry(store, CONN, slug="chloe")
    scope = set(adopted.scope_graphs())
    assert {SCENE, EVENTS, SHACL, QUERIES, TRIGGERS} <= scope


async def test_a_subordinate_holon_can_be_extracted_from_an_adopted_dataset():
    store = _legacy_dataset()
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1)
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=2)
    ledger = {t for t in _triples(store, EVENTS)}
    assert ledger
    adopted = await hc.adopt_entry(store, CONN, slug="chloe")
    done = await hx.extract(store, CONN, "chloe", slug="engine-bay", subjects=[ENGINE, FLUENT])
    assert not _triples(store, SCENE, ENGINE) and not _triples(store, SCENE, FLUENT)
    assert _triples(store, done.holon.own("scene")[0], ENGINE)
    assert done.ledger_entries == 2
    assert _triples(store, done.holon.own("fluent")[0]) == ledger
    assert not _triples(store, EVENTS)
    assert (URIRef(done.holon.holon), URIRef(f"{HOLON}isPartOf"), URIRef(adopted.holon)) in _triples(store, SCENE)


# --- route and MCP -------------------------------------------------------------------


def _client(store):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(catalog_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON_IRI, real_person=PERSON_IRI)

    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    return TestClient(app)


async def test_the_route_adopts_for_an_administrator():
    store = _legacy_dataset()
    resp = _client(store).post("/catalog/adopt", json={"slug": "chloe", "label": "Chloe"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["slug"] == "chloe" and body["label"] == "Chloe" and body["implicit"] is False
    assert SCENE in [e["graph"] for e in body["read_scope"]["scene"]]


async def test_the_route_is_administrators_only_and_writes_nothing_otherwise():
    store = _legacy_dataset()
    store.admin = False
    resp = _client(store).post("/catalog/adopt", json={"slug": "chloe"})
    assert resp.status_code == 403
    assert not store.updates


async def test_the_route_carries_the_codes_of_refusals():
    store = _legacy_dataset()
    http = _client(store)
    assert http.post("/catalog/adopt", json={"slug": "chloe"}).status_code == 201
    again = http.post("/catalog/adopt", json={"slug": "other"})
    assert again.status_code == 409 and again.json()["detail"]["error"] == "graph_owned"
    system = http.post("/catalog/adopt", json={"slug": "sys", "graphs": {"scene": [CONN.ontology_graph]}})
    assert system.status_code == 400 and system.json()["detail"]["error"] == "system_graph"
    assert http.post("/catalog/adopt", json={"slug": "x", "roles": ["event"]}).status_code == 400
    assert http.post("/catalog/adopt", json={}).status_code == 422


async def test_mcp_forwards_the_adopt_request(monkeypatch):
    from holonbridge_mcp.tools import catalog as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, **kw):
        seen.append((method, path, json_body))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.adopt_catalog_holon("chloe")
    await tools.adopt_catalog_holon(
        "chloe", label="C", roles=["scene"], graphs={"scene": [CUSTOM]}, restricted=True
    )
    assert seen[0] == ("POST", "/catalog/adopt", {"slug": "chloe"})
    assert seen[1][2] == {
        "slug": "chloe", "label": "C", "roles": ["scene"], "graphs": {"scene": [CUSTOM]}, "restricted": True,
    }
