"""Holon-scoped queries, the holon read gate, and holon export (catalog Phase 5).

``ScopedStore`` emulates what the SPARQL Protocol asks of a store: when a request
carries ``default_graphs`` and ``named_graphs`` the query runs against a dataset made of
exactly those graphs (default graph = their merge, ``GRAPH <g>`` over any other graph
matches nothing). It is a stand-in for Fuseki's behaviour, not a test of it; the live
check is ``test_holon_scope_live.py``, skipped unless a Fuseki is configured.
"""

from __future__ import annotations

import json
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Dataset, Literal, URIRef

from holonbridge import acl
from holonbridge import export as export_mod
from holonbridge import holon_catalog as hc
from holonbridge.acl import Animus
from holonbridge.config import Settings
from holonbridge.conn import Conn
from holonbridge.deps import get_client, get_personas, require_animus, require_conn
from holonbridge.fuseki import dataset_params
from holonbridge.persona_state import PersonaStore
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import dataset_export, holon_routes
from holonbridge.routes import sparql as sparql_routes

from ._identity import PERSON_IRI
from ._rdfstore import RdfStore

CONN = Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")
EX = "urn:ex:"
GUID_A = "11111111-2222-4333-8444-555555555555"
GUID_B = "66666666-7777-4888-8999-aaaaaaaaaaaa"
SHARED_ONTOLOGY = "urn:ex:shared-ontology"
OUTSIDE = "urn:ex:outside"
THING = f"{EX}Thing"
PERSON = PERSON_IRI


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


class ScopedStore(RdfStore):
    def __init__(self) -> None:
        super().__init__()
        self.scopes: list[dict] = []

    async def select(self, conn, query, *, default_graph=None, default_graphs=None, named_graphs=None):
        if default_graphs is None and named_graphs is None:
            return await super().select(conn, query, default_graph=default_graph)
        self.scopes.append({"default": list(default_graphs or []), "named": list(named_graphs or [])})
        view = Dataset(default_union=False)
        for iri in named_graphs or ():
            for triple in self.ds.graph(URIRef(iri)):
                view.graph(URIRef(iri)).add(triple)
        for iri in default_graphs or ():
            for triple in self.ds.graph(URIRef(iri)):
                view.default_context.add(triple)
        result = view.query(query)
        if result.type == "ASK":
            return {"boolean": bool(result.askAnswer)}
        return json.loads(result.serialize(format="json"))


def _add(store, graph: str, s: str, o: str = THING) -> None:
    store.ds.graph(URIRef(graph)).add(
        (URIRef(s), URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), URIRef(o))
    )


async def _world():
    store = ScopedStore()
    store.admin = True
    a = await hc.create_entry(store, CONN, slug="alpha", guid=GUID_A)
    b = await hc.create_entry(store, CONN, slug="beta", guid=GUID_B)
    await hc.add_reference(store, CONN, a.holon, SHARED_ONTOLOGY, "ontology")
    _add(store, a.own("scene")[0], f"{EX}a-scene")
    _add(store, a.own("event")[0], f"{EX}a-event")
    _add(store, SHARED_ONTOLOGY, f"{EX}shared")
    _add(store, b.own("scene")[0], f"{EX}b-scene")
    _add(store, OUTSIDE, f"{EX}outside")
    _add(store, CONN.scene_graph, f"{EX}dataset-wide")
    a = await hc.resolve(store, CONN, a.holon)
    b = await hc.resolve(store, CONN, b.holon)
    store.admin = False
    return store, a, b


def _app(store, *, conn=CONN, tmp_path=None, settings=None):
    app = FastAPI()
    app.state.settings = settings or Settings()
    app.include_router(sparql_routes.router)
    app.include_router(catalog_routes.router)
    app.include_router(holon_routes.router)
    app.include_router(dataset_export.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON, real_person=PERSON)

    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    if tmp_path is not None:
        app.dependency_overrides[get_personas] = lambda: PersonaStore(tmp_path / "personas.json")
    return TestClient(app)


def _subjects(resp) -> set[str]:
    return {b["s"]["value"] for b in resp.json()["results"]["bindings"]}


SELECT_DEFAULT = f"SELECT ?s WHERE {{ ?s a <{THING}> }}"


# --- dataset parameters -----------------------------------------------------------


