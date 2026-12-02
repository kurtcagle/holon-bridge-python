"""``get_holon`` for a catalogued holon: read from its own and referenced graphs.

Runs the real queries against an in-memory rdflib dataset with the default
graph *not* a union, so a query that forgot a ``GRAPH`` clause would find
nothing instead of accidentally finding everything.

rdflib mis-evaluates the nested ``FILTER`` inside the as-of query's
``FILTER NOT EXISTS`` (see ``test_get_holon_asof.py``), so the fluent history
below holds a single assertion per fluent; supersession is pinned against real
Fuseki elsewhere.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Dataset, Graph, Namespace, URIRef

from holonbridge import holon_catalog as hc
from holonbridge.acl import Animus
from holonbridge.conn import Conn
from holonbridge.deps import get_client, get_personas, require_animus, require_conn
from holonbridge.holon import AsOfUnsupportedError, get_holon, read_graphs
from holonbridge.persona_scope import resolve_scope_graphs
from holonbridge.persona_state import PersonaStore
from holonbridge.routes import holon_routes

from ._rdfstore import RdfStore

HOLON = Namespace("https://w3id.org/holon/")
CONN = Conn(base_url="http://fuseki.test", dataset="example", overridden=False, bank_name="local")

SUBJECT = "urn:example:account"
BALANCE = "urn:example:account:balance"
PARENT = "urn:example:org"
PEER = "urn:example:other"
KID = "urn:example:kid"
GUID = "11111111-2222-4333-8444-555555555555"
GUID_REF = "66666666-7777-4888-8999-aaaaaaaaaaaa"

STRUCTURE_TTL = f"""
@prefix holon: <https://w3id.org/holon/> .
@prefix ex: <https://example.org/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{SUBJECT}> a ex:Account ; ex:balance <{BALANCE}> ; holon:isPartOf <{PARENT}> ;
    holon:isConnectedTo <{PEER}> ; rdfs:label "Account" .
<{BALANCE}> a holon:Fluent ; holon:fluentProperty ex:BalanceProperty .
<{PARENT}> rdfs:label "Org" .
<{PEER}> rdfs:label "Peer" .
"""

# A second own scene graph: the holon's content spans two graphs.
MORE_OWN_TTL = f"""
@prefix holon: <https://w3id.org/holon/> .
@prefix ex: <https://example.org/> .
<{SUBJECT}> ex:nickname "acct" .
<{KID}> holon:isPartOf <{SUBJECT}> .
"""

REFERENCED_TTL = f"""
@prefix ex: <https://example.org/> .
<{SUBJECT}> ex:nickname "inherited" ; ex:region "emea" .
"""

ONTOLOGY_TTL = """
@prefix holon: <https://w3id.org/holon/> .
@prefix ex: <https://example.org/> .
ex:BalanceProperty holon:fluentOperationMode holon:NumericAccumulator .
"""

REF_ONTOLOGY_TTL = """
@prefix holon: <https://w3id.org/holon/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <https://example.org/> .
ex:memberOfGroup rdfs:subPropertyOf holon:isPartOf .
"""

SHAPES_TTL = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/> .
ex:AccountShape a sh:NodeShape ; sh:targetClass ex:Account .
"""

DATASET_SHAPES_TTL = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/> .
ex:BaselineShape a sh:NodeShape ; sh:targetClass ex:Account .
"""

FLUENT_TTL = f"""
@prefix hevt: <https://w3id.org/holon/event/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<urn:example:event:1> a hevt:StateAssertion ;
    hevt:forFluent <{BALANCE}> ;
    hevt:hasValue "100"^^xsd:integer ;
    hevt:assertedDateTime "2026-09-01T00:00:00+00:00"^^xsd:dateTime .
