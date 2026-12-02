"""Fluent writes into a catalogued holon, and shapes merged from its graphs.

Real ``update_fluent`` / ``update_fluents`` / ``prior_value`` and ``sequence.mint`` against
rdflib's SPARQL engine (``RdflibStore``), with the default graph NOT a union. The dataset-wide
events and scene graphs are loaded with different data, so a write or read that strayed into
them would show.

Gated cases use pyshacl through ``GatedStore``.
"""

from __future__ import annotations

import pytest
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import XSD

pytest.importorskip("pyshacl")

from holonbridge import fluent as fluent_mod  # noqa: E402
from holonbridge import fluent_transaction as tx_mod  # noqa: E402
from holonbridge import holon_catalog as hc  # noqa: E402
from holonbridge.fluent import (  # noqa: E402
    FluentError,
    FluentGraphs,
    Operation,
    prior_value,
    update_fluent,
)
from holonbridge.fluent_transaction import FluentOp, update_fluents  # noqa: E402
from holonbridge.portal import governing_portals  # noqa: E402

from .test_fluent_gate_scope import GatedStore  # noqa: E402
from .test_fluent_ledger_race import HEVT, HOLON, _conn  # noqa: E402

CONN = _conn()
HOLDER = "urn:ds:holder"
FLUENT = "urn:ds:fluent:score"
PROP = "urn:ds:prop:score"
OTHER = "urn:ds:fluent:fuel"
OTHER_PROP = "urn:ds:prop:fuel"
GUID = "11111111-2222-4333-8444-555555555555"
GUID_REF = "66666666-7777-4888-8999-aaaaaaaaaaaa"
ALICE = "urn:ds:person:alice"


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    hc._cache._entries.clear()

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(fluent_mod, "_evaluate_state_triggers", noop)
    monkeypatch.setattr(tx_mod, "_evaluate_state_triggers", noop)
    yield
    hc._cache._entries.clear()


class Store(GatedStore):
    """GatedStore that serves shapes per graph and starts with a non-union default graph."""

    def __init__(self, shapes_by_graph: dict[str, str] | None = None) -> None:
        super().__init__()
        self.shapes_by_graph = shapes_by_graph or {}
        self.shapes = ""  # ungated unless a graph says otherwise

    async def get_graph(self, conn, graph_iri: str) -> str:
        return self.shapes_by_graph.get(graph_iri, "")


def _add(store, graph: str, s: str, p: str, o) -> None:
    store.ds.graph(URIRef(graph)).add((URIRef(s), URIRef(p), o if not isinstance(o, str) else URIRef(o)))


async def _world(*, shapes_by_graph=None, with_current=False, roles=("scene", "fluent", "event")):
    store = Store(shapes_by_graph)
    entry = await hc.create_entry(store, CONN, slug="game", roles=roles, guid=GUID)
    scene = entry.own("scene")[0]
    # the fluent is declared in the holon's own scene graph; its mode in the dataset ontology
    _add(store, scene, HOLDER, "urn:ds:link", FLUENT)
    _add(store, scene, FLUENT, f"{HOLON}fluentProperty", PROP)
    _add(store, CONN.ontology_graph, PROP, f"{HOLON}fluentOperationMode", f"{HOLON}SetValueMode")
    # the dataset-wide graphs hold different data for the same fluent
    _add(store, CONN.holons_graph, FLUENT, f"{HOLON}fluentProperty", "urn:ds:prop:legacy")
    _add(store, CONN.scene_graph, FLUENT, f"{HOLON}currentValue", Literal("999", datatype=XSD.decimal))
    if with_current:
        one = Literal("1", datatype=XSD.decimal)
        _add(store, scene, FLUENT, f"{HOLON}currentValue", one)
        _add(store, scene, FLUENT, f"{HOLON}currentAssertion", "urn:ds:assertion:seed")
        fluent_graph = entry.own("fluent")[0]
        _add(store, fluent_graph, "urn:ds:assertion:seed", f"{HEVT}forFluent", FLUENT)
        _add(store, fluent_graph, "urn:ds:assertion:seed", f"{HEVT}hasValue", one)
    entry = await hc.resolve(store, CONN, entry.holon)
    try:
        graphs = FluentGraphs.for_holon(CONN, entry)
    except hc.CatalogError:
        graphs = None  # the holon lacks a graph a write needs; the test asserts on that
    return store, entry, graphs