def test_dataset_params_repeat_each_graph_and_keep_the_single_form():
    assert dataset_params() == ""
    assert dataset_params("urn:g:1") == "default-graph-uri=urn%3Ag%3A1"
    assert (
        dataset_params(None, default_graphs=["urn:a", "urn:b"], named_graphs=["urn:a", "urn:c"])
        == "default-graph-uri=urn%3Aa&default-graph-uri=urn%3Ab&named-graph-uri=urn%3Aa&named-graph-uri=urn%3Ac"
    )


async def test_the_client_puts_the_dataset_on_the_url(monkeypatch):
    import httpx

    from holonbridge.fuseki import FusekiClient

    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"head": {"vars": []}, "results": {"bindings": []}})

    client = FusekiClient()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    await client.select(CONN, "SELECT * WHERE {}", default_graphs=["urn:a"], named_graphs=["urn:a", "urn:b"])
    await client.select(CONN, "SELECT * WHERE {}")
    assert seen[0].endswith("?default-graph-uri=urn%3Aa&named-graph-uri=urn%3Aa&named-graph-uri=urn%3Ab")
    assert "?" not in seen[1]
    await client.aclose()


# --- scope_graphs -----------------------------------------------------------------


async def test_a_holons_scope_is_its_own_active_graphs_then_its_references():
    store, a, b = await _world()
    assert set(a.scope_graphs()) == {*a.own("scene"), *a.own("event"), *a.own("fluent"), *a.own("report"), SHARED_ONTOLOGY}
    assert a.scope_graphs()[-1] == SHARED_ONTOLOGY
    assert not set(a.scope_graphs()) & set(b.scope_graphs())
    await hc.retire_graph(store, CONN, a.own("event")[0])
    a2 = await hc.resolve(store, CONN, a.holon)
    assert a.own("event")[0] not in a2.scope_graphs()


# --- scoped queries ---------------------------------------------------------------


def test_a_scoped_query_sees_the_holons_graphs_and_nothing_else():
    import asyncio

    store, a, b = asyncio.run(_world())
    http = _app(store)
    resp = http.post("/sparql/select", json={"query": SELECT_DEFAULT, "holon": "alpha"})
    assert resp.status_code == 200, resp.text
    assert _subjects(resp) == {f"{EX}a-scene", f"{EX}a-event", f"{EX}shared"}
    assert store.scopes[-1]["named"] == list(a.scope_graphs())


def test_naming_a_graph_outside_the_holon_matches_nothing():
    import asyncio

    store, a, b = asyncio.run(_world())
    http = _app(store)
    q = f"SELECT ?s WHERE {{ GRAPH <{OUTSIDE}> {{ ?s a <{THING}> }} }}"
    resp = http.post("/sparql/select", json={"query": q, "holon": "alpha"})
    assert resp.status_code == 200 and _subjects(resp) == set()
    q = f"SELECT ?s WHERE {{ GRAPH <{b.own('scene')[0]}> {{ ?s a <{THING}> }} }}"
    resp = http.post("/sparql/select", json={"query": q, "holon": "alpha"})
    assert resp.status_code == 200 and _subjects(resp) == set()


def test_an_unscoped_query_is_unchanged():
    import asyncio

    store, a, b = asyncio.run(_world())
    http = _app(store)
    resp = http.post("/sparql/select", json={"query": SELECT_DEFAULT})
    assert resp.status_code == 200
    assert not store.scopes  # no dataset parameters were sent


def test_graph_with_holon_must_be_one_of_the_holons_graphs():
    import asyncio

    store, a, b = asyncio.run(_world())
    http = _app(store)
    resp = http.post("/sparql/select", json={"query": SELECT_DEFAULT, "holon": "alpha", "graph": OUTSIDE})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "graph_outside_holon"
    resp = http.post(
        "/sparql/select", json={"query": SELECT_DEFAULT, "holon": "alpha", "graph": a.own("scene")[0]}
    )
    assert resp.status_code == 200 and _subjects(resp) == {f"{EX}a-scene"}
    assert store.scopes[-1]["named"] == list(a.scope_graphs())  # the rest stays nameable


def test_an_unknown_holon_is_a_404_and_runs_nothing():
    import asyncio

    store, a, b = asyncio.run(_world())
    http = _app(store)
    resp = http.post("/sparql/select", json={"query": SELECT_DEFAULT, "holon": "nope"})
    assert resp.status_code == 404 and resp.json()["detail"]["error"] == "unknown_holon"
    assert not store.scopes


