"""The holon catalog, Phase 1: naming, the catalog model, and the ACL guard.

Phase 1 is additive. The promise these tests keep, in the same spirit as
``test_bank_scoped_graphs.py``, is that a dataset with no catalog behaves
exactly as it did before: every pre-existing graph IRI is byte-identical, and a
holon that is not catalogued resolves to an *implicit root* made of today's
dataset-wide graphs.

Layout:

- naming (``Conn.holon_graph``, ``catalog_graph``, ``is_catalog_graph``)
- the pure snapshot builder
- reads and writes against a real in-memory SPARQL store (``RdfStore``)
- the catalog SHACL shapes, run with pyshacl
- the ACL guard on the catalog graph
"""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Dataset, Graph, URIRef

from holonbridge import dataset_create, holon_catalog as hc
from holonbridge.acl import check_replace, check_write
from holonbridge.conn import GRAPH_ROLES, HOLON_ROLES, Conn

from ._rdfstore import RdfStore

HOLON = "https://w3id.org/holon/"
SHAPES = Path(dataset_create.SHAPES_DIR) / "catalog.ttl"
GUID_A = "3f9a1c2e-0000-4000-8000-000000000001"
GUID_B = "77b0d4aa-0000-4000-8000-000000000002"


def make_conn(dataset: str = "ds", *, scoped: bool = False) -> Conn:
    return Conn(
        base_url="http://catalog.test",
        dataset=dataset,
        overridden=False,
        bank_name="bank",
        bank_scoped_datasets=frozenset({dataset}) if scoped else frozenset(),
    )


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


@pytest.fixture
def conn() -> Conn:
    return make_conn("cat1")


@pytest.fixture
def store() -> RdfStore:
    return RdfStore()


# --- naming ---------------------------------------------------------------------


def test_catalog_is_a_graph_role_and_old_roles_are_untouched():
    assert "catalog" in GRAPH_ROLES
    conn = make_conn("chloe")
    # The compatibility promise: nothing that existed before has moved.
    assert conn.graph("holons") == "urn:chloe:holons"
    assert conn.graph("scene") == "urn:chloe:scene"
    assert conn.graph("events") == "urn:chloe:events"
    assert conn.graph("shacl") == "urn:chloe:shacl"
    assert conn.catalog_graph == "urn:chloe:catalog"


def test_catalog_graph_is_bank_scoped_with_the_rest_of_the_dataset():
    conn = make_conn("worldtest", scoped=True)
    assert conn.catalog_graph == "urn:bank:worldtest:catalog"
    assert conn.catalog_graph == hc.catalog_graph(conn.graph("holons"))


@pytest.mark.parametrize("scoped", [False, True])
def test_derived_catalog_graph_equals_the_conn_property(scoped):
    conn = make_conn("anything", scoped=scoped)
    assert hc.catalog_graph(conn.graph("holons")) == conn.catalog_graph
    assert hc.is_catalog_graph(conn.catalog_graph, conn.graph("holons"))
    assert not hc.is_catalog_graph(conn.graph("scene"), conn.graph("holons"))


def test_catalog_graph_rejects_something_that_is_not_a_holons_graph():
    with pytest.raises(ValueError):
        hc.catalog_graph("urn:ds:scene")


def test_holon_graph_has_no_dataset_or_bank_segment():
    iri = f"urn:holon:todo-{GUID_A}"
    plain = make_conn("ds").holon_graph(iri, "scene", 1)
    scoped = make_conn("ds", scoped=True).holon_graph(iri, "scene", 1)
    assert plain == f"{iri}:g:scene:1"
    # Moving a holon between datasets or banks must not rename its graphs.
    assert plain == scoped


@pytest.mark.parametrize("role", HOLON_ROLES)
def test_holon_graph_accepts_every_holon_role(role):
    assert make_conn().holon_graph("urn:holon:x-1", role, 3).endswith(f":g:{role}:3")


@pytest.mark.parametrize(
    "holon, role, ordinal",
    [
        ("urn:holon:x-1", "ontology", 1),  # a dataset role, not a holon role
        ("urn:holon:x-1", "scene", 0),
        ("urn:holon:x-1", "scene", -2),
        ("urn:holon:x-1", "scene", True),
        ("urn:holon:x-1", "scene", "1"),
        ("http://example.org/x", "scene", 1),  # not a holon IRI
        ("urn:holon:x 1", "scene", 1),  # unsafe character
        ("urn:holon:x>1", "scene", 1),
    ],
)
def test_holon_graph_refuses_bad_input(holon, role, ordinal):
    with pytest.raises(ValueError):
        make_conn().holon_graph(holon, role, ordinal)