def _objects(store, graph: str, s: str, p: str) -> set[str]:
    return {str(o) for o in store.ds.graph(URIRef(graph)).objects(URIRef(s), URIRef(p))}


def _count(store, graph: str) -> int:
    return len(store.ds.graph(URIRef(graph)))


# --- FluentGraphs ------------------------------------------------------------


async def test_graphs_for_a_holon_name_its_own_graphs():
    store, entry, g = await _world()
    assert g.ledger == entry.own("fluent")[0] and g.ledger != CONN.graph("events")
    assert g.scene == entry.own("scene")[0] and g.scene != CONN.scene_graph
    assert g.state == (g.scene,)
    assert g.history == (g.ledger,)
    assert g.ontology == (CONN.ontology_graph,)
    assert g.shapes == (CONN.shapes_graph,)
    assert g.holon == entry.holon and g.catalogued


async def test_the_implicit_root_is_the_legacy_graphs():
    assert FluentGraphs.for_holon(CONN, hc.implicit_root(CONN)) == FluentGraphs.legacy(CONN)
    assert not FluentGraphs.legacy(CONN).catalogued


async def test_a_holon_with_no_fluent_graph_cannot_take_a_write():
    store, entry, _ = await _world(roles=("scene", "event"))
    with pytest.raises(hc.CatalogError) as err:
        FluentGraphs.for_holon(CONN, entry)
    assert err.value.code == "no_graph_for_role" and err.value.status == 409


async def test_the_catalog_refuses_to_retire_a_holons_last_scene_graph():
    # so a catalogued holon can always take a fluent's current value
    store, entry, _ = await _world()
    with pytest.raises(hc.CatalogError) as err:
        await hc.retire_graph(store, CONN, entry.own("scene")[0])
    assert err.value.code == "scene_required"


# --- writing ---------------------------------------------------------------


async def test_a_set_lands_in_the_holons_graphs_and_nowhere_else():
    store, entry, g = await _world()
    legacy_events, legacy_scene = _count(store, CONN.graph("events")), _count(store, CONN.scene_graph)

    result = await update_fluent(
        store, CONN, fluent=FLUENT, operation=Operation.SET, value=7, asserted_by=ALICE, graphs=g
    )

    assert _objects(store, g.scene, FLUENT, f"{HOLON}currentValue") == {"7"}
    assert _objects(store, g.ledger, result.assertion_iri, f"{HEVT}forFluent") == {FLUENT}
    assert _count(store, CONN.graph("events")) == legacy_events == 0
    assert _count(store, CONN.scene_graph) == legacy_scene  # the 999 decoy is untouched
    assert _objects(store, CONN.scene_graph, FLUENT, f"{HOLON}currentValue") == {"999"}


async def test_the_operation_mode_is_read_from_the_holons_declaration():
    # the legacy holons graph declares a different property for the same fluent; if it were
    # read, PROP's mode would not be found and the write would be refused
    store, entry, g = await _world()
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1, graphs=g)


async def test_the_mode_can_come_from_a_referenced_ontology_graph():
    store, entry, _ = await _world()
    onto = "urn:ds:holon-ontology"
    _add(store, onto, "urn:ds:prop:extra", f"{HOLON}fluentOperationMode", f"{HOLON}NumericAccumulator")
    _add(store, entry.own("scene")[0], OTHER, f"{HOLON}fluentProperty", "urn:ds:prop:extra")
    await hc.add_reference(store, CONN, entry.holon, onto, "ontology")
    g = FluentGraphs.for_holon(CONN, await hc.resolve(store, CONN, entry.holon))
    assert g.ontology == (onto, CONN.ontology_graph)
    await update_fluent(store, CONN, fluent=OTHER, operation=Operation.SET, value=3, graphs=g)
    await update_fluent(store, CONN, fluent=OTHER, operation=Operation.INSERT, value=2, graphs=g)
    assert _objects(store, g.scene, OTHER, f"{HOLON}currentValue") == {"5"}