def test_a_store_that_cannot_scope_refuses_rather_than_running_dataset_wide():
    import asyncio

    store, a, b = asyncio.run(_world())
    fluree = Conn(base_url="http://localhost:8090", dataset="rt", overridden=False, bank_name="local", store_kind="fluree")
    http = _app(store, conn=fluree)
    resp = http.post("/sparql/select", json={"query": SELECT_DEFAULT, "holon": "alpha"})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "holon_scope_unsupported"
    assert not store.scopes


def test_construct_is_scoped_too():
    import asyncio

    store, a, b = asyncio.run(_world())
    seen: list[dict] = []

    async def construct(conn, query, *, default_graph=None, timeout=None, accept=None, default_graphs=None, named_graphs=None):
        seen.append({"default": default_graphs, "named": named_graphs, "default_graph": default_graph})
        return "@prefix ex: <urn:ex:> ."

    store.construct = construct
    http = _app(store)
    q = f"CONSTRUCT {{ ?s a <{THING}> }} WHERE {{ ?s a <{THING}> }}"
    assert http.post("/sparql/construct", json={"query": q, "holon": "alpha"}).status_code == 200
    assert http.post("/sparql/construct", json={"query": q}).status_code == 200
    assert tuple(seen[0]["named"]) == a.scope_graphs() and tuple(seen[0]["default"]) == a.scope_graphs()
    assert seen[1] == {"default": None, "named": None, "default_graph": None}


# --- read gate --------------------------------------------------------------------


def _grant_read(store, holon: str, person: str = PERSON) -> None:
    store.ds.graph(URIRef(CONN.holons_graph)).add(
        (URIRef(holon), URIRef("https://w3id.org/holon/grantsRead"), URIRef(person))
    )


def _scoped(http, holon="alpha", query=SELECT_DEFAULT):
    return http.post("/sparql/select", json={"query": query, "holon": holon})


def _named(graph: str) -> str:
    return f"SELECT ?s WHERE {{ GRAPH <{graph}> {{ ?s a <{THING}> }} }}"


async def test_a_holon_is_open_unless_it_is_restricted():
    store, a, b = await _world()
    http = _app(store)
    assert not a.restricted
    assert _scoped(http).status_code == 200
    assert http.post("/sparql/select", json={"query": _named(a.own("scene")[0])}).status_code == 200


async def test_a_restricted_holon_refuses_a_caller_it_has_not_granted():
    store, a, b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    http = _app(store)
    scoped = _scoped(http)
    assert scoped.status_code == 403 and "restricted holon" in scoped.json()["detail"]
    named = http.post("/sparql/select", json={"query": _named(a.own("scene")[0])})
    assert named.status_code == 403
    # a holon beside it stays open
    assert _scoped(http, "beta").status_code == 200


async def test_a_holon_level_grant_opens_a_restricted_holon():
    store, a, b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    _grant_read(store, a.holon)
    http = _app(store)
    assert _scoped(http).status_code == 200
    assert http.post("/sparql/select", json={"query": _named(a.own("event")[0])}).status_code == 200
    # a grant to someone else does not
    store.ds.graph(URIRef(CONN.holons_graph)).remove((None, None, None))
    _grant_read(store, a.holon, "urn:ex:person:other")
    assert _scoped(http).status_code == 403


async def test_an_administrator_reads_a_restricted_holon():
    store, a, b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    store.admin = True
    assert _scoped(_app(store)).status_code == 200


async def test_a_read_delegation_naming_the_graph_opens_it(monkeypatch):
    store, a, b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    asked: list[str] = []

    async def find(query_fn, holons_graph, *, delegate, permission, target):
        asked.append(target)
        return [object()] if target == a.own("scene")[0] else []

    monkeypatch.setattr(acl.delegation, "find_delegation", find)
    http = _app(store)
    assert http.post("/sparql/select", json={"query": _named(a.own("scene")[0])}).status_code == 200
    assert http.post("/sparql/select", json={"query": _named(a.own("event")[0])}).status_code == 403
    assert asked == [a.own("scene")[0], a.own("event")[0]]


async def test_the_gate_reads_the_catalog_fresh_so_a_change_applies_at_once():
    store, a, b = await _world()
    http = _app(store)
    assert _scoped(http).status_code == 200
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    assert _scoped(http).status_code == 403
    await hc.set_read_access(store, CONN, "alpha", restricted=False)
    assert _scoped(http).status_code == 200