"""

# The legacy dataset-wide graphs hold *different* data, so a read that leaked
# into them would show.
LEGACY_HOLONS_TTL = f"""
@prefix ex: <https://example.org/> .
<{SUBJECT}> ex:leaked "legacy-holons" .
"""
LEGACY_EVENTS_TTL = f"""
@prefix hevt: <https://w3id.org/holon/event/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<urn:example:event:legacy> a hevt:StateAssertion ;
    hevt:forFluent <{BALANCE}> ;
    hevt:hasValue "999"^^xsd:integer ;
    hevt:assertedDateTime "2026-09-01T00:00:00+00:00"^^xsd:dateTime .
"""


def _load(ds: Dataset, iri: str, ttl: str) -> None:
    ds.get_context(URIRef(iri)).parse(data=ttl, format="turtle")


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


@pytest.fixture
async def world():
    """A store with a catalogued holon (two own scene graphs, one fluent graph, a
    referenced scene graph and ontology graph, an own shape graph) plus the
    dataset-wide graphs holding different data."""
    store = RdfStore()
    store.admin = True
    store.ds = Dataset()  # default graph is NOT a union
    entry = await hc.create_entry(
        store, CONN, slug="acct", roles=("scene", "fluent", "event", "shape"), guid=GUID
    )
    ref_entry = await hc.create_entry(store, CONN, slug="shared", roles=("scene",), guid=GUID_REF)
    scene_1 = entry.own("scene")[0]
    scene_2 = await hc.add_graph(store, CONN, entry.holon, "scene")
    ref_scene = ref_entry.own("scene")[0]
    ref_onto = "urn:example:ref-ontology"
    await hc.add_reference(store, CONN, entry.holon, ref_scene, "scene")
    await hc.add_reference(store, CONN, entry.holon, ref_onto, "ontology")

    _load(store.ds, scene_1, STRUCTURE_TTL)
    _load(store.ds, scene_2, MORE_OWN_TTL)
    _load(store.ds, ref_scene, REFERENCED_TTL)
    _load(store.ds, ref_onto, REF_ONTOLOGY_TTL)
    _load(store.ds, entry.own("fluent")[0], FLUENT_TTL)
    _load(store.ds, entry.own("shape")[0], SHAPES_TTL)
    _load(store.ds, CONN.ontology_graph, ONTOLOGY_TTL)
    _load(store.ds, CONN.shapes_graph, DATASET_SHAPES_TTL)
    _load(store.ds, CONN.holons_graph, LEGACY_HOLONS_TTL)
    _load(store.ds, CONN.graph("events"), LEGACY_EVENTS_TTL)
    store.entry = await hc.resolve(store, CONN, entry.holon)
    store.scene_1, store.scene_2, store.ref_scene, store.ref_onto = scene_1, scene_2, ref_scene, ref_onto
    return store


def _state(book) -> Graph:
    block = next(b for b in book.blocks if b.id == "holon-state")
    return Graph().parse(data=block.body, format="turtle")


def _objects(book, subject: str, predicate: str) -> set[str]:
    return {str(o) for o in _state(book).objects(URIRef(subject), URIRef(predicate))}


EX = "https://example.org/"
AS_OF = datetime.fromisoformat("2026-09-05T00:00:00+00:00")


def _scope(entry, **kw):
    return resolve_scope_graphs(CONN, person_id=None, persona=None, holon=entry, **kw)


# --- scope ------------------------------------------------------------------


async def test_ground_truth_tier_is_own_scene_graphs_then_references(world):
    scope = _scope(world.entry)
    assert [(g.iri, g.source) for g in scope] == [
        (world.scene_1, "own"),
        (world.scene_2, "own"),
        (world.ref_scene, "referenced"),
    ]


async def test_own_graphs_share_a_rank_and_references_rank_below(world):
    scope = _scope(world.entry)
    assert scope[0].rank == scope[1].rank < scope[2].rank


async def test_persona_tiers_stay_above_the_holon_tier(world):
    scope = resolve_scope_graphs(
        CONN, person_id="urn:example:person:kurt", persona="phoebe", holon=world.entry
    )
    persona_ranks = [g.rank for g in scope if g.source is None]
    holon_ranks = [g.rank for g in scope if g.source is not None]
    assert persona_ranks and holon_ranks
    assert max(persona_ranks) < min(holon_ranks)
    assert not any(g.iri in (CONN.holons_graph, CONN.scene_graph) for g in scope)


async def test_no_entry_or_implicit_root_gives_the_dataset_wide_scope():
    legacy = resolve_scope_graphs(CONN, person_id=None, persona=None)
    assert resolve_scope_graphs(CONN, person_id=None, persona=None, holon=None) == legacy
    assert (
        resolve_scope_graphs(CONN, person_id=None, persona=None, holon=hc.implicit_root(CONN))
        == legacy
    )
    assert all(g.source is None for g in legacy)


# --- current state ---------------------------------------------------------


async def test_state_unions_own_graphs(world):
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    assert _objects(book, SUBJECT, EX + "balance") == {BALANCE}
    assert str(URIRef(PARENT)) in _objects(book, SUBJECT, HOLON.isPartOf)


async def test_a_predicate_in_two_own_graphs_keeps_both_values(world):
    _load(world.ds, world.scene_1, f"<{SUBJECT}> <{EX}tag> \"one\" .")
    _load(world.ds, world.scene_2, f"<{SUBJECT}> <{EX}tag> \"two\" .")
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    assert _objects(book, SUBJECT, EX + "tag") == {"one", "two"}


async def test_own_graph_overrides_a_referenced_graph_per_predicate(world):
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    # nickname is asserted by the holon itself and by the reference; the holon wins.
    assert _objects(book, SUBJECT, EX + "nickname") == {"acct"}
    # region is only inherited, so it shows.
    assert _objects(book, SUBJECT, EX + "region") == {"emea"}


async def test_the_dataset_wide_graphs_are_never_read(world):
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    assert _objects(book, SUBJECT, EX + "leaked") == set()


# --- neighbours ------------------------------------------------------------


async def test_neighbours_come_from_the_holons_graphs(world):
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    assert book.frontmatter["projection"]["parents"] == 1
    assert book.frontmatter["projection"]["children"] == 1  # KID, asserted in the second own graph
    assert book.frontmatter["projection"]["connections"] == 1
    assert f"`{PARENT}`" in book.body and f"`{KID}`" in book.body and f"`{PEER}`" in book.body


async def test_predicate_hierarchy_is_read_from_referenced_ontology_graphs(world):
    _load(
        world.ds,
        world.scene_2,
        f"""@prefix ex: <https://example.org/> . <{SUBJECT}> ex:memberOfGroup <urn:example:group> .""",
    )
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    assert book.frontmatter["projection"]["parents"] == 2  # isPartOf and the sub-property