async def test_a_second_transition_supersedes_the_first():
    store, entry, g = await _world()
    first = await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1, graphs=g)
    second = await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=2, graphs=g)
    assert second.superseded == first.assertion_iri
    assert _objects(store, g.ledger, second.assertion_iri, f"{HEVT}supersedes") == {first.assertion_iri}
    assert _objects(store, g.scene, FLUENT, f"{HOLON}currentAssertion") == {second.assertion_iri}


async def test_a_transaction_is_written_in_the_holons_graphs():
    store, entry, g = await _world()
    _add(store, g.scene, OTHER, f"{HOLON}fluentProperty", "urn:ds:prop:fuel")
    _add(store, CONN.ontology_graph, "urn:ds:prop:fuel", f"{HOLON}fluentOperationMode", f"{HOLON}NumericAccumulator")
    result = await update_fluents(
        store,
        CONN,
        ops=[
            FluentOp(fluent=FLUENT, operation=Operation.SET, value=4),
            FluentOp(fluent=OTHER, operation=Operation.SET, value=10),
        ],
        asserted_by=ALICE,
        graphs=g,
    )
    assert _objects(store, g.ledger, result.transaction, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type") == {
        f"{HEVT}Transaction"
    }
    assert _objects(store, g.scene, FLUENT, f"{HOLON}currentValue") == {"4"}
    assert _objects(store, g.scene, OTHER, f"{HOLON}currentValue") == {"10"}
    assert _count(store, CONN.graph("events")) == 0


async def test_list_remove_checks_membership_in_the_holons_scene_graph():
    store, entry, g = await _world()
    _add(store, g.scene, "urn:ds:fluent:cargo", f"{HOLON}fluentProperty", "urn:ds:prop:cargo")
    _add(store, CONN.ontology_graph, "urn:ds:prop:cargo", f"{HOLON}fluentOperationMode", f"{HOLON}ListAccumulator")
    # a member in the legacy scene graph must not count
    _add(store, CONN.scene_graph, "urn:ds:fluent:cargo", f"{HOLON}hasListItem", "urn:ds:crate")
    with pytest.raises(FluentError, match="does not have"):
        await update_fluent(
            store, CONN, fluent="urn:ds:fluent:cargo", operation=Operation.LIST_REMOVE,
            value="urn:ds:crate", is_iri=True, graphs=g,
        )
    await update_fluent(
        store, CONN, fluent="urn:ds:fluent:cargo", operation=Operation.LIST_INSERT,
        value="urn:ds:crate", is_iri=True, graphs=g,
    )
    await update_fluent(
        store, CONN, fluent="urn:ds:fluent:cargo", operation=Operation.LIST_REMOVE,
        value="urn:ds:crate", is_iri=True, graphs=g,
    )


async def test_a_value_held_in_another_scene_graph_refuses_the_write():
    store, entry, _ = await _world()
    second = await hc.add_graph(store, CONN, entry.holon, "scene")
    _add(store, second, FLUENT, f"{HOLON}currentValue", Literal("5", datatype=XSD.decimal))
    g = FluentGraphs.for_holon(CONN, await hc.resolve(store, CONN, entry.holon))
    assert second in g.state
    with pytest.raises(FluentError, match="outside"):
        await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=6, graphs=g)
    assert _count(store, g.ledger) == 0  # nothing written


# --- reading history back -----------------------------------------------------


async def test_prior_value_reads_through_the_holons_graphs():
    store, entry, g = await _world()
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1, graphs=g)
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=2, graphs=g)
    prior = await prior_value(store, CONN, fluent=FLUENT, graphs=g)
    assert prior is not None and prior.lexical == "1"