async def test_a_reference_into_a_restricted_holon_does_not_open_it():
    store, a, b = await _world()
    # alpha references one of beta's graphs; beta is restricted and has not granted the caller
    await hc.add_reference(store, CONN, a.holon, b.own("scene")[0], "scene")
    await hc.set_read_access(store, CONN, "beta", restricted=True)
    http = _app(store)
    resp = _scoped(http)
    assert resp.status_code == 403 and b.holon in resp.json()["detail"]
    _grant_read(store, b.holon)
    assert _scoped(http).status_code == 200


async def test_the_gate_does_nothing_for_graphs_no_holon_owns():
    store, a, b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    assert await acl.holon_read_gate(_query_fn(store), CONN.holons_graph, person=PERSON, graphs=[OUTSIDE, CONN.scene_graph]) is None
    assert await acl.holon_read_gate(_query_fn(store), CONN.holons_graph, person=PERSON, graphs=[]) is None


def _query_fn(store):
    async def query_fn(q: str) -> dict:
        return await store.select(CONN, q)

    return query_fn


async def test_get_holon_is_gated_too(tmp_path):
    store, a, b = await _world()
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    http = _app(store, tmp_path=tmp_path)
    assert http.get("/holon", params={"iri": "alpha"}).status_code == 403
    _grant_read(store, a.holon)
    assert http.get("/holon", params={"iri": "alpha"}).status_code == 200


# --- the catalog route and flag ---------------------------------------------------


def test_read_access_is_an_administrator_change():
    import asyncio

    store, a, b = asyncio.run(_world())
    http = _app(store)
    resp = http.post("/catalog/holon/alpha/read-access", json={"restricted": True})
    assert resp.status_code == 403
    store.admin = True
    resp = http.post("/catalog/holon/alpha/read-access", json={"restricted": True})
    assert resp.status_code == 200 and resp.json() == {"holon": a.holon, "restricted": True}
    assert http.get("/catalog/holon/alpha").json()["restricted"] is True
    resp = http.post("/catalog/holon/alpha/read-access", json={"restricted": False})
    assert resp.json()["restricted"] is False
    assert http.get("/catalog/holon/alpha").json()["restricted"] is False


def test_read_access_on_an_unknown_holon_is_a_404():
    store = ScopedStore()
    store.admin = True
    resp = _app(store).post("/catalog/holon/nope/read-access", json={"restricted": True})
    assert resp.status_code == 404


async def test_a_holon_can_be_created_restricted():
    store = ScopedStore()
    store.admin = True
    entry = await hc.create_entry(store, CONN, slug="closed", restricted=True)
    assert entry.restricted
    resp = _app(store).post("/catalog/holon", json={"slug": "closed-too", "restricted": True})
    assert resp.status_code == 201 and resp.json()["restricted"] is True


async def test_setting_the_flag_twice_leaves_one_triple():
    store = ScopedStore()
    store.admin = True
    entry = await hc.create_entry(store, CONN, slug="closed")
    for _ in range(2):
        await hc.set_read_access(store, CONN, "closed", restricted=True)
    flags = list(store.ds.graph(URIRef(CONN.catalog_graph)).objects(URIRef(entry.holon), URIRef(hc.READ_ACCESS)))
    assert flags == [URIRef(hc.READ_RESTRICTED)]
    await hc.set_read_access(store, CONN, "closed", restricted=False)
    assert not list(store.ds.graph(URIRef(CONN.catalog_graph)).objects(URIRef(entry.holon), URIRef(hc.READ_ACCESS)))


# --- export -----------------------------------------------------------------------


class _ExportStore(ScopedStore):
    async def get_graph_ntriples(self, conn, iri):
        graph = self.ds.default_context if iri is None else self.ds.graph(URIRef(iri))
        return graph.serialize(format="nt")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    # one export a second, so ids stay distinct and ordered (retention sorts by id)
    from datetime import datetime as real, timedelta, timezone

    clock = {"t": real(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)}

    class Ticking(real):
        @classmethod
        def now(cls, tz=None):
            clock["t"] += timedelta(seconds=1)
            return clock["t"]

    monkeypatch.setattr(export_mod, "datetime", Ticking)
    return Settings(snapshot_dir=tmp_path / "snaps", snapshot_keep=2)


