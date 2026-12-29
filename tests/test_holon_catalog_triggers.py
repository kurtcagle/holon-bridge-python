"""Per-holon triggers (holon catalog, Phase 6c).

A holon's triggers live in the ``reactor`` graphs it owns (with its rules). They
fire only from graphs it owns -- an inherited trigger is listed but fires for its
owner -- resolve their condition and rule through the holon's merged registries,
read through the holon's scope, and write only into graphs the holon owns.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import RDF, URIRef

from holonbridge import holon_catalog as hc
from holonbridge import holon_registry as hr
from holonbridge import trigger_hook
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
from holonbridge.persona_state import PersonaStore
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import triggers as trig_routes
from holonbridge.trigger_registry import render_trigger_turtle
from holonbridge.triggers import (
    TRIGGER_STATE,
    clear_definer_cache,
    evaluate_all,
    evaluate_triggers,
    holons_with_reactors,
    list_candidates,
    load_holon_named_triggers,
    load_named_triggers,
)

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
    _register,
)

HB = "https://w3id.org/holonbridge/"
HEV = "https://w3id.org/holon/event/"
DATASET_TRIGGERS = CONN.graph("named-triggers")
DATASET_RULES = CONN.graph("named-rules")
DATASET_QUERIES = CONN.graph("named-queries")
SEEN = f"{EX}seen"
GUID_C = "99999999-aaaa-4bbb-8ccc-dddddddddddd"
THINGS = f"SELECT ?focus WHERE {{ ?focus a <{THING}> }}"
# One triple per focus: ``?this`` is bound by the trigger to the focus.
PER_FOCUS = f"CONSTRUCT {{ ?this <{SEEN}> true }} WHERE {{ ?this a <{THING}> }}"


@pytest.fixture(autouse=True)
def _fresh():
    hc._cache._entries.clear()
    clear_definer_cache()
    yield
    hc._cache._entries.clear()
    clear_definer_cache()


def _rule(store, graph: str, rule_id: str, target: str, construct: str = PER_FOCUS) -> None:
    from rdflib import Literal

    node = URIRef(f"{HB}rule/{rule_id}@{graph}")
    g = store.ds.graph(URIRef(graph))
    g.add((node, RDF.type, URIRef(f"{HB}NamedRule")))
    g.add((node, URIRef(f"{HB}id"), Literal(rule_id)))
    g.add((node, URIRef(f"{HB}construct"), Literal(construct)))
    g.add((node, URIRef(f"{HB}targetGraph"), URIRef(target)))
    g.add((node, URIRef(f"{HB}writeMode"), Literal("Append")))


def _trigger(
    store,
    graph: str,
    trigger_id: str,
    *,
    condition: str = "things",
    rule: str | None = "a-rule",
    review: bool = False,
    kind: str = "StateTrigger",
    status: str = "Active",
    armed_by: str | None = None,
    agent: str | None = None,
    iri: str | None = None,
) -> str:
    node = iri or f"{HEV}trigger/{trigger_id}@{graph}"
    store.add_turtle(
        graph,
        render_trigger_turtle(
            node=node,
            trigger_id=trigger_id,
            trigger_kind=kind,
            condition=condition,
            on_fire=None if agent else rule,
            review_required=review,
            status=status,
            label=None,
            description=None,
            watched_predicates=[],
            registered_at="2026-12-03T00:00:00+00:00",
            armed_by=armed_by,
            agent_endpoint=agent,
            agent_task="look into it" if agent else None,
        ),
    )
    return node


async def _world():
    """alpha: scene, reactor, named-query; references beta's reactor and named-query.
    beta: the same. gamma: a scene graph only. The dataset has its own triggers."""
    store = Store()
    store.admin = True
    roles = ("scene", "reactor", "named-query")
    a = await hc.create_entry(store, CONN, slug="alpha", guid=GUID_A, roles=roles)
    b = await hc.create_entry(store, CONN, slug="beta", guid=GUID_B, roles=roles)
    await hc.create_entry(store, CONN, slug="gamma", guid=GUID_C, roles=("scene",))
    await hc.add_reference(store, CONN, a.holon, b.own("reactor")[0], "reactor")
    await hc.add_reference(store, CONN, a.holon, b.own("named-query")[0], "named-query")
    a_scene, b_scene = a.own("scene")[0], b.own("scene")[0]
    a_react, b_react = a.own("reactor")[0], b.own("reactor")[0]

    _register(store, DATASET_QUERIES, "things", THINGS)
    _register(store, a.own("named-query")[0], "a-things", THINGS)
    _rule(store, a_react, "a-rule", a_scene)
    _rule(store, b_react, "b-rule", b_scene)
    _rule(store, DATASET_RULES, "ds-rule", CONN.scene_graph)

    _trigger(store, a_react, "a-trigger", condition="a-things", rule="a-rule")
    _trigger(store, b_react, "b-trigger", condition="things", rule="b-rule")
    _trigger(store, DATASET_TRIGGERS, "ds-trigger", condition="things", rule="ds-rule")

    _add_thing(store, a_scene, f"{EX}a-thing")
    _add_thing(store, b_scene, f"{EX}b-thing")
    _add_thing(store, CONN.scene_graph, f"{EX}dataset-thing")
    a = await hc.resolve(store, CONN, a.holon)
    b = await hc.resolve(store, CONN, b.holon)
    store.admin = False
    return store, a, b


def _written(store, graph: str) -> set[str]:
    return {str(s) for s in store.ds.graph(URIRef(graph)).subjects(URIRef(SEEN), None)}


def _ids(firings) -> list[str]:
    return sorted({f.trigger_id for f in firings})


def _app(store, tmp_path):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(trig_routes.router)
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


def _list_ids(resp) -> list[str]:
    return [t["id"] for t in resp.json()["triggers"]]


# --- which graphs ---------------------------------------------------------------------


async def test_the_merged_load_keeps_the_first_trigger_and_records_where_it_came_from():
    store, a, b = await _world()
    _trigger(store, a.own("reactor")[0], "shadowed", rule="a-rule")
    _trigger(store, b.own("reactor")[0], "shadowed", rule="b-rule")
    _trigger(store, DATASET_TRIGGERS, "shadowed", rule="ds-rule")
    view = await hr.registry_view(store, CONN, "alpha", "reactor")
    assert view.graphs == (a.own("reactor")[0], b.own("reactor")[0], DATASET_TRIGGERS)
    result = await load_holon_named_triggers(store, CONN, view.graphs)
    assert [t.id for t in result.triggers] == ["a-trigger", "b-trigger", "ds-trigger", "shadowed"]
    assert result.by_id("shadowed").on_fire_rule_id == "a-rule"
    assert result.by_id("b-trigger").registry == b.own("reactor")[0]
    assert len([w for w in result.warnings if "'shadowed'" in w]) == 2


async def test_a_plain_load_is_the_dataset_trigger_graph_alone():
    store, _a, _b = await _world()
    result = await load_named_triggers(store, CONN)
    assert [t.id for t in result.triggers] == ["ds-trigger"]
    assert result.triggers[0].registry == DATASET_TRIGGERS


# --- evaluating -----------------------------------------------------------------------


async def test_a_holon_evaluation_fires_only_its_own_triggers_over_its_own_scope():
    store, a, b = await _world()
    firings = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha")
    assert _ids(firings) == ["a-trigger"]
    assert {f.outcome for f in firings} == {"executed"}
    # alpha's scene graph was the only thing read, and the only thing written
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing"}
    assert _written(store, b.own("scene")[0]) == set() and _written(store, CONN.scene_graph) == set()
    assert all(set(s["named"]) == set(a.scope_graphs()) for s in store.scopes)
    assert any(s.get("construct") for s in store.scopes) and len(store.scopes) >= 2


async def test_evidence_reaches_a_trigger_only_when_its_condition_names_the_graph():
    store, a, _b = await _world()
    evidence = await hc.add_graph(store, CONN, a.holon, "evidence")
    _add_thing(store, evidence, f"{EX}a-claim")
    await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha")
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing"}
    # a write to the evidence graph still wakes the holon, so a trigger can watch it
    assert await holons_with_reactors(store, CONN, [evidence]) == [a.holon]
    _register(
        store,
        a.own("named-query")[0],
        "claims",
        f"SELECT ?focus WHERE {{ GRAPH <{evidence}> {{ ?focus a <{THING}> }} }}",
    )
    seen = f"CONSTRUCT {{ ?this <{SEEN}> true }} WHERE {{ GRAPH <{evidence}> {{ ?this a <{THING}> }} }}"
    _rule(store, a.own("reactor")[0], "claim-rule", a.own("scene")[0], seen)
    _trigger(store, a.own("reactor")[0], "claim-trigger", condition="claims", rule="claim-rule")
    await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha")
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing", f"{EX}a-claim"}


async def test_an_inherited_trigger_fires_for_its_owner_not_for_the_inheritor():
    store, a, b = await _world()
    assert "b-trigger" not in _ids(await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha"))
    firings = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="beta")
    assert _ids(firings) == ["b-trigger"] and {f.outcome for f in firings} == {"executed"}
    assert _written(store, b.own("scene")[0]) == {f"{EX}b-thing"}
    # the ledger is keyed by the owner's trigger node, so it cannot be fired twice
    again = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="beta")
    assert again == []


async def test_a_dataset_evaluation_is_unchanged_and_ignores_holon_triggers():
    store, a, b = await _world()
    firings = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE)
    assert _ids(firings) == ["ds-trigger"] and not store.scopes
    assert _written(store, CONN.scene_graph) >= {f"{EX}dataset-thing"}
    assert _written(store, a.own("scene")[0]) == set()


async def test_a_reviewed_holon_trigger_stages_a_candidate_for_the_holons_graph():
    store, a, _b = await _world()
    # not bound to the focus: what it derives depends only on what it is allowed to read
    _rule(store, a.own("reactor")[0], "all-things", a.own("scene")[0],
          f"CONSTRUCT {{ ?s <{SEEN}> true }} WHERE {{ ?s a <{THING}> }}")
    _trigger(store, a.own("reactor")[0], "reviewed", condition="a-things", rule="all-things", review=True)
    firings = await evaluate_triggers(
        store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=frozenset({"reviewed"})
    )
    assert [f.outcome for f in firings] == ["proposed"]
    candidates = await list_candidates(store, CONN)
    assert len(candidates) == 1
    turtle = candidates[0].turtle
    assert candidates[0].target_graph == a.own("scene")[0]
    # the proposal was computed over alpha's scope only, and nothing is written yet
    assert "a-thing" in turtle and "b-thing" not in turtle and "dataset-thing" not in turtle
    assert _written(store, a.own("scene")[0]) == set()


async def test_a_rule_aimed_outside_the_holon_fails_without_running_anything():
    store, a, b = await _world()
    _trigger(store, a.own("reactor")[0], "to-beta", condition="things", rule="b-rule")
    _trigger(store, a.own("reactor")[0], "to-dataset", condition="things", rule="ds-rule")
    store.scopes.clear()
    firings = await evaluate_triggers(
        store, CONN, kind=TRIGGER_STATE, holon="alpha",
        trigger_ids=frozenset({"to-beta", "to-dataset"}),
    )
    assert {f.trigger_id: f.outcome for f in firings} == {"to-beta": "failed", "to-dataset": "failed"}
    assert all("target_outside_holon" in f.detail for f in firings)
    assert not store.scopes  # the condition never ran
    assert _written(store, b.own("scene")[0]) == set() and _written(store, CONN.scene_graph) == set()


async def test_a_trigger_whose_rule_writes_to_a_retired_graph_is_refused():
    store, a, _b = await _world()
    store.admin = True
    extra = await hc.add_graph(store, CONN, "alpha", "scene")
    _rule(store, a.own("reactor")[0], "to-extra", extra)
    _trigger(store, a.own("reactor")[0], "to-extra", condition="a-things", rule="to-extra")
    await hc.retire_graph(store, CONN, extra)
    store.admin = False
    firings = await evaluate_triggers(
        store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=frozenset({"to-extra"})
    )
    assert [f.outcome for f in firings] == ["failed"] and "target_outside_holon" in firings[0].detail


async def test_agent_actions_are_not_supported_inside_a_holon():
    store, a, _b = await _world()
    _trigger(store, a.own("reactor")[0], "calls-out", condition="a-things", agent="some-endpoint")
    firings = await evaluate_triggers(
        store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=frozenset({"calls-out"})
    )
    assert [f.outcome for f in firings] == ["failed"] and "holon_action_unsupported" in firings[0].detail
    assert not store.scopes


async def test_a_store_without_dataset_parameters_is_refused():
    store, _a, _b = await _world()
    other = Conn(base_url=CONN.base_url, dataset=CONN.dataset, overridden=False, bank_name="local", store_kind="fluree")
    firings = await evaluate_triggers(store, other, kind=TRIGGER_STATE, holon="alpha")
    assert [f.outcome for f in firings] == ["failed"] and "holon_scope_unsupported" in firings[0].detail
    assert not store.scopes


async def test_an_unknown_holon_evaluates_nothing():
    store, _a, _b = await _world()
    assert await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="nobody") == []


async def test_the_condition_and_rule_resolve_through_the_holons_merged_registries():
    store, a, _b = await _world()
    # ``a-things`` exists only in alpha's own named-query graph; a-rule only in its reactor graph
    firings = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha")
    assert firings and all(f.outcome == "executed" for f in firings)
    # a condition no registry the holon reads has is reported, not guessed
    _trigger(store, a.own("reactor")[0], "lost", condition="nowhere", rule="a-rule")
    lost = await evaluate_triggers(
        store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=frozenset({"lost"})
    )
    assert [f.outcome for f in lost] == ["failed"] and "unknown condition" in lost[0].detail


async def test_the_definer_must_still_be_able_to_read_the_holons_scope():
    store, a, _b = await _world()
    _trigger(store, a.own("reactor")[0], "armed", condition="a-things", rule="a-rule", armed_by=PERSON)
    store.admin = True
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    store.admin = False
    only = frozenset({"armed"})
    refused = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=only)
    assert refused and {f.outcome for f in refused} == {"skipped-definer-unauthorised"}
    assert "restricted holon" in refused[0].detail
    assert _written(store, a.own("scene")[0]) == set()
    clear_definer_cache()
    _grant_read(store, a.holon)
    fired = await evaluate_triggers(store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=only)
    assert {f.outcome for f in fired} == {"executed"}


# --- finding the holons to evaluate ---------------------------------------------------


async def test_only_holons_with_triggers_whose_scope_reaches_the_write_are_visited():
    store, a, b = await _world()
    assert await holons_with_reactors(store, CONN) == [a.holon, b.holon]  # gamma has no reactor graph
    assert await holons_with_reactors(store, CONN, [a.own("scene")[0]]) == [a.holon]
    assert await holons_with_reactors(store, CONN, [b.own("scene")[0]]) == [b.holon]
    # alpha reads beta's reactor graph, so a write there reaches both
    assert await holons_with_reactors(store, CONN, [b.own("reactor")[0]]) == [a.holon, b.holon]
    assert await holons_with_reactors(store, CONN, [CONN.scene_graph]) == []


async def test_a_dataset_with_no_catalog_visits_no_holons():
    store = Store()
    assert await holons_with_reactors(store, CONN) == []


async def test_evaluate_all_runs_the_dataset_then_each_holon_the_write_reached():
    store, a, b = await _world()
    firings = await evaluate_all(
        store, CONN, kind=TRIGGER_STATE, graphs=[a.own("scene")[0]]
    )
    assert _ids(firings) == ["a-trigger", "ds-trigger"]
    assert _written(store, b.own("scene")[0]) == set()


async def test_evaluate_all_with_unknown_graphs_reaches_every_holon_with_triggers():
    store, _a, _b = await _world()
    assert _ids(await evaluate_all(store, CONN, kind=TRIGGER_STATE)) == [
        "a-trigger", "b-trigger", "ds-trigger"
    ]


async def test_working_out_what_a_write_touched_happens_once_not_once_per_holon():
    store, a, b = await _world()
    # a trigger that watches a predicate makes the evaluator ask what was touched
    store.add_turtle(
        a.own("reactor")[0],
        f"<{HEV}trigger/a-trigger@{a.own('reactor')[0]}> <{HEV}watchedPredicate> <{EX}p> .",
    )
    store.add_turtle(
        b.own("reactor")[0],
        f"<{HEV}trigger/b-trigger@{b.own('reactor')[0]}> <{HEV}watchedPredicate> <{EX}p> .",
    )
    calls = []

    def touched():
        calls.append(1)
        return frozenset({f"{EX}p"})

    await evaluate_all(store, CONN, kind=TRIGGER_STATE, touched_predicates=touched)
    assert len(calls) == 1


async def test_a_holon_that_fails_to_evaluate_does_not_stop_the_others(monkeypatch):
    store, a, b = await _world()
    from holonbridge import triggers as mod

    real = mod.evaluate_triggers

    async def flaky(client, conn, **kw):
        if kw.get("holon") == a.holon:
            raise RuntimeError("boom")
        return await real(client, conn, **kw)

    monkeypatch.setattr(mod, "evaluate_triggers", flaky)
    firings = await evaluate_all(store, CONN, kind=TRIGGER_STATE)
    assert _ids(firings) == ["b-trigger", "ds-trigger"]


async def test_the_post_write_hook_reaches_holons_through_the_graphs_written():
    store, a, b = await _world()
    await trigger_hook.after_write(store, CONN, graphs=[a.own("scene")[0]], source="test")
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing"}
    assert _written(store, b.own("scene")[0]) == set()
    # bookkeeping graphs alone still fire nothing, as before
    before = len(store.updates)
    await trigger_hook.after_write(store, CONN, graphs=[CONN.graph("named-queries")], source="test")
    assert len(store.updates) == before


# --- reading --------------------------------------------------------------------------


async def test_a_list_without_a_holon_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).get("/named-triggers").json()
    assert [t["id"] for t in body["triggers"]] == ["ds-trigger"]
    assert "holon" not in body and all("registry" not in t for t in body["triggers"])


async def test_a_list_with_a_holon_marks_which_triggers_fire_for_it(tmp_path):
    store, a, b = await _world()
    resp = _app(store, tmp_path).get("/named-triggers", params={"holon": "alpha"})
    body = resp.json()
    assert resp.status_code == 200 and _list_ids(resp) == ["a-trigger", "b-trigger", "ds-trigger"]
    assert body["holon"] == a.holon
    assert [r["origin"] for r in body["registries"]] == ["own", "referenced", "dataset"]
    fires = {t["id"]: t["firesHere"] for t in body["triggers"]}
    assert fires == {"a-trigger": True, "b-trigger": False, "ds-trigger": False}
    assert {t["id"]: t["registry"] for t in body["triggers"]}["b-trigger"] == b.own("reactor")[0]


async def test_get_resolves_in_the_holons_registry(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    body = http.get("/named-trigger/a-trigger", params={"holon": "alpha"}).json()
    assert body["registry"] == a.own("reactor")[0] and body["firesHere"] is True
    assert http.get("/named-trigger/a-trigger").status_code == 404
    assert http.get("/named-trigger/ds-trigger").json()["id"] == "ds-trigger"


async def test_an_unknown_holon_is_a_404_on_every_route(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.get("/named-triggers", params={"holon": "nobody"}).status_code == 404
    assert http.get("/named-trigger/a-trigger", params={"holon": "nobody"}).status_code == 404
    assert http.post("/named-trigger/a-trigger/evaluate", json={"holon": "nobody"}).status_code == 404
    assert http.post("/named-trigger/a-trigger/status", json={"status": "Suspended", "holon": "nobody"}).status_code == 404
    assert http.delete("/named-trigger/a-trigger", params={"holon": "nobody"}).status_code == 404
    assert http.post("/named-triggers/reload", params={"holon": "nobody"}).status_code == 404
    reg = {"id": "x", "trigger_kind": "StateTrigger", "condition": "a-things", "on_fire": "a-rule", "holon": "nobody"}
    assert http.post("/named-trigger", json=reg).status_code == 404


async def test_a_restricted_holons_triggers_are_refused_without_a_grant(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    await hc.set_read_access(store, CONN, "alpha", restricted=True)
    store.admin = False
    http = _app(store, tmp_path)
    for resp in (
        http.get("/named-triggers", params={"holon": "alpha"}),
        http.get("/named-trigger/a-trigger", params={"holon": "alpha"}),
        http.post("/named-trigger/a-trigger/evaluate", json={"holon": "alpha"}),
    ):
        assert resp.status_code == 403 and "restricted holon" in resp.json()["detail"]
    assert http.get("/named-triggers").status_code == 200
    _grant_read(store, a.holon)
    assert http.get("/named-triggers", params={"holon": "alpha"}).status_code == 200


# --- registering ----------------------------------------------------------------------


def _reg(trigger_id="new", **over) -> dict:
    body = {
        "id": trigger_id,
        "trigger_kind": "StateTrigger",
        "condition": "a-things",
        "on_fire": "a-rule",
        "review_required": False,
        "holon": "alpha",
    }
    body.update(over)
    return body


async def test_registering_in_a_holon_writes_its_own_reactor_graph_under_a_holon_node(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/named-trigger", json=_reg())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["holon"] == a.holon and body["graph"] == a.own("reactor")[0]
    assert body["iri"] == f"{a.holon}:trigger:new"
    stored = store.ds.graph(URIRef(a.own("reactor")[0]))
    assert (URIRef(body["iri"]), None, None) in stored
    assert not list(store.ds.graph(URIRef(DATASET_TRIGGERS)).subjects(None, URIRef(body["iri"])))
    listed = http.get("/named-triggers", params={"holon": "alpha"})
    assert "new" in _list_ids(listed)
    one = http.get("/named-trigger/new", params={"holon": "alpha"}).json()
    assert one["armedBy"] == PERSON and one["firesHere"] is True
    assert "new" not in _list_ids(http.get("/named-triggers"))  # not a dataset trigger


async def test_a_registered_holon_trigger_fires_for_the_holon(tmp_path):
    store, a, _b = await _world()
    _app(store, tmp_path).post("/named-trigger", json=_reg("fresh"))
    store.admin = True  # the definer check is its own test
    firings = await evaluate_triggers(
        store, CONN, kind=TRIGGER_STATE, holon="alpha", trigger_ids=frozenset({"fresh"})
    )
    assert {f.outcome for f in firings} == {"executed"}
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing"}


async def test_registering_again_overwrites_in_place(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    http.post("/named-trigger", json=_reg("again"))
    resp = http.post("/named-trigger", json=_reg("again", label="second", review_required=True))
    assert resp.status_code == 200
    nodes = list(store.ds.graph(URIRef(a.own("reactor")[0])).subjects(URIRef(f"{HEV}id"), None))
    assert len([n for n in nodes if str(n).endswith(":trigger:again")]) == 1
    assert http.get("/named-trigger/again", params={"holon": "alpha"}).json()["label"] == "second"


async def test_registering_over_a_hand_authored_trigger_replaces_it(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/named-trigger", json=_reg("a-trigger"))
    assert resp.status_code == 200
    found = [t for t in _list_ids(http.get("/named-triggers", params={"holon": "alpha"})) if t == "a-trigger"]
    assert found == ["a-trigger"]
    assert resp.json()["iri"] == f"{a.holon}:trigger:a-trigger"
    old = URIRef(f"{HEV}trigger/a-trigger@{a.own('reactor')[0]}")
    assert (old, None, None) not in store.ds.graph(URIRef(a.own("reactor")[0]))


async def test_a_holon_without_a_reactor_graph_cannot_register(tmp_path):
    store, _a, _b = await _world()
    resp = _app(store, tmp_path).post("/named-trigger", json=_reg(holon="gamma"))
    assert resp.status_code == 409 and resp.json()["detail"]["error"] == "no_registry_graph"


async def test_only_rule_actions_are_registered_in_a_holon(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    agent = {**_reg(), "on_fire": None, "on_fire_agent": "ep", "agent_task": "do it"}
    fluent = {**_reg(), "on_fire": None, "on_fire_fluent_query": "a-things"}
    for body in (agent, fluent):
        resp = http.post("/named-trigger", json=body)
        assert resp.status_code == 400 and resp.json()["detail"]["error"] == "holon_action_unsupported"


async def test_the_rule_must_write_into_a_graph_the_holon_owns(tmp_path):
    store, _a, b = await _world()
    http = _app(store, tmp_path)
    for rule in ("b-rule", "ds-rule"):  # beta's, referenced; the dataset's, last in the registry
        resp = http.post("/named-trigger", json=_reg(on_fire=rule))
        assert resp.status_code == 400 and resp.json()["detail"]["error"] == "target_outside_holon", rule


async def test_a_condition_or_rule_the_holon_cannot_see_is_unknown(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    _register(store, CONN.graph("named-queries"), "only-in-gamma", THINGS)
    store.ds.remove_graph(store.ds.graph(URIRef(DATASET_QUERIES)))  # drop the dataset registry
    resp = http.post("/named-trigger", json=_reg(condition="things"))
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "unknown_condition"
    resp = http.post("/named-trigger", json=_reg(on_fire="nowhere"))
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "unknown_rule"


async def test_registering_in_a_holon_needs_write_access_to_its_graph(tmp_path):
    store, a, _b = await _world()
    store.write_grant = False
    resp = _app(store, tmp_path).post("/named-trigger", json=_reg())
    assert resp.status_code == 403 and a.own("reactor")[0] in resp.json()["detail"]
    nodes = store.ds.graph(URIRef(a.own("reactor")[0])).subjects(URIRef(f"{HEV}id"), None)
    assert [str(n) for n in nodes if str(n).endswith(":trigger:new")] == []


async def test_a_dataset_registration_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = {k: v for k, v in _reg("ds-new", condition="things", on_fire="ds-rule").items() if k != "holon"}
    resp = _app(store, tmp_path).post("/named-trigger", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["graph"] == DATASET_TRIGGERS and resp.json()["iri"] == f"urn:{CONN.dataset}:named-trigger:ds-new"
    assert "holon" not in resp.json()


# --- status, delete, evaluate, reload -------------------------------------------------


async def test_status_and_delete_act_on_a_trigger_in_an_own_graph(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    resp = http.post("/named-trigger/a-trigger/status", json={"status": "Suspended", "holon": "alpha"})
    assert resp.status_code == 200 and resp.json()["holon"] == a.holon
    assert http.get("/named-trigger/a-trigger", params={"holon": "alpha"}).json()["triggerStatus"] == "Suspended"
    resp = http.post("/named-trigger/a-trigger/status", json={"status": "Active", "holon": "alpha"})
    assert resp.status_code == 200, resp.text
    assert http.get("/named-trigger/a-trigger", params={"holon": "alpha"}).json()["armedBy"] == PERSON
    gone = http.delete("/named-trigger/a-trigger", params={"holon": "alpha"})
    assert gone.status_code == 200 and gone.json()["graph"] == a.own("reactor")[0]
    assert "a-trigger" not in _list_ids(http.get("/named-triggers", params={"holon": "alpha"}))


async def test_an_inherited_or_dataset_trigger_is_not_the_holons_to_change(tmp_path):
    store, a, b = await _world()
    http = _app(store, tmp_path)
    before = len(store.updates)
    for tid in ("b-trigger", "ds-trigger"):
        status_resp = http.post(f"/named-trigger/{tid}/status", json={"status": "Suspended", "holon": "alpha"})
        assert status_resp.status_code == 409 and status_resp.json()["detail"]["error"] == "not_own_registry"
        gone = http.delete(f"/named-trigger/{tid}", params={"holon": "alpha"})
        assert gone.status_code == 409 and gone.json()["detail"]["error"] == "not_own_registry"
        assert http.post(f"/named-trigger/{tid}/evaluate", json={"holon": "alpha"}).status_code == 409
    assert len(store.updates) == before
    assert http.get("/named-trigger/b-trigger", params={"holon": "beta"}).json()["triggerStatus"] == "Active"


async def test_a_dataset_status_and_delete_are_unchanged(tmp_path):
    store, _a, _b = await _world()
    http = _app(store, tmp_path)
    assert http.post("/named-trigger/ds-trigger/status", json={"status": "Suspended"}).status_code == 200
    assert http.delete("/named-trigger/ds-trigger").json()["graph"] == DATASET_TRIGGERS


async def test_evaluating_through_a_holon_runs_just_that_trigger_over_its_scope(tmp_path):
    store, a, _b = await _world()
    store.admin = True
    resp = _app(store, tmp_path).post("/named-trigger/a-trigger/evaluate", json={"holon": "alpha"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["holon"] == a.holon and [f["outcome"] for f in body["firings"]] == ["executed"]
    assert _written(store, a.own("scene")[0]) == {f"{EX}a-thing"}
    assert all(set(s["named"]) == set(a.scope_graphs()) for s in store.scopes)


async def test_evaluating_a_trigger_aimed_outside_the_holon_is_refused(tmp_path):
    store, a, _b = await _world()
    _trigger(store, a.own("reactor")[0], "to-beta", condition="things", rule="b-rule")
    store.admin = True
    resp = _app(store, tmp_path).post("/named-trigger/to-beta/evaluate", json={"holon": "alpha"})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "target_outside_holon"
    assert not store.scopes


async def test_evaluating_an_agent_trigger_through_a_holon_is_refused(tmp_path):
    store, a, _b = await _world()
    _trigger(store, a.own("reactor")[0], "calls-out", condition="a-things", agent="some-endpoint")
    resp = _app(store, tmp_path).post("/named-trigger/calls-out/evaluate", json={"holon": "alpha"})
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "holon_action_unsupported"


async def test_reloading_through_a_holon_drops_its_cached_view(tmp_path):
    store, a, _b = await _world()
    http = _app(store, tmp_path)
    http.get("/named-triggers", params={"holon": "alpha"})
    _trigger(store, DATASET_TRIGGERS, "sneaked-in", rule="ds-rule")
    assert "sneaked-in" not in _list_ids(http.get("/named-triggers", params={"holon": "alpha"}))
    resp = http.post("/named-triggers/reload", params={"holon": "alpha"})
    assert resp.status_code == 200 and "count" not in resp.json()
    assert "sneaked-in" in _list_ids(http.get("/named-triggers", params={"holon": "alpha"}))


async def test_a_plain_reload_is_unchanged(tmp_path):
    store, _a, _b = await _world()
    body = _app(store, tmp_path).post("/named-triggers/reload").json()
    assert body["count"] == 1 and body["ok"] is True


# --- MCP ------------------------------------------------------------------------------


async def test_mcp_forwards_the_holon(monkeypatch):
    from holonbridge_mcp.tools import triggers as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_named_triggers(holon="alpha")
    await tools.get_named_trigger("t", holon="alpha")
    await tools.evaluate_named_trigger("t", holon="alpha")
    await tools.reload_named_triggers(holon="alpha")
    await tools.register_named_trigger("t", "StateTrigger", "c", on_fire="r", holon="alpha")
    await tools.set_named_trigger_status("t", "Suspended", holon="alpha")
    await tools.delete_named_trigger("t", holon="alpha")
    assert seen[0] == ("GET", "/named-triggers", None, {"holon": "alpha"})
    assert seen[1] == ("GET", "/named-trigger/t", None, {"holon": "alpha"})
    assert seen[2][2]["holon"] == "alpha"
    assert seen[3] == ("POST", "/named-triggers/reload", None, {"holon": "alpha"})
    assert seen[4][2]["holon"] == "alpha" and seen[5][2]["holon"] == "alpha"
    assert seen[6] == ("DELETE", "/named-trigger/t", None, {"holon": "alpha"})


async def test_mcp_without_a_holon_sends_what_it_always_did(monkeypatch):
    from holonbridge_mcp.tools import triggers as tools

    seen = []

    async def fake_call(method, path, *, json_body=None, params=None, **kw):
        seen.append((method, path, json_body, params))
        return {}

    monkeypatch.setattr(tools, "_call", fake_call)
    await tools.list_named_triggers()
    await tools.get_named_trigger("t")
    await tools.evaluate_named_trigger("t")
    await tools.reload_named_triggers()
    await tools.register_named_trigger("t", "StateTrigger", "c", on_fire="r")
    await tools.set_named_trigger_status("t", "Suspended")
    await tools.delete_named_trigger("t")
    assert seen[0] == ("GET", "/named-triggers", None, None)
    assert seen[1] == ("GET", "/named-trigger/t", None, None)
    assert "holon" not in seen[2][2]
    assert seen[3] == ("POST", "/named-triggers/reload", None, None)
    assert "holon" not in seen[4][2] and "holon" not in seen[5][2]
    assert seen[6] == ("DELETE", "/named-trigger/t", None, None)