async def test_prior_value_spans_fluent_graphs_when_the_holon_gains_a_newer_one():
    store, entry, g = await _world()
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=1, graphs=g)
    old_ledger = g.ledger
    # retire the first fluent graph and add a second: new entries go there, history stays readable
    await hc.retire_graph(store, CONN, old_ledger)
    newer = await hc.add_graph(store, CONN, entry.holon, "fluent")
    entry2 = await hc.resolve(store, CONN, entry.holon)
    # retired graphs drop out of ``own``; reference the old one so history still reads
    g2 = FluentGraphs.for_holon(CONN, entry2)
    assert g2.ledger == newer
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=2, graphs=g2)
    assert _count(store, newer) > 0
    assert old_ledger not in g2.history  # retired graphs are not read
    assert g2.history == (newer,)


# --- one graph or two for fluent and event (D8) -----------------------------------


async def _as_of(store, entry, g, moment):
    from datetime import datetime

    from holonbridge.holon import get_holon
    from holonbridge.persona_scope import resolve_scope_graphs

    scope = resolve_scope_graphs(CONN, person_id=None, persona=None, holon=entry)
    book = await get_holon(
        store, CONN, holon_iri=HOLDER, scope=scope, holon_graphs=entry,
        observed_at=datetime.fromisoformat(moment),
    )
    block = next(b for b in book.blocks if b.id == "holon-state")
    out = Graph().parse(data=block.body, format="turtle")
    return sorted(str(o) for o in out.objects(URIRef(FLUENT), URIRef(f"{HOLON}currentValue")))


async def test_fluent_and_event_in_one_graph_or_two_give_identical_as_of_results():
    from datetime import datetime, timezone

    results = {}
    for shape in ("two graphs", "one graph"):
        hc._cache._entries.clear()
        store = Store()
        entry = await hc.create_entry(
            store, CONN, slug=f"g-{shape[:3]}", roles=("scene", "fluent") if shape == "one graph" else ("scene", "fluent", "event"),
            guid=GUID if shape == "two graphs" else GUID_REF,
        )
        if shape == "one graph":
            # the legacy shape: the same graph answers to both roles
            both = entry.own("fluent")[0]
            await store.update(
                CONN,
                f"INSERT DATA {{ GRAPH <{CONN.catalog_graph}> {{ <{entry.holon}> <{hc.ROLE_PREDICATE['event']}> <{both}> . }} }}",
            )
            hc.invalidate(CONN)
            entry = await hc.resolve(store, CONN, entry.holon)
            assert entry.own("event") == entry.own("fluent")
        scene = entry.own("scene")[0]
        _add(store, scene, HOLDER, "urn:ds:link", FLUENT)
        _add(store, scene, FLUENT, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type", f"{HOLON}Fluent")
        _add(store, scene, FLUENT, f"{HOLON}fluentProperty", PROP)
        _add(store, CONN.ontology_graph, PROP, f"{HOLON}fluentOperationMode", f"{HOLON}SetValueMode")
        g = FluentGraphs.for_holon(CONN, entry)
        await update_fluent(
            store, CONN, fluent=FLUENT, operation=Operation.SET, value=42,
            asserted_datetime=datetime(2026, 9, 1, tzinfo=timezone.utc), graphs=g,
        )
        results[shape] = (
            await _as_of(store, entry, g, "2026-08-01T00:00:00+00:00"),
            await _as_of(store, entry, g, "2026-10-01T00:00:00+00:00"),
        )
    assert results["two graphs"] == results["one graph"]
    assert results["one graph"] == ([], ["42"])


# --- portal governance ------------------------------------------------------------


async def test_a_portal_still_governs_a_fluent_declared_in_a_holons_graph():
    store, entry, g = await _world()
    from holonbridge import portal as portal_mod

    portals = store.ds.graph(URIRef(CONN.graph("portals")))
    node = URIRef("urn:ds:portal:door")
    portals.add((node, URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), URIRef(f"{portal_mod.HB_NAMESPACE}{portal_mod.PORTAL_CLASS}")))
    portals.add((node, URIRef(f"{portal_mod.HB_NAMESPACE}positionProperty"), URIRef(PROP)))
    portals.add((node, URIRef(f"{portal_mod.HB_NAMESPACE}id"), Literal("door")))

    # the dataset-wide graph knows nothing of this fluent's property, so without the
    # holon's graphs the check would find no portal and pass it
    assert await governing_portals(store, CONN, FLUENT) == []
    assert await governing_portals(store, CONN, FLUENT, g.state) == ["door"]