async def _export_world():
    store = _ExportStore()
    store.admin = True
    a = await hc.create_entry(store, CONN, slug="alpha", guid=GUID_A)
    await hc.add_reference(store, CONN, a.holon, SHARED_ONTOLOGY, "ontology")
    _add(store, a.own("scene")[0], f"{EX}a-scene")
    _add(store, a.own("fluent")[0], f"{EX}a-fluent")
    _add(store, SHARED_ONTOLOGY, f"{EX}shared")
    _add(store, CONN.scene_graph, f"{EX}dataset-wide")
    store.ds.default_context.add((URIRef(f"{EX}d"), URIRef(f"{EX}p"), Literal("default")))
    return store, await hc.resolve(store, CONN, a.holon)


def _manifest(settings, export_id) -> dict:
    path = export_mod.export_path(settings, CONN.dataset, export_id)
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("manifest.json"))


async def test_a_holon_export_holds_only_the_graphs_the_holon_owns(settings):
    store, a = await _export_world()
    done = await export_mod.take_export(store, CONN, settings, by=PERSON, holon=a)
    manifest = _manifest(settings, done.id)
    assert {g["iri"] for g in manifest["graphs"]} == {a.own("scene")[0], a.own("fluent")[0]}
    assert None not in {g["iri"] for g in manifest["graphs"]}  # no default graph
    assert manifest["holon"]["iri"] == a.holon and manifest["holon"]["slug"] == "alpha"
    assert [r["graph"] for r in manifest["holon"]["references"]] == [SHARED_ONTOLOGY]
    assert done.holon == a.holon
    with zipfile.ZipFile(export_mod.export_path(settings, CONN.dataset, done.id)) as zf:
        trig = zf.read(manifest["file"]).decode()
    assert "a-scene" in trig and "shared" not in trig and "dataset-wide" not in trig


async def test_a_dataset_export_is_unchanged(settings):
    store, a = await _export_world()
    done = await export_mod.take_export(store, CONN, settings, by=PERSON)
    manifest = _manifest(settings, done.id)
    assert "holon" not in manifest and done.holon is None
    assert any(g["iri"] is None for g in manifest["graphs"])


async def test_a_holon_with_nothing_in_the_store_is_not_exported(settings):
    store = _ExportStore()
    store.admin = True
    empty = await hc.create_entry(store, CONN, slug="empty")
    _add(store, CONN.scene_graph, f"{EX}dataset-wide")
    with pytest.raises(export_mod.SnapshotError) as err:
        await export_mod.take_export(store, CONN, settings, by=PERSON, holon=empty)
    assert err.value.code == "nothing_to_export" and err.value.status == 409


async def test_holon_exports_never_push_out_the_dataset_export(settings):
    store, a = await _export_world()
    whole = await export_mod.take_export(store, CONN, settings, by=PERSON)
    for n in range(4):
        # distinct ids: take_export numbers a repeat within the second
        await export_mod.take_export(store, CONN, settings, by=PERSON, holon=a)
    ids = export_mod.export_ids(settings, CONN.dataset)
    assert whole.id in ids
    holon_ids = [i for i in ids if _manifest(settings, i).get("holon")]
    assert len(holon_ids) == 2  # SNAPSHOT_KEEP, counted for holon exports on their own


async def test_a_dataset_export_never_pushes_out_a_holon_export(settings):
    store, a = await _export_world()
    mine = await export_mod.take_export(store, CONN, settings, by=PERSON, holon=a)
    for _ in range(4):
        await export_mod.take_export(store, CONN, settings, by=PERSON)
    assert mine.id in export_mod.export_ids(settings, CONN.dataset)


async def test_the_export_listing_names_the_holon(settings):
    store, a = await _export_world()
    await export_mod.take_export(store, CONN, settings, by=PERSON, holon=a)
    rows = export_mod.list_exports(settings, CONN.dataset)
    assert rows[0]["holon"] == a.holon