def test_implicit_root_holon_belongs_to_the_dataset():
    assert make_conn("chloe").implicit_root_holon == "urn:chloe:holon:root"


# --- minting --------------------------------------------------------------------


def test_mint_holon_iri_shape():
    assert hc.mint_holon_iri("todo", guid=GUID_A) == f"urn:holon:todo-{GUID_A}"


def test_mint_holon_iri_generates_a_uuid4_when_none_is_given():
    one, two = hc.mint_holon_iri("todo"), hc.mint_holon_iri("todo")
    assert one != two
    assert hc.GUID_RE.match(one.removeprefix("urn:holon:todo-"))


@pytest.mark.parametrize("slug", ["", "Todo", "to do", "to_do", "-todo", "todo-", "to--do", "x" * 65])
def test_bad_slugs_are_refused(slug):
    with pytest.raises(hc.CatalogError) as err:
        hc.validate_slug(slug)
    assert err.value.code == "bad_slug"


@pytest.mark.parametrize("slug", ["a", "todo", "to-do", "area-51", "x" * 64])
def test_good_slugs_pass(slug):
    assert hc.validate_slug(slug) == slug


def test_bad_guid_is_refused():
    with pytest.raises(hc.CatalogError) as err:
        hc.mint_holon_iri("todo", guid="not-a-guid")
    assert err.value.code == "bad_guid"


# --- the pure snapshot builder --------------------------------------------------

TYPE = hc.RDF_TYPE


def rows_for_entry(holon, slug, scene, *extra):
    rows = [
        (holon, TYPE, hc.CATALOG_ENTRY),
        (holon, hc.SLUG, slug),
        (holon, hc.ROLE_PREDICATE["scene"], scene),
        (scene, hc.GRAPH_ORDER, "1"),
        (scene, hc.GRAPH_STATUS, "active"),
    ]
    rows.extend(extra)
    return rows


def test_build_snapshot_derives_the_graph_to_holon_inverse():
    snap = hc.build_snapshot(rows_for_entry("urn:holon:a-1", "a", "urn:g:a:1"))
    assert snap.owner == {"urn:g:a:1": "urn:holon:a-1"}
    assert snap.by_slug == {"a": "urn:holon:a-1"}


def test_build_snapshot_ignores_things_that_are_not_catalog_entries():
    rows = [("urn:holon:x", hc.SLUG, "x"), ("urn:holon:x", hc.ROLE_PREDICATE["scene"], "urn:g:x")]
    assert hc.build_snapshot(rows).entries == {}


def test_build_snapshot_tolerates_a_hand_edited_graph_without_order_or_status():
    rows = [
        ("urn:holon:a-1", TYPE, hc.CATALOG_ENTRY),
        ("urn:holon:a-1", hc.ROLE_PREDICATE["scene"], "urn:g:a:1"),
    ]
    graph = hc.build_snapshot(rows).entries["urn:holon:a-1"].graphs[0]
    assert (graph.order, graph.status) == (1, hc.ACTIVE)


def test_build_snapshot_skips_an_incomplete_reference_node():
    rows = rows_for_entry(
        "urn:holon:a-1", "a", "urn:g:a:1", ("urn:holon:a-1", hc.REFERENCES, "urn:holon:a-1:ref:1")
    )
    assert hc.build_snapshot(rows).entries["urn:holon:a-1"].references == ()


def test_build_snapshot_keeps_the_first_owner_of_a_contested_graph():
    rows = rows_for_entry("urn:holon:a-1", "a", "urn:g:shared") + rows_for_entry(
        "urn:holon:b-1", "b", "urn:g:shared"
    )
    # The SHACL shape rejects this catalog; the loader must still not crash.
    assert hc.build_snapshot(rows).owner["urn:g:shared"] == "urn:holon:a-1"


# --- the implicit root ----------------------------------------------------------


def test_implicit_root_maps_roles_onto_the_dataset_wide_graphs():
    root = hc.implicit_root(make_conn("chloe"))
    assert root.implicit and root.slug is None
    assert root.own("scene") == ("urn:chloe:scene",)
    assert root.own("shape") == ("urn:chloe:shacl",)
    assert root.own("named-query") == ("urn:chloe:named-queries",)
    assert root.own("reactor") == ("urn:chloe:named-triggers",)


def test_implicit_root_fluent_shares_the_events_graph():
    # Plan D8: history still lives in the events graph for a legacy holon.
    root = hc.implicit_root(make_conn("chloe"))
    assert root.own("fluent") == root.own("event") == ("urn:chloe:events",)