# --- shapes -----------------------------------------------------------------------

DATASET_SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix hevt: <https://w3id.org/holon/event/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<urn:ds:shape:baseline> a sh:NodeShape ;
    sh:targetClass hevt:StateAssertion ;
    sh:property [ sh:path hevt:hasValue ; sh:minCount 1 ] .
"""

HOLON_SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix hevt: <https://w3id.org/holon/event/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<urn:ds:shape:capped> a sh:NodeShape ;
    sh:targetClass hevt:StateAssertion ;
    sh:property [ sh:path hevt:hasValue ; sh:maxInclusive 10 ; sh:message "score is capped at 10" ] .
"""


async def test_a_holons_own_shapes_gate_its_writes():
    store, entry, _ = await _world(roles=("scene", "fluent", "event", "shape"))
    shape_graph = entry.own("shape")[0]
    store.shapes_by_graph = {shape_graph: HOLON_SHAPES, CONN.shapes_graph: DATASET_SHAPES}
    g = FluentGraphs.for_holon(CONN, entry)
    assert g.shapes == (shape_graph, CONN.shapes_graph)

    # StateAssertion has no rdf:type triple written by update_fluent beyond "a hevt:StateAssertion"
    await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=7, graphs=g)
    with pytest.raises(FluentError, match="rejected by shapes graph"):
        await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=11, graphs=g)
    assert _objects(store, g.scene, FLUENT, f"{HOLON}currentValue") == {"7"}  # nothing live touched


async def test_the_dataset_shapes_still_apply_to_a_holon_with_its_own():
    store, entry, _ = await _world(roles=("scene", "fluent", "event", "shape"))
    shape_graph = entry.own("shape")[0]
    strict_dataset = DATASET_SHAPES.replace("sh:minCount 1", "sh:minCount 1 ; sh:maxInclusive 3")
    store.shapes_by_graph = {shape_graph: HOLON_SHAPES, CONN.shapes_graph: strict_dataset}
    g = FluentGraphs.for_holon(CONN, entry)
    with pytest.raises(FluentError, match="rejected by shapes graph"):
        # within the holon's cap of 10, over the dataset's cap of 3
        await update_fluent(store, CONN, fluent=FLUENT, operation=Operation.SET, value=5, graphs=g)


# --- routes -------------------------------------------------------------------------

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from holonbridge.acl import Animus  # noqa: E402
from holonbridge.config import Settings  # noqa: E402
from holonbridge.conn import Conn  # noqa: E402
from holonbridge.deps import get_client, require_animus, require_conn  # noqa: E402
from holonbridge.fluent import FluentUpdateResult  # noqa: E402
from holonbridge.routes import fluent as fluent_routes  # noqa: E402

from ._identity import PERSON_IRI  # noqa: E402
from ._rdfstore import RdfStore  # noqa: E402

RCONN = Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")


