"""Extract a subordinate holon from a catalogued one (catalog Phase 8).

Real ``update_fluent`` for the ledger, real ``extract`` and real SPARQL against rdflib
with the default graph not a union.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Literal, URIRef
from rdflib.namespace import XSD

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
HEVT = "https://w3id.org/holon/event/"
EX = "urn:ex:"
GUID = "11111111-2222-4333-8444-555555555555"
IS_PART_OF = f"{HOLON}isPartOf"
TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
SHARED = "urn:ex:shared-ontology"
PROP = f"{EX}prop:score"
FLUENT = f"{EX}fluent:score"
ENGINE, WHEEL, FUEL = f"{EX}engine", f"{EX}wheel", f"{EX}fuel"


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


async def _world(*, restricted=False):
    store = RdfStore()
    store.admin = True
    car = await hc.create_entry(store, CONN, slug="car", guid=GUID, restricted=restricted)
    await hc.add_reference(store, CONN, car.holon, SHARED, "ontology")
    scene = car.own("scene")[0]
    _t(store, scene, ENGINE, TYPE, f"{EX}Engine")
    _t(store, scene, ENGINE, f"{EX}label", Literal("engine"))
    _t(store, scene, WHEEL, TYPE, f"{EX}Wheel")
    _t(store, scene, car.holon, f"{EX}hasPart", ENGINE)  # about the parent: must stay
    _t(store, scene, FLUENT, f"{HOLON}fluentProperty", PROP)
    _t(store, scene, ENGINE, f"{EX}hasLocation", FLUENT)
    _t(store, CONN.ontology_graph, PROP, f"{HOLON}fluentOperationMode", f"{HOLON}SetValueMode")
    car = await hc.resolve(store, CONN, car.holon)
    return store, car


async def _two_transitions(store, car):
    g = FluentGraphs.for_holon(CONN, car)
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1, graphs=g)
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=2, graphs=g)
    return g


async def test_the_subjects_move_with_their_iris_and_the_rest_stays():
    store, car = await _world()
    before_engine = _triples(store, car.own("scene")[0], ENGINE)
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    new_scene = done.holon.own("scene")[0]
    assert before_engine <= _triples(store, new_scene, ENGINE)
    assert not _triples(store, car.own("scene")[0], ENGINE)
    assert _triples(store, car.own("scene")[0], WHEEL)  # not named, not moved
    assert (URIRef(car.holon), URIRef(f"{EX}hasPart"), URIRef(ENGINE)) in _triples(store, car.own("scene")[0])
    assert done.scene_triples == len(before_engine) and done.ledger_entries == 0


async def test_the_new_holon_is_catalogued_and_linked_both_ways():
    store, car = await _world()
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE], label="Engine bay")
    c = done.holon
    assert c.slug == "engine-bay" and c.label == "Engine bay" and c.holon != car.holon
    assert (URIRef(c.holon), URIRef(IS_PART_OF), URIRef(car.holon)) in _triples(store, car.own("scene")[0])
    scene = _triples(store, c.own("scene")[0])
    assert (URIRef(c.holon), URIRef(IS_PART_OF), URIRef(car.holon)) in scene
    assert (URIRef(ENGINE), URIRef(IS_PART_OF), URIRef(c.holon)) in scene
    assert (await hc.resolve(store, CONN, "engine-bay")).holon == c.holon


async def test_the_new_holon_inherits_references_and_the_restriction():
    store, car = await _world(restricted=True)
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    assert done.holon.restricted
    assert [(r.graph, r.role) for r in done.holon.references] == [(SHARED, "ontology")]
    bare = await hx.extract(store, CONN, "car", slug="wheel-set", subjects=[WHEEL], inherit_references=False)
    assert bare.holon.references == () and bare.holon.restricted  # restriction is not optional


async def test_an_open_parent_gives_an_open_child():
    store, car = await _world()
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    assert not done.holon.restricted


async def test_a_fluents_ledger_entries_move_with_it():
    store, car = await _world()
    g = await _two_transitions(store, car)
    ledger_before = _triples(store, g.ledger)
    assert ledger_before
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE, FLUENT])
    new_ledger = done.holon.own("fluent")[0]
    assert done.ledger_entries == 2
    assert _triples(store, new_ledger) == ledger_before
    assert not _triples(store, g.ledger)
    new_scene = done.holon.own("scene")[0]
    assert _triples(store, new_scene, FLUENT)  # currentValue and currentAssertion went too


async def test_a_moved_fluent_can_be_updated_in_its_new_home():
    store, car = await _world()
    await _two_transitions(store, car)
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE, FLUENT])
    g = FluentGraphs.for_holon(CONN, done.holon)
    result = await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=3, graphs=g)
    assert result.superseded  # the chain carried over intact
    assert result.old_value.lexical == "2"
    assert not _triples(store, car.own("fluent")[0])


async def test_ledger_entries_with_no_fluent_graph_to_go_to_refuse_the_move():
    store, car = await _world()
    await _two_transitions(store, car)
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[FLUENT], roles=("scene", "event"))
    assert err.value.code == "no_graph_for_role" and err.value.status == 409
    assert _triples(store, car.own("scene")[0], FLUENT)  # nothing moved
    assert await hc.resolve(store, CONN, "engine-bay") is None


async def test_a_blank_node_object_refuses_and_changes_nothing():
    store, car = await _world()
    scene = store.ds.graph(URIRef(car.own("scene")[0]))
    from rdflib import BNode

    scene.add((URIRef(ENGINE), URIRef(f"{EX}spec"), BNode()))
    before = _triples(store, car.own("scene")[0])
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    assert err.value.code == "blank_node_objects" and err.value.status == 409
    assert len(_triples(store, car.own("scene")[0])) == len(before)
    assert await hc.resolve(store, CONN, "engine-bay") is None


async def test_a_subject_the_parent_does_not_describe_is_not_found():
    store, car = await _world()
    # described only in a graph the parent references, not one it owns
    _t(store, SHARED, FUEL, TYPE, f"{EX}Fuel")
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE, FUEL, f"{EX}nothing"])
    assert err.value.code == "subject_not_found" and err.value.status == 404
    assert FUEL in str(err.value) and ENGINE not in str(err.value)
    assert await hc.resolve(store, CONN, "engine-bay") is None
    assert _triples(store, car.own("scene")[0], ENGINE)


@pytest.mark.parametrize(
    "subjects, code",
    [
        ([], "no_subjects"),
        (["urn:ex:bad iri"], "bad_iri"),
        (["urn:ex:x>; DROP ALL"], "bad_iri"),
    ],
)
async def test_bad_subjects_are_refused(subjects, code):
    store, car = await _world()
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "car", slug="engine-bay", subjects=subjects)
    assert err.value.code == code


async def test_a_holon_cannot_be_extracted_as_a_subject():
    store, car = await _world()
    other = await hc.create_entry(store, CONN, slug="other")
    for subject in (car.holon, other.holon):
        with pytest.raises(hc.CatalogError) as err:
            await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[subject])
        assert err.value.code == "subject_is_a_holon"


async def test_too_many_subjects_are_refused():
    store, car = await _world()
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "car", slug="x", subjects=[f"{EX}s{n}" for n in range(hx.MAX_SUBJECTS + 1)])
    assert err.value.code == "too_many_subjects"


async def test_an_unknown_parent_and_a_taken_slug():
    store, car = await _world()
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "nope", slug="engine-bay", subjects=[ENGINE])
    assert err.value.status == 404
    await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    with pytest.raises(hc.CatalogError) as err:
        await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[WHEEL])
    assert err.value.code == "slug_taken" and err.value.status == 409


async def test_a_child_can_be_extracted_from_in_turn():
    store, car = await _world()
    first = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    second = await hx.extract(store, CONN, "engine-bay", slug="engine-block", subjects=[ENGINE])
    assert _triples(store, second.holon.own("scene")[0], ENGINE)
    assert not _triples(store, first.holon.own("scene")[0], ENGINE)
    assert (URIRef(second.holon.holon), URIRef(IS_PART_OF), URIRef(first.holon.holon)) in _triples(
        store, first.holon.own("scene")[0]
    )


async def test_get_holon_lists_the_parts_and_the_parent_lists_the_child():
    from holonbridge.holon import get_holon
    from holonbridge.persona_scope import resolve_scope_graphs

    store, car = await _world()
    done = await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE, WHEEL])
    child = await hc.resolve(store, CONN, "engine-bay")
    parent = await hc.resolve(store, CONN, "car")

    def book(entry):
        scope = resolve_scope_graphs(CONN, person_id=None, persona=None, holon=entry)
        return get_holon(store, CONN, holon_iri=entry.holon, scope=scope, holon_graphs=entry)

    child_book = await book(child)
    assert child_book.frontmatter["projection"]["parents"] == 1  # the car
    assert child_book.frontmatter["projection"]["children"] == 2  # the engine and the wheel
    assert f"`{ENGINE}`" in child_book.body and f"`{WHEEL}`" in child_book.body
    parent_book = await book(parent)
    assert parent_book.frontmatter["projection"]["children"] == 1  # the new holon
    assert f"`{done.holon.holon}`" in parent_book.body


async def test_a_failed_update_leaves_the_catalog_as_it_was():
    store, car = await _world()
    real = store.update

    async def boom(conn, update):
        raise RuntimeError("store refused")

    store.update = boom
    with pytest.raises(RuntimeError):
        await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE])
    store.update = real
    hc.invalidate(CONN)
    assert await hc.resolve(store, CONN, "engine-bay") is None
    assert _triples(store, car.own("scene")[0], ENGINE)


async def test_the_move_is_one_update_request():
    store, car = await _world()
    await _two_transitions(store, car)
    store.updates.clear()
    await hx.extract(store, CONN, "car", slug="engine-bay", subjects=[ENGINE, FLUENT])
    assert len(store.updates) == 1  # entry, scene move, ledger move and links together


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


async def test_the_route_extracts_for_an_administrator_and_reports_what_moved():
    store, car = await _world()
    resp = _client(store).post(
        "/catalog/holon/car/extract", json={"slug": "engine-bay", "subjects": [ENGINE]}
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["parent"] == car.holon and body["moved"]["scene_triples"] == 3
    assert body["entry"]["slug"] == "engine-bay" and body["entry"]["read_scope"]["scene"]
    assert body["left_behind"] == [f"{body['holon']} holon:isPartOf {car.holon}"]


async def test_the_route_is_administrators_only():
    store, car = await _world()
    store.admin = False
    resp = _client(store).post("/catalog/holon/car/extract", json={"slug": "engine-bay", "subjects": [ENGINE]})
    assert resp.status_code == 403
    assert _triples(store, car.own("scene")[0], ENGINE)


async def test_the_route_carries_the_codes_of_refusals():
    store, car = await _world()
    http = _client(store)
    assert http.post("/catalog/holon/car/extract", json={"slug": "x", "subjects": [f"{EX}nothing"]}).status_code == 404
    assert http.post("/catalog/holon/nope/extract", json={"slug": "x", "subjects": [ENGINE]}).status_code == 404
    assert http.post("/catalog/holon/car/extract", json={"slug": "x", "subjects": []}).status_code == 422
    resp = http.post("/catalog/holon/car/extract", json={"slug": "Bad Slug", "subjects": [ENGINE]})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "bad_slug"


async def test_mcp_forwards_the_extract_request(monkeypatch):
    from holonbridge_mcp.tools import catalog as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, **kw):
        seen.append((method, path, json_body))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.extract_catalog_holon("car", "engine-bay", [ENGINE])
    await tools.extract_catalog_holon("car", "engine-bay", [ENGINE], label="E", roles=["scene"], inherit_references=False)
    assert seen[0] == ("POST", "/catalog/holon/car/extract", {"slug": "engine-bay", "subjects": [ENGINE], "inherit_references": True})
    assert seen[1][2] == {"slug": "engine-bay", "subjects": [ENGINE], "inherit_references": False, "label": "E", "roles": ["scene"]}