def test_implicit_root_sees_ontology_and_taxonomy_as_references():
    conn = make_conn("chloe")
    root = hc.implicit_root(conn)
    assert [e.iri for e in root.read_scope("ontology")] == [conn.ontology_graph]
    assert [e.iri for e in root.read_scope("taxonomy")] == [conn.taxonomy_graph]
    assert all(e.source == "referenced" for e in root.read_scope("ontology"))


async def test_a_dataset_with_no_catalog_resolves_to_the_implicit_root(store, conn):
    assert await hc.list_holons(store, conn) == []
    root = await hc.resolve_or_root(store, conn)
    assert root.implicit and root.holon == conn.implicit_root_holon
    # An unknown holon, by IRI or slug, falls back rather than failing.
    assert (await hc.resolve_or_root(store, conn, "urn:holon:nope-1")).implicit
    assert (await hc.resolve_or_root(store, conn, "nope")).implicit
    assert await hc.resolve(store, conn, "nope") is None


async def test_reading_an_empty_catalog_writes_nothing(store, conn):
    await hc.list_holons(store, conn)
    assert store.updates == []
    assert list(store.ds.graphs()) == [] or all(len(g) == 0 for g in store.ds.graphs())


# --- create ---------------------------------------------------------------------


async def test_create_entry_declares_default_roles_in_one_update(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", label="To-Do", guid=GUID_A)

    assert entry.holon == f"urn:holon:todo-{GUID_A}"
    assert (entry.slug, entry.label, entry.implicit) == ("todo", "To-Do", False)
    assert {g.role for g in entry.graphs} == set(hc.DEFAULT_ROLES)
    assert entry.own("scene") == (f"{entry.holon}:g:scene:1",)
    assert len(store.updates) == 1, "creation must be a single, atomic SPARQL Update"


async def test_create_entry_materialises_no_graph_but_the_catalog(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    populated = {str(g.identifier) for g in store.ds.graphs() if len(g)}
    assert populated == {conn.catalog_graph}
    for graph in entry.graphs:
        assert len(store.graph(graph.iri)) == 0


async def test_new_holons_get_a_separate_fluent_graph(store, conn):
    # Plan D8: only legacy holons share fluent with event.
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    assert entry.own("fluent") != entry.own("event")


async def test_create_entry_honours_requested_roles(store, conn):
    entry = await hc.create_entry(
        store, conn, slug="lean", roles=("scene", "scene", "shape"), guid=GUID_A
    )
    assert sorted(g.role for g in entry.graphs) == ["scene", "shape"]


@pytest.mark.parametrize(
    "roles, code",
    [(("shape",), "scene_required"), (("scene", "bogus"), "bad_role"), ((), "scene_required")],
)
async def test_create_entry_refuses_bad_roles(store, conn, roles, code):
    with pytest.raises(hc.CatalogError) as err:
        await hc.create_entry(store, conn, slug="x", roles=roles)
    assert err.value.code == code
    assert store.updates == []


async def test_slugs_are_unique_per_dataset(store, conn):
    await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    with pytest.raises(hc.CatalogError) as err:
        await hc.create_entry(store, conn, slug="todo", guid=GUID_B)
    assert (err.value.code, err.value.status) == ("slug_taken", 409)


async def test_the_same_slug_is_fine_in_another_dataset(store):
    await hc.create_entry(store, make_conn("one"), slug="todo", guid=GUID_A)
    other = await hc.create_entry(store, make_conn("two"), slug="todo", guid=GUID_B)
    assert other.slug == "todo"


async def test_a_label_with_quotes_and_newlines_round_trips(store, conn):
    label = 'A "quoted"\nlabel \\ with a backslash'
    entry = await hc.create_entry(store, conn, slug="odd", label=label, guid=GUID_A)
    assert entry.label == label


async def test_resolve_by_iri_or_slug_and_owner_of(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    assert (await hc.resolve(store, conn, entry.holon)) == entry
    assert (await hc.resolve(store, conn, "todo")) == entry
    assert (await hc.resolve_or_root(store, conn, "todo")) == entry
    scene = entry.own("scene")[0]
    assert await hc.owner_of(store, conn, scene) == entry.holon
    assert await hc.owner_of(store, conn, conn.graph("scene")) is None


async def test_list_holons_is_sorted_by_iri(store, conn):
    await hc.create_entry(store, conn, slug="zeta", guid=GUID_A)
    await hc.create_entry(store, conn, slug="alpha", guid=GUID_B)
    listed = await hc.list_holons(store, conn)
    assert [h.slug for h in listed] == sorted((h.slug for h in listed), key=lambda s: f"urn:holon:{s}")


async def test_writes_invalidate_the_cache(store, conn):
    await hc.list_holons(store, conn)  # primes an empty snapshot
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    assert [h.holon for h in await hc.list_holons(store, conn)] == [entry.holon]


# --- graphs ---------------------------------------------------------------------


async def test_add_graph_takes_the_next_ordinal(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    # "shape" is not a default role, so the first shape graph is ordinal 1.
    assert "shape" not in hc.DEFAULT_ROLES
    first = await hc.add_graph(store, conn, "todo", "shape")
    second = await hc.add_graph(store, conn, entry.holon, "shape")
    assert first == f"{entry.holon}:g:shape:1"
    assert second == f"{entry.holon}:g:shape:2"
    assert (await hc.resolve(store, conn, "todo")).own("shape") == (first, second)


async def test_ordinals_are_never_reused_after_a_retirement(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    first = entry.own("event")[0]
    second = await hc.add_graph(store, conn, "todo", "event")
    assert second.endswith(":g:event:2")
    await hc.retire_graph(store, conn, second)
    third = await hc.add_graph(store, conn, "todo", "event")
    assert third.endswith(":g:event:3")
    assert first != third != second


async def test_a_retired_graph_leaves_scope_but_stays_owned(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    extra = await hc.add_graph(store, conn, "todo", "scene")
    await hc.retire_graph(store, conn, extra)
    now = await hc.resolve(store, conn, "todo")
    assert extra not in now.own("scene")
    assert extra in now.own("scene", include_retired=True)
    assert extra not in [e.iri for e in now.read_scope("scene")]
    assert await hc.owner_of(store, conn, extra) == entry.holon


async def test_the_last_active_scene_graph_cannot_be_retired(store, conn):
    entry = await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    with pytest.raises(hc.CatalogError) as err:
        await hc.retire_graph(store, conn, entry.own("scene")[0])
    assert err.value.code == "scene_required"
    # ... but a non-scene graph is free to go.
    await hc.retire_graph(store, conn, entry.own("event")[0])


async def test_retiring_an_unknown_graph_is_a_404(store, conn):
    with pytest.raises(hc.CatalogError) as err:
        await hc.retire_graph(store, conn, "urn:g:unknown")
    assert (err.value.code, err.value.status) == ("not_catalogued", 404)


async def test_add_graph_refuses_unknown_roles_and_holons(store, conn):
    await hc.create_entry(store, conn, slug="todo", guid=GUID_A)
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_graph(store, conn, "todo", "ontology")
    assert err.value.code == "bad_role"
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_graph(store, conn, "ghost", "scene")
    assert (err.value.code, err.value.status) == ("not_catalogued", 404)


# --- references -----------------------------------------------------------------


async def two_holons(store, conn):
    parent = await hc.create_entry(store, conn, slug="parent", guid=GUID_A)
    child = await hc.create_entry(store, conn, slug="child", guid=GUID_B)
    return parent, child


async def test_add_reference_and_read_scope_order(store, conn):
    parent, child = await two_holons(store, conn)
    parent_shape = await hc.add_graph(store, conn, "parent", "shape")
    own_shape = await hc.add_graph(store, conn, "child", "shape")

    await hc.add_reference(store, conn, "child", parent_shape, "shape")
    await hc.add_reference(store, conn, "child", conn.ontology_graph, "ontology")

    entry = await hc.resolve(store, conn, "child")
    scope = entry.read_scope("shape")
    # Own graphs first, referenced after: highest precedence first.
    assert [(e.iri, e.source) for e in scope] == [(own_shape, "own"), (parent_shape, "referenced")]
    assert [e.iri for e in entry.read_scope("ontology")] == [conn.ontology_graph]
    assert entry.read_scope("taxonomy") == ()


async def test_references_keep_their_declared_order(store, conn):
    await two_holons(store, conn)
    a = await hc.add_graph(store, conn, "parent", "shape")
    b = await hc.add_graph(store, conn, "parent", "shape")
    await hc.add_reference(store, conn, "child", b, "shape", order=1)
    await hc.add_reference(store, conn, "child", a, "shape", order=2)
    scope = (await hc.resolve(store, conn, "child")).read_scope("shape")
    referenced = [e.iri for e in scope if e.source == "referenced"]
    assert referenced == [b, a]


async def test_a_holon_does_not_reference_its_own_graph(store, conn):
    parent, _ = await two_holons(store, conn)
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "parent", parent.own("scene")[0], "scene")
    assert err.value.code == "own_graph"


async def test_duplicate_references_are_refused_but_a_second_role_is_not(store, conn):
    parent, _ = await two_holons(store, conn)
    scene = parent.own("scene")[0]
    await hc.add_reference(store, conn, "child", scene, "scene")
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "child", scene, "scene")
    assert (err.value.code, err.value.status) == ("duplicate_reference", 409)
    await hc.add_reference(store, conn, "child", scene, "event")  # same graph, other role


async def test_reference_cycles_are_refused(store, conn):
    parent, child = await two_holons(store, conn)
    await hc.add_reference(store, conn, "child", parent.own("scene")[0], "scene")
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "parent", child.own("scene")[0], "scene")
    assert err.value.code == "reference_cycle"


async def test_transitive_reference_cycles_are_refused(store, conn):
    a = await hc.create_entry(store, conn, slug="a", guid=GUID_A)
    b = await hc.create_entry(store, conn, slug="b", guid=GUID_B)
    c = await hc.create_entry(store, conn, slug="c", guid="aaaaaaaa-0000-4000-8000-000000000003")
    await hc.add_reference(store, conn, "a", b.own("scene")[0], "scene")
    await hc.add_reference(store, conn, "b", c.own("scene")[0], "scene")
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "c", a.own("scene")[0], "scene")
    assert err.value.code == "reference_cycle"


async def test_a_diamond_is_not_a_cycle(store, conn):
    top = await hc.create_entry(store, conn, slug="top", guid=GUID_A)
    left = await hc.create_entry(store, conn, slug="left", guid=GUID_B)
    right = await hc.create_entry(store, conn, slug="right", guid="aaaaaaaa-0000-4000-8000-000000000003")
    base = await hc.create_entry(store, conn, slug="base", guid="bbbbbbbb-0000-4000-8000-000000000004")
    for holon, target in (("top", left), ("top", right), ("left", base), ("right", base)):
        await hc.add_reference(store, conn, holon, target.own("scene")[0], "scene")
    assert top.holon  # constructed without a refusal


@pytest.mark.parametrize("role", ["", "bogus"])
async def test_add_reference_refuses_unknown_roles(store, conn, role):
    await two_holons(store, conn)
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "child", "urn:g:somewhere", role)
    assert err.value.code == "bad_role"


@pytest.mark.parametrize("graph", ["", "no colon", "urn:g:<bad>"])
async def test_add_reference_refuses_unusable_graph_iris(store, conn, graph):
    await two_holons(store, conn)
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "child", graph, "shape")
    assert err.value.code == "bad_iri"