async def test_dataset_ontology_is_always_part_of_predicate_discovery(world):
    graphs = read_graphs(CONN, world.entry)
    assert world.ref_onto in graphs.ontology
    assert CONN.ontology_graph in graphs.ontology
    assert graphs.ontology.index(world.ref_onto) < graphs.ontology.index(CONN.ontology_graph)


# --- as-of and the fluent role ---------------------------------------------------


async def test_asof_reads_fluent_history_from_the_fluent_graphs(world):
    book = await get_holon(
        world,
        CONN,
        holon_iri=SUBJECT,
        scope=_scope(world.entry),
        holon_graphs=world.entry,
        observed_at=AS_OF,
    )
    values = [str(o) for o in _state(book).objects(URIRef(BALANCE), HOLON.currentValue)]
    # 100 is in the holon's fluent graph; 999 is in the legacy events graph.
    assert values == ["100"]


async def test_asof_scope_names_the_graphs_actually_read(world):
    book = await get_holon(
        world,
        CONN,
        holon_iri=SUBJECT,
        scope=_scope(world.entry),
        holon_graphs=world.entry,
        observed_at=AS_OF,
    )
    scope = book.frontmatter["scope"]
    assert world.entry.own("fluent")[0] in scope
    assert CONN.graph("events") not in scope and CONN.holons_graph not in scope