async def test_the_export_route_takes_a_holon_and_404s_an_unknown_one(settings):
    store, a = await _export_world()
    http = _app(store, settings=settings)
    resp = http.post("/admin/dataset/export", json={"holon": "alpha"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["holon"] == a.holon and resp.json()["graphs"] == 2
    assert http.post("/admin/dataset/export", json={"holon": "nope"}).status_code == 404


async def test_the_export_route_is_still_admin_only(settings):
    store, a = await _export_world()
    store.admin = False
    resp = _app(store, settings=settings).post("/admin/dataset/export", json={"holon": "alpha"})
    assert resp.status_code == 403


# --- MCP ----------------------------------------------------------------------------


async def test_mcp_sends_holon_only_when_it_is_set(monkeypatch):
    from holonbridge_mcp.tools import catalog as catalog_tools
    from holonbridge_mcp.tools import core, datasets

    seen: list[dict] = []

    async def fake_call(method, path, *, json_body=None, **kw):
        seen.append({"path": path, "body": json_body})
        return {}

    for module in (core, datasets, catalog_tools):
        monkeypatch.setattr(module, "_call", fake_call)
    await core.sparql_select("SELECT * WHERE {}")
    await core.sparql_select("SELECT * WHERE {}", holon="alpha")
    await core.sparql_construct("CONSTRUCT {} WHERE {}", holon="alpha")
    await datasets.export_dataset()
    await datasets.export_dataset(holon="alpha")
    await catalog_tools.create_catalog_holon("x")
    await catalog_tools.create_catalog_holon("x", restricted=True)
    await catalog_tools.set_holon_read_access("x", True)
    assert "holon" not in seen[0]["body"] and seen[1]["body"]["holon"] == "alpha"
    assert seen[2]["body"]["holon"] == "alpha"
    assert "holon" not in seen[3]["body"] and seen[4]["body"]["holon"] == "alpha"
    assert "restricted" not in seen[5]["body"] and seen[6]["body"]["restricted"] is True
    assert seen[7]["path"].endswith("/read-access") and seen[7]["body"] == {"restricted": True}


# --- evidence graphs --------------------------------------------------------------

EVIDENCE_THING = f"{EX}a-claim"


async def _evidence_world():
    """alpha has an evidence graph of its own and references beta's."""
    store = ScopedStore()
    store.admin = True
    roles = (*hc.DEFAULT_ROLES, "evidence")
    a = await hc.create_entry(store, CONN, slug="alpha", guid=GUID_A, roles=roles)
    b = await hc.create_entry(store, CONN, slug="beta", guid=GUID_B, roles=roles)
    await hc.add_reference(store, CONN, a.holon, b.own("evidence")[0], "evidence")
    _add(store, a.own("scene")[0], f"{EX}a-scene")
    _add(store, a.own("evidence")[0], EVIDENCE_THING)
    _add(store, b.own("evidence")[0], f"{EX}b-claim")
    a = await hc.resolve(store, CONN, a.holon)
    b = await hc.resolve(store, CONN, b.holon)
    store.admin = False
    return store, a, b


async def test_evidence_is_in_the_scope_but_not_in_the_default_reading():
    _store, a, b = await _evidence_world()
    evidence = {a.own("evidence")[0], b.own("evidence")[0]}
    assert evidence <= set(a.scope_graphs())
    assert set(a.scope_graphs()) - set(a.default_graphs()) == evidence
    assert a.own("evidence")[0] == f"{a.holon}:g:evidence:1"


async def test_a_holon_without_evidence_reads_its_whole_scope():
    _store, a, _b = await _world()
    assert a.default_graphs() == a.scope_graphs()


async def test_a_holon_query_reads_evidence_only_when_it_names_it():
    store, a, b = await _evidence_world()
    http = _app(store)
    assert _subjects(_scoped(http)) == {f"{EX}a-scene"}
    # named, whether the holon owns it or references it
    assert _subjects(_scoped(http, query=_named(a.own("evidence")[0]))) == {EVIDENCE_THING}
    assert _subjects(_scoped(http, query=_named(b.own("evidence")[0]))) == {f"{EX}b-claim"}
    resp = http.post(
        "/sparql/select",
        json={"query": SELECT_DEFAULT, "holon": "alpha", "graph": a.own("evidence")[0]},
    )
    assert _subjects(resp) == {EVIDENCE_THING}


async def test_a_restricted_holons_evidence_is_still_gated():
    store, _a, b = await _evidence_world()
    store.admin = True
    await hc.set_read_access(store, CONN, b.holon, restricted=True)
    store.admin = False
    # alpha's scope includes beta's evidence, so the gate applies although the query
    # would not have read it by default
    assert _scoped(_app(store)).status_code == 403