@pytest.mark.parametrize("order", [0, -1, True])
async def test_add_reference_refuses_a_bad_order(store, conn, order):
    await two_holons(store, conn)
    with pytest.raises(hc.CatalogError) as err:
        await hc.add_reference(store, conn, "child", "urn:g:somewhere", "shape", order=order)
    assert err.value.code == "bad_order"


async def test_remove_reference(store, conn):
    parent, _ = await two_holons(store, conn)
    ref = await hc.add_reference(store, conn, "child", parent.own("scene")[0], "scene")
    await hc.remove_reference(store, conn, "child", ref.iri)
    assert (await hc.resolve(store, conn, "child")).references == ()
    with pytest.raises(hc.CatalogError) as err:
        await hc.remove_reference(store, conn, "child", ref.iri)
    assert (err.value.code, err.value.status) == ("no_such_reference", 404)


async def test_reference_node_ids_are_not_reused_after_removal(store, conn):
    parent, _ = await two_holons(store, conn)
    scene = parent.own("scene")[0]
    first = await hc.add_reference(store, conn, "child", scene, "scene")
    second = await hc.add_reference(store, conn, "child", scene, "event")
    await hc.remove_reference(store, conn, "child", first.iri)
    third = await hc.add_reference(store, conn, "child", scene, "fluent")
    assert len({first.iri, second.iri, third.iri}) == 3