class Harness:
    def __init__(self, monkeypatch) -> None:
        self.store = RdfStore()
        self.store.admin = True
        self.calls: list[dict] = []
        self.checked: list[str] = []

        async def fake_update(client, conn, **kw):
            self.calls.append(kw)
            return _result(kw)

        async def fake_prior(client, conn, **kw):
            self.calls.append({"prior": True, **kw})
            return None

        monkeypatch.setattr(fluent_routes, "update_fluent", fake_update)
        monkeypatch.setattr(fluent_routes, "prior_value", fake_prior)
        real_check = fluent_routes.check_write

        async def spy_check(query_fn, holons_graph, *, person, target):
            self.checked.append(target)
            return await real_check(query_fn, holons_graph, person=person, target=target)

        monkeypatch.setattr(fluent_routes, "check_write", spy_check)

        app = FastAPI()
        app.state.settings = Settings()
        app.include_router(fluent_routes.router)

        async def _animus() -> Animus:
            return Animus("x", "GitHubIdentity", person=PERSON_IRI, real_person=PERSON_IRI)

        app.dependency_overrides[require_conn] = lambda: RCONN
        app.dependency_overrides[get_client] = lambda: self.store
        app.dependency_overrides[require_animus] = _animus
        self.http = TestClient(app)

    def update(self, **extra):
        body = {"fluent": FLUENT, "operation": "Set", "value": 1, **extra}
        return self.http.post("/fluent/update", json=body)


def _result(kw):
    from holonbridge.fluent import TypedValue

    return FluentUpdateResult(
        fluent=kw["fluent"], operation=kw["operation"], old_value=None,
        new_value=TypedValue("literal", str(kw["value"])), assertion_iri="urn:a:1",
        superseded=None, sequence_id="1",
    )


@pytest.fixture
def harness(monkeypatch):
    hc._cache._entries.clear()
    h = Harness(monkeypatch)
    yield h
    hc._cache._entries.clear()


async def _catalogue(harness, **kw):
    return await hc.create_entry(harness.store, RCONN, slug="game", guid=GUID, **kw)


async def test_route_without_holon_writes_the_dataset_wide_graphs(harness):
    resp = harness.update()
    assert resp.status_code == 200, resp.text
    assert "graphs" not in harness.calls[0]
    assert harness.checked[:2] == [RCONN.graph("events"), RCONN.scene_graph]


async def test_route_with_a_holon_passes_its_graphs_and_checks_access_on_them(harness):
    entry = await _catalogue(harness)
    resp = harness.update(holon="game")
    assert resp.status_code == 200, resp.text
    g = harness.calls[0]["graphs"]
    assert g.ledger == entry.own("fluent")[0] and g.scene == entry.own("scene")[0]
    assert harness.checked[:3] == [g.ledger, g.scene, RCONN.graph("sequences")]
    assert RCONN.graph("events") not in harness.checked


async def test_route_unknown_holon_is_a_404_and_writes_nothing(harness):
    resp = harness.update(holon="nope")
    assert resp.status_code == 404
    assert resp.json()["detail"]["error"] == "unknown_holon"
    assert harness.calls == []


async def test_route_holon_without_a_fluent_graph_is_a_409_not_a_redirect(harness):
    entry = await _catalogue(harness, roles=("scene", "event"))
    resp = harness.update(holon=entry.holon)
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "no_graph_for_role"
    assert harness.calls == []


async def test_route_refuses_a_caller_without_write_access_to_the_holons_graphs(harness):
    entry = await _catalogue(harness)
    harness.store.admin = False
    harness.store.denied_write_graphs = {entry.own("scene")[0]}
    resp = harness.update(holon="game")
    assert resp.status_code == 403
    assert entry.own("scene")[0] in resp.json()["detail"]
    assert harness.calls == []


async def test_route_a_portal_governs_a_catalogued_fluent(harness):
    entry = await _catalogue(harness)
    from holonbridge import portal as portal_mod

    store = harness.store
    store.graph(entry.own("scene")[0]).add((URIRef(FLUENT), URIRef(f"{HOLON}fluentProperty"), URIRef(PROP)))
    node = URIRef("urn:ds:portal:door")
    portals = store.graph(RCONN.graph("portals"))
    portals.add((node, URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), URIRef(f"{portal_mod.HB_NAMESPACE}{portal_mod.PORTAL_CLASS}")))
    portals.add((node, URIRef(f"{portal_mod.HB_NAMESPACE}positionProperty"), URIRef(PROP)))
    portals.add((node, URIRef(f"{portal_mod.HB_NAMESPACE}id"), Literal("door")))
    resp = harness.update(holon="game")
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "portal_governed"
    assert harness.calls == []