async def test_list_mode_guard_runs_against_the_holons_graphs(world):
    _load(
        world.ds,
        world.ref_onto,
        """@prefix holon: <https://w3id.org/holon/> . @prefix ex: <https://example.org/> .
        ex:BalanceProperty holon:fluentOperationMode holon:ListAccumulator .""",
    )
    with pytest.raises(AsOfUnsupportedError):
        await get_holon(
            world,
            CONN,
            holon_iri=SUBJECT,
            scope=_scope(world.entry),
            holon_graphs=world.entry,
            observed_at=AS_OF,
        )


# --- boundary shapes and frontmatter -----------------------------------------


async def test_boundary_shapes_include_own_and_dataset_shapes(world):
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    shapes = next(b for b in book.blocks if b.id == "boundary-shapes").body
    assert "AccountShape" in shapes and "BaselineShape" in shapes


async def test_frontmatter_reports_the_holons_graphs_and_catalog(world):
    book = await get_holon(
        world, CONN, holon_iri=SUBJECT, scope=_scope(world.entry), holon_graphs=world.entry
    )
    fm = book.frontmatter
    assert fm["graph"]["holon"] == world.entry.holon
    assert fm["graph"]["named_graph"] == world.scene_1  # where a write for it lands
    assert fm["graph"]["graphs"]["scene"] == [world.scene_1, world.scene_2, world.ref_scene]
    assert fm["catalog"]["slug"] == "acct" and fm["catalog"]["implicit"] is False
    assert fm["catalog"]["readScope"]["scene"] == [
        {"iri": world.scene_1, "source": "own"},
        {"iri": world.scene_2, "source": "own"},
        {"iri": world.ref_scene, "source": "referenced"},
    ]
    assert fm["scope"] == [world.scene_1, world.scene_2, world.ref_scene]


async def test_an_uncatalogued_read_has_no_catalog_block(world):
    book = await get_holon(world, CONN, holon_iri=SUBJECT, scope=resolve_scope_graphs(CONN, person_id=None, persona=None))
    assert "catalog" not in book.frontmatter
    assert book.frontmatter["graph"]["named_graph"] == CONN.holons_graph


# --- route -----------------------------------------------------------------


@pytest.fixture
def http(world, tmp_path):
    app = FastAPI()
    app.include_router(holon_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person="urn:example:person:kurt",
                      real_person="urn:example:person:kurt")

    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: world
    app.dependency_overrides[require_animus] = _animus
    app.dependency_overrides[get_personas] = lambda: PersonaStore(tmp_path / "personas.json")
    return TestClient(app)


def test_route_reads_an_uncatalogued_holon_from_the_dataset_wide_graphs(http, world):
    # SUBJECT is not itself a catalog entry, so this is the dataset-wide path.
    resp = http.get("/holon", params={"iri": SUBJECT})
    assert resp.status_code == 200
    assert "legacy-holons" in resp.text
    assert "catalog:" not in resp.text


def test_route_resolves_a_catalog_entry_by_iri(http, world):
    _load(world.ds, world.scene_1, f"<{world.entry.holon}> <{EX}marker> \"catalogued\" .")
    resp = http.get("/holon", params={"iri": world.entry.holon})
    assert resp.status_code == 200
    assert "catalogued" in resp.text
    assert "legacy-holons" not in resp.text
    assert "catalog:" in resp.text and world.scene_1 in resp.text


def test_route_resolves_a_catalog_entry_by_slug(http, world):
    _load(world.ds, world.scene_1, f"<{world.entry.holon}> <{EX}marker> \"catalogued\" .")
    resp = http.get("/holon", params={"iri": "acct"})
    assert resp.status_code == 200
    assert world.entry.holon in resp.text and "catalogued" in resp.text


def test_route_asof_on_a_catalogued_holon(http, world):
    _load(world.ds, world.scene_1, f"<{world.entry.holon}> <{EX}balance> <{BALANCE}> .\n<{BALANCE}> a <https://w3id.org/holon/Fluent> .")
    resp = http.get("/holon", params={"iri": world.entry.holon, "observed_at": "2026-09-05T00:00:00Z"})
    assert resp.status_code == 200
    assert not re.search(r"currentValue\s+999\b", resp.text)