# --- the catalog SHACL shapes ---------------------------------------------------

pyshacl = pytest.importorskip("pyshacl", reason="pyshacl is needed to run the catalog shapes")


def conforms(data: str) -> tuple[bool, str]:
    shapes = Graph().parse(SHAPES, format="turtle")
    ok, _, text = pyshacl.validate(Graph().parse(data=data, format="turtle"), shacl_graph=shapes)
    return ok, text


PREFIXES = f"@prefix holon: <{HOLON}> .\n@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"


def entry_ttl(holon, slug, **graphs):
    lines = [f'<{holon}> a holon:CatalogEntry ; holon:slug "{slug}"']
    for pred, iri in graphs.items():
        lines.append(f"  ; holon:{pred} <{iri}>")
    return "\n".join(lines) + " .\n"


def test_a_well_formed_catalog_conforms():
    data = PREFIXES + entry_ttl("urn:holon:a-1", "a", hasSceneGraph="urn:g:a:1")
    data += entry_ttl("urn:holon:b-1", "b", hasSceneGraph="urn:g:b:1", hasShapeGraph="urn:g:b:s1")
    assert conforms(data)[0]


def test_the_bridge_written_shape_of_an_entry_conforms():
    data = PREFIXES + f"""
<urn:holon:t-1> a holon:CatalogEntry ; holon:slug "t" ; rdfs:label "T" ;
    holon:hasSceneGraph <urn:holon:t-1:g:scene:1> ;
    holon:hasEventGraph <urn:holon:t-1:g:event:1> .
<urn:holon:t-1:g:scene:1> a holon:HolonGraph ; holon:graphOrder 1 ; holon:graphStatus "active" .
<urn:holon:t-1:g:event:1> a holon:HolonGraph ; holon:graphOrder 1 ; holon:graphStatus "retired" .
<urn:holon:t-1> holon:references <urn:holon:t-1:ref:1> .
<urn:holon:t-1:ref:1> a holon:GraphReference ;
    holon:referencedGraph <urn:g:shared> ; holon:inheritedRole "shape" ; holon:referenceOrder 1 .
"""
    assert conforms(data)[0]