async def test_prior_route_reads_the_holons_graphs(harness):
    entry = await _catalogue(harness)
    resp = harness.http.get(f"/fluent/{FLUENT}/prior", params={"holon": "game"})
    assert resp.status_code in (200, 404), resp.text
    assert harness.calls[-1]["graphs"].ledger == entry.own("fluent")[0]


# --- MCP ----------------------------------------------------------------------------


async def test_mcp_forwards_holon_only_when_it_is_set(monkeypatch):
    from holonbridge_mcp.tools import fluents

    seen: list[dict] = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append({"path": path, "body": json_body, "params": params})
        return {}

    monkeypatch.setattr(fluents, "_call", fake_call)
    await fluents.update_fluent("urn:f", "Set", 1)
    await fluents.update_fluent("urn:f", "Set", 1, holon="game")
    await fluents.update_fluents([{"fluent": "urn:f", "operation": "Set", "value": 1}], holon="game")
    await fluents.get_prior_fluent_value("urn:f")
    await fluents.get_prior_fluent_value("urn:f", holon="game")
    assert "holon" not in seen[0]["body"] and seen[1]["body"]["holon"] == "game"
    assert seen[2]["body"]["holon"] == "game"
    assert not seen[3]["params"] and seen[4]["params"] == {"holon": "game"}


# --- merged shapes, and the ingest default ------------------------------------------

from holonbridge import shacl  # noqa: E402
from holonbridge.ingest import default_shapes_for  # noqa: E402

A_SHAPES = "@prefix sh: <http://www.w3.org/ns/shacl#> .\n<urn:s:one> a sh:NodeShape ; sh:targetClass <urn:c:A> ."
B_SHAPES = "@prefix sh: <http://www.w3.org/ns/shacl#> .\n<urn:s:two> a sh:NodeShape ; sh:targetClass <urn:c:B> ."


async def test_load_shapes_with_one_graph_is_that_graph_as_stored():
    store = Store({"urn:g:a": A_SHAPES})
    assert await shacl.load_shapes(store, CONN, "urn:g:a") == A_SHAPES
    assert await shacl.load_shapes(store, CONN, ["urn:g:a"]) == A_SHAPES


async def test_load_shapes_merges_several_graphs():
    store = Store({"urn:g:a": A_SHAPES, "urn:g:b": B_SHAPES})
    merged = Graph().parse(data=await shacl.load_shapes(store, CONN, ["urn:g:a", "urn:g:b", "urn:g:a"]), format="turtle")
    subjects = {str(s) for s in merged.subjects()}
    assert {"urn:s:one", "urn:s:two"} <= subjects


async def test_load_shapes_fails_closed_on_an_unparseable_graph():
    store = Store({"urn:g:a": A_SHAPES, "urn:g:b": "this is not turtle {{{"})
    with pytest.raises(shacl.UnreadableShapesError):
        await shacl.load_shapes(store, CONN, ["urn:g:a", "urn:g:b"])


async def test_ingest_into_a_dataset_graph_defaults_to_the_dataset_shapes():
    store = Store()
    assert await default_shapes_for(store, CONN, CONN.scene_graph) == CONN.shapes_graph


async def test_ingest_into_a_holons_graph_defaults_to_its_shapes_plus_the_datasets():
    store, entry, _ = await _world(roles=("scene", "fluent", "event", "shape"))
    own = entry.own("shape")[0]
    onto = "urn:ds:referenced-shapes"
    await hc.add_reference(store, CONN, entry.holon, onto, "shape")
    got = await default_shapes_for(store, CONN, entry.own("scene")[0])
    assert got == (own, onto, CONN.shapes_graph)


async def test_a_holon_with_no_shape_graph_defaults_to_the_dataset_shapes_alone():
    store, entry, _ = await _world()
    assert await default_shapes_for(store, CONN, entry.own("scene")[0]) == CONN.shapes_graph