def test_one_holon_may_declare_one_graph_under_two_roles():
    # The legacy event/fluent-over-one-graph shape (plan D8).
    data = PREFIXES + entry_ttl(
        "urn:holon:a-1", "a", hasSceneGraph="urn:g:a:1", hasEventGraph="urn:g:ev", hasFluentGraph="urn:g:ev"
    )
    assert conforms(data)[0]


def test_two_holons_may_not_own_the_same_graph():
    data = PREFIXES + entry_ttl("urn:holon:a-1", "a", hasSceneGraph="urn:g:shared")
    data += entry_ttl("urn:holon:b-1", "b", hasSceneGraph="urn:g:b:1", hasFluentGraph="urn:g:shared")
    ok, text = conforms(data)
    assert not ok and "at most one holon" in text


def test_an_evidence_graph_has_one_owner_and_can_be_referenced():
    data = PREFIXES + entry_ttl("urn:holon:a-1", "a", hasSceneGraph="urn:g:a:1", hasEvidenceGraph="urn:g:e")
    data += """
<urn:holon:b-1:ref:1> a holon:GraphReference ;
    holon:referencedGraph <urn:g:e> ; holon:inheritedRole "evidence" ; holon:referenceOrder 1 .
"""
    ok, text = conforms(data)
    assert ok, text
    data += entry_ttl("urn:holon:b-1", "b", hasSceneGraph="urn:g:b:1", hasEvidenceGraph="urn:g:e")
    ok, text = conforms(data)
    assert not ok and "at most one holon" in text


@pytest.mark.parametrize("slug", ["Bad Slug", "UPPER", "-lead", "a--b"])
def test_a_bad_slug_is_rejected(slug):
    ok, _ = conforms(PREFIXES + entry_ttl("urn:holon:a-1", slug, hasSceneGraph="urn:g:a:1"))
    assert not ok


def test_an_entry_without_a_scene_graph_is_rejected():
    ok, text = conforms(PREFIXES + entry_ttl("urn:holon:a-1", "a", hasShapeGraph="urn:g:a:s"))
    assert not ok and "scene graph" in text


def test_a_graph_with_a_bad_status_or_order_is_rejected():
    base = PREFIXES + entry_ttl("urn:holon:a-1", "a", hasSceneGraph="urn:g:a:1")
    assert not conforms(base + '<urn:g:a:1> a holon:HolonGraph ; holon:graphOrder 1 ; holon:graphStatus "gone" .')[0]
    assert not conforms(base + '<urn:g:a:1> a holon:HolonGraph ; holon:graphOrder 0 ; holon:graphStatus "active" .')[0]


def test_a_reference_with_an_unknown_role_is_rejected():
    data = PREFIXES + """
<urn:holon:a-1:ref:1> a holon:GraphReference ;
    holon:referencedGraph <urn:g:x> ; holon:inheritedRole "bogus" .
"""
    assert not conforms(data)[0]


def test_a_plain_holon_is_none_of_the_catalogs_business():
    # Bundled shapes apply dataset-wide. If these targeted holon:Holon, every
    # existing holon in every existing dataset would suddenly need a slug and
    # a scene graph. They target holon:CatalogEntry instead.
    data = PREFIXES + '<urn:ds:thing> a holon:Holon ; rdfs:label "Just a holon" .'
    assert conforms(data)[0]


def test_the_shapes_never_target_holon_holon():
    text = SHAPES.read_text(encoding="utf-8")
    assert "sh:targetClass holon:Holon " not in text and "sh:targetClass holon:Holon;" not in text
    assert "sh:targetClass holon:CatalogEntry" in text


def test_the_shapes_are_bundled_into_new_datasets():
    assert "catalog.ttl" in dataset_create.BUNDLED_SHAPES
    assert SHAPES.is_file()
    for name in dataset_create.BUNDLED_SHAPES:
        Graph().parse(Path(dataset_create.SHAPES_DIR) / name, format="turtle")


# --- the ACL guard --------------------------------------------------------------

EX_HOLONS = "urn:example:holons"
EX_CATALOG = "urn:example:catalog"
ALICE = "urn:example:person:alice"
ROOT = "urn:example:person:root"

ACL_FIXTURE = f"""
@prefix holon: <{HOLON}> .
<urn:example:role:admin> a holon:Role .
<{ALICE}> a holon:Person .
<{ROOT}> a holon:Person ; holon:hasRole <urn:example:role:admin> .
"""


def acl_query_fn(ds: Dataset):
    async def query_fn(sparql: str) -> dict:
        result = ds.query(sparql)
        if result.type == "ASK":
            return {"boolean": bool(result.askAnswer)}
        bindings = [
            {str(v): {"type": "uri", "value": str(row[v])} for v in result.vars if row[v] is not None}
            for row in result
        ]
        return {"results": {"bindings": bindings}}

    return query_fn


@pytest.fixture
def acl():
    ds = Dataset()
    ds.get_context(URIRef(EX_HOLONS)).parse(data=ACL_FIXTURE, format="turtle")
    return ds, acl_query_fn(ds)


@pytest.mark.parametrize("check", [check_write, check_replace])
async def test_an_admin_may_write_the_catalog(acl, check):
    _, query_fn = acl
    decision = await check(query_fn, EX_HOLONS, person=ROOT, target=EX_CATALOG)
    assert decision.allowed and decision.reason == "admin role bypass"


@pytest.mark.parametrize("check", [check_write, check_replace])
async def test_an_ordinary_person_may_not_write_the_catalog(acl, check):
    _, query_fn = acl
    decision = await check(query_fn, EX_HOLONS, person=ALICE, target=EX_CATALOG)
    assert not decision.allowed
    assert "catalog" in decision.reason


async def test_an_explicit_grant_does_not_open_the_catalog(acl):
    ds, query_fn = acl
    ds.get_context(URIRef(EX_HOLONS)).parse(
        data=(
            f"@prefix holon: <{HOLON}> .\n"
            f"<{EX_CATALOG}> holon:grantsWrite <{ALICE}> ; holon:grantsReplace <{ALICE}> ."
        ),
        format="turtle",
    )
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=EX_CATALOG)).allowed
    assert not (await check_replace(query_fn, EX_HOLONS, person=ALICE, target=EX_CATALOG)).allowed


async def test_other_graphs_are_unaffected_by_the_guard(acl):
    ds, query_fn = acl
    scene = "urn:example:scene"
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=scene)).allowed
    ds.get_context(URIRef(EX_HOLONS)).parse(
        data=f"@prefix holon: <{HOLON}> . <{scene}> holon:grantsWrite <{ALICE}> .", format="turtle"
    )
    decision = await check_write(query_fn, EX_HOLONS, person=ALICE, target=scene)
    assert decision.allowed and decision.reason == "explicit grantsWrite"


async def test_a_holon_graph_is_an_ordinary_graph_to_the_acl(acl):
    # Holon-level grants arrive in Phase 2. Until then a catalogued holon's
    # graphs are governed exactly as any other graph.
    _, query_fn = acl
    target = f"urn:holon:todo-{GUID_A}:g:scene:1"
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=target)).allowed
    assert (await check_write(query_fn, EX_HOLONS, person=ROOT, target=target)).allowed


# --- lint: one place mints holon graph IRIs ---------------------------------------


def test_only_conn_builds_holon_graph_iris():
    # Ownership is never parsed from an IRI, and the IRI shape is never rebuilt
    # by hand. Everything that needs a holon graph IRI asks Conn.holon_graph.
    package = Path(hc.__file__).parent
    offenders = [
        path.name
        for path in sorted(package.rglob("*.py"))
        if path.name != "conn.py" and ":g:" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


# --- holon-level grants -----------------------------------------------------------

BOB = "urn:example:person:bob"
HOLON_A = f"urn:holon:a-{GUID_A}"
HOLON_B = f"urn:holon:b-{GUID_B}"
A_SCENE = f"{HOLON_A}:g:scene:1"
A_EVENT = f"{HOLON_A}:g:event:1"
B_SCENE = f"{HOLON_B}:g:scene:1"

CATALOG_FIXTURE = f"""
@prefix holon: <{HOLON}> .
<{HOLON_A}> a holon:CatalogEntry ; holon:slug "a" ;
    holon:hasSceneGraph <{A_SCENE}> ; holon:hasEventGraph <{A_EVENT}> .
<{HOLON_B}> a holon:CatalogEntry ; holon:slug "b" ; holon:hasSceneGraph <{B_SCENE}> .
"""


@pytest.fixture
def catalogued(acl):
    ds, query_fn = acl
    ds.get_context(URIRef(EX_CATALOG)).parse(data=CATALOG_FIXTURE, format="turtle")
    return ds, query_fn


def grant(ds, subject, predicate, person=ALICE):
    ds.get_context(URIRef(EX_HOLONS)).parse(
        data=f"@prefix holon: <{HOLON}> . <{subject}> holon:{predicate} <{person}> .", format="turtle"
    )


async def test_a_holon_level_write_grant_covers_every_graph_the_holon_owns(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsWrite")
    for target in (A_SCENE, A_EVENT):
        decision = await check_write(query_fn, EX_HOLONS, person=ALICE, target=target)
        assert decision.allowed and decision.reason == "holon-level grantsWrite"
        assert decision.matched_grant == HOLON_A


async def test_a_holon_level_grant_stops_at_the_holons_own_graphs(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsWrite")
    for target in (B_SCENE, "urn:example:scene", "urn:example:events"):
        assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=target)).allowed


async def test_a_holon_level_grant_belongs_to_the_person_it_names(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsWrite", person=BOB)
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=A_SCENE)).allowed
    assert (await check_write(query_fn, EX_HOLONS, person=BOB, target=A_SCENE)).allowed


async def test_a_holon_level_write_grant_does_not_imply_replace(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsWrite")
    assert not (await check_replace(query_fn, EX_HOLONS, person=ALICE, target=A_SCENE)).allowed
    grant(ds, HOLON_A, "grantsReplace")
    decision = await check_replace(query_fn, EX_HOLONS, person=ALICE, target=A_SCENE)
    assert decision.allowed and decision.reason == "holon-level grantsReplace"


async def test_a_holon_level_replace_grant_does_not_imply_write(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsReplace")
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=A_SCENE)).allowed


async def test_a_graph_added_later_is_covered_without_a_new_grant(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsWrite")
    later = f"{HOLON_A}:g:scene:2"
    ds.get_context(URIRef(EX_CATALOG)).parse(
        data=f"@prefix holon: <{HOLON}> . <{HOLON_A}> holon:hasSceneGraph <{later}> .", format="turtle"
    )
    assert (await check_write(query_fn, EX_HOLONS, person=ALICE, target=later)).allowed


async def test_a_per_graph_grant_still_wins_and_keeps_its_reason(catalogued):
    ds, query_fn = catalogued
    grant(ds, A_SCENE, "grantsWrite")
    grant(ds, HOLON_A, "grantsWrite")
    decision = await check_write(query_fn, EX_HOLONS, person=ALICE, target=A_SCENE)
    assert decision.allowed and decision.reason == "explicit grantsWrite"


async def test_a_holon_grant_cannot_be_used_to_reach_the_catalog_itself(catalogued):
    ds, query_fn = catalogued
    grant(ds, HOLON_A, "grantsWrite")
    grant(ds, HOLON_A, "grantsReplace")
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=EX_CATALOG)).allowed
    assert not (await check_replace(query_fn, EX_HOLONS, person=ALICE, target=EX_CATALOG)).allowed


async def test_a_grant_on_an_uncatalogued_iri_is_just_an_ordinary_grant(acl):
    # No catalog at all: a grant that happens to look like a holon IRI covers
    # nothing but that exact IRI, as before.
    ds, query_fn = acl
    grant(ds, HOLON_A, "grantsWrite")
    assert not (await check_write(query_fn, EX_HOLONS, person=ALICE, target=A_SCENE)).allowed
    assert (await check_write(query_fn, EX_HOLONS, person=ALICE, target=HOLON_A)).allowed


def test_read_access_is_restricted_or_absent():
    base = PREFIXES + entry_ttl("urn:holon:r-1", "r", hasSceneGraph="urn:g:r:1")
    assert conforms(base + "<urn:holon:r-1> holon:readAccess holon:Restricted .\n")[0]
    ok, text = conforms(base + "<urn:holon:r-1> holon:readAccess holon:Open .\n")
    assert not ok and "holon:readAccess" in text
