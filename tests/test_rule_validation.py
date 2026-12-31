"""``hb:validateWith``: a named rule's result is checked before it is written.

The properties, in the order tested:

- a violation refuses the run in every write mode, and leaves the target as it was;
- what is checked is the state the write would leave: the rule's output alone for ``Replace``
  and ``Sync``, and what it adds to the target for ``Append`` and ``Supersede``;
- a rule that names no shapes is not checked and behaves as before;
- shapes that cannot be used refuse the run instead of checking nothing;
- no push can land between the check and the write;
- every way of running a rule is covered: one, all, pipelines, triggers and approvals;
- the results quote data, so only somebody who can read it gets them.

Everything goes through the real routes, on pyoxigraph and pyshacl (``_oxfuseki``).
``test_rule_validation_jena.py`` repeats it on a real Fuseki.
"""

from __future__ import annotations

import pytest

pytest.importorskip("pyoxigraph")
pytest.importorskip("pyshacl")

from fastapi.testclient import TestClient  # noqa: E402

from holonbridge import write_lock  # noqa: E402
from holonbridge.config import Settings  # noqa: E402
from holonbridge.conn import Conn  # noqa: E402
from holonbridge.scheduler.model import Task  # noqa: E402
from holonbridge.scheduler.runner import Scheduler  # noqa: E402
from holonbridge.server import create_app  # noqa: E402

from ._oxfuseki import OxFuseki  # noqa: E402
from .test_working_store import ADMIN, IDENTITIES, TOKEN_OF, TOKENS  # noqa: E402

EX = "urn:example:"
PREFIXES = f"""
PREFIX ex: <{EX}>
PREFIX hb: <https://w3id.org/holonbridge/>
PREFIX sh: <http://www.w3.org/ns/shacl#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX build: <https://w3id.org/build/>
"""
MODES = ("Append", "Replace", "Sync", "Supersede")
STATUS_SHAPES = """
ex:StatusShape a sh:NodeShape ; sh:targetSubjectsOf ex:status ;
    sh:property [ sh:path ex:status ; sh:maxCount 1 ; sh:in ( "on time" "late" ) ] .
"""


class World:
    """One dataset holding a source graph, a target graph, shapes and rules."""

    def __init__(self, backend, ds: str, client: TestClient):
        self.backend, self.ds, self.client = backend, ds, client
        self.source, self.target = self.graph("source"), self.graph("trains")
        self.shapes = self.graph("rule-shapes")
        for who in ("alice", "jane"):
            self.load(self.graph("holons"), IDENTITIES.format(ds=ds, who=who))
        self.load(self.graph("holons"), ADMIN.format(ds=ds, who="alice"))
        self.load(self.shapes, STATUS_SHAPES)

    def graph(self, role: str) -> str:
        return f"urn:{self.ds}:{role}"

    def load(self, graph: str, turtle: str) -> None:
        self.backend.add(self.ds, graph, PREFIXES + turtle)

    def lines(self, graph: str = "") -> set[str]:
        return {line.rstrip(" .") for line in self.backend.lines(self.ds, graph or self.target)}

    def rule(self, rule_id="derive", mode="Append", shapes=None, target="", body="", extra="") -> None:
        shapes = [self.shapes] if shapes is None else shapes
        body = body or (
            f"CONSTRUCT {{ ?s <{EX}status> ?o }} WHERE {{ GRAPH <{self.source}> {{ ?s <{EX}raw> ?o }} }}"
        )
        checks = "".join(f" hb:validateWith <{g}> ;" for g in shapes)
        self.load(self.graph("named-rules"), f"""
            <urn:{self.ds}:named-rule:{rule_id}> a hb:NamedRule ; hb:id "{rule_id}" ;
                hb:construct "{body}" ; hb:targetGraph <{target or self.target}> ;{checks}
                hb:writeMode "{mode}" ; hb:ruleStatus "Active" {extra} .""")

    def call(self, method: str, path: str, status=200, who="alice", **body):
        response = self.client.request(
            method, path, headers={"Authorization": f"Bearer {TOKEN_OF[who]}"},
            **({"json": body} if method == "POST" else {}),
        )
        assert response.status_code == status, response.text
        return response.json() if status == 200 else response.json()["detail"]

    def run(self, status=200, rule_id="derive", **body):
        return self.call("POST", f"/named-rule/{rule_id}/run", status, **body)

    def scratch(self) -> list[str]:
        return [g for g in self.backend.graphs(self.ds) if "scratch" in g]


def triple(s: str, o: str, p: str = "status") -> str:
    return f'<{EX}{s}> <{EX}{p}> "{o}"'


class OxBackend(OxFuseki):
    def graphs(self, ds: str) -> list[str]:
        return [node.value for node in self.ds(ds).named_graphs()]


@pytest.fixture
def make_world(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLONBRIDGE_PERSONA_STATE_FILE", str(tmp_path / "persona.json"))
    monkeypatch.setenv("HOLONBRIDGE_FOCUS_STATE_FILE", str(tmp_path / "focus.json"))
    settings = Settings(
        fuseki_dataset="rail", identity_tokens=TOKENS, bearer_token=None, named_query_ttl=0.0,
        config_path=tmp_path / "none.json",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.fuseki = backend = OxBackend()
        yield lambda: World(backend, "rail", client)


@pytest.fixture
def world(make_world):
    return make_world()


# --- refused or written ---------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a_violation_refuses_the_run_and_the_target_stays_as_it_was(world, mode):
    world.load(world.source, 'ex:t1 ex:raw "on time" . ex:t2 ex:raw "exploded" .')
    world.load(world.target, 'ex:t9 ex:status "late" .')
    world.rule(mode=mode)
    before = world.lines()
    detail = world.run(422)
    assert detail["error"] == "shacl_violation" and detail["id"] == "derive"
    assert detail["validateWith"] == [world.shapes] and detail["targetGraph"] == world.target
    assert detail["violations"] == 1 and detail["conforms"] is False
    assert detail["results"][0]["focusNode"] == f"{EX}t2"
    assert detail["results"][0]["value"] == "exploded"
    assert world.lines() == before
    assert world.scratch() == []


@pytest.mark.parametrize("mode", MODES)
def test_a_result_that_conforms_is_written_as_the_mode_says(world, mode):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.target, 'ex:t9 ex:status "late" .')
    world.rule(mode=mode)
    done = world.run()
    assert done["executed"] and done["triplesAdded"] == 1
    assert done["validation"] == {
        "validateWith": [world.shapes], "conforms": True, "violations": 0, "warnings": 0,
    }
    kept = set() if mode in {"Replace", "Sync"} else {triple("t9", "late")}
    assert world.lines() == {triple("t1", "on time")} | kept
    assert world.scratch() == []


@pytest.mark.parametrize("mode", MODES)
def test_a_rule_that_names_no_shapes_is_not_checked(world, mode, monkeypatch):
    monkeypatch.setattr(write_lock, "for_conn", lambda conn: pytest.fail("took the write lock"))
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    world.rule(mode=mode, shapes=[])
    assert "validation" not in world.run()
    assert world.lines() == {triple("t2", "exploded")}


# --- what is checked ------------------------------------------------------------------------


def test_append_is_checked_together_with_what_the_target_holds(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.target, 'ex:t1 ex:status "late" .')
    world.rule()
    results = world.run(422)["results"]
    assert [r["sourceConstraintComponent"].rsplit("#")[-1] for r in results] == [
        "MaxCountConstraintComponent"
    ]


def test_append_is_not_blamed_for_what_was_already_wrong(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.target, 'ex:t9 ex:status "exploded" .')
    world.rule()
    assert world.run()["validation"]["conforms"]


@pytest.mark.parametrize("mode", ["Replace", "Sync"])
def test_a_mode_that_leaves_only_the_output_is_checked_in_full(world, mode):
    """The same bad triple is in the target already, and the rule would put it back."""
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    world.load(world.target, 'ex:t2 ex:status "exploded" .')
    world.rule(mode=mode)
    world.run(422)


@pytest.mark.parametrize("mode", ["Replace", "Sync"])
def test_what_a_mode_would_remove_does_not_count(world, mode):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.target, 'ex:t1 ex:status "late" . ex:t9 ex:status "exploded" .')
    world.rule(mode=mode)
    world.run()
    assert world.lines() == {triple("t1", "on time")}


def test_supersede_is_checked_on_the_new_value_and_keeps_the_old_one(world):
    """Both values stay in the graph, so checking it as it lies would fail sh:maxCount 1 for good."""
    world.load(world.source, 'ex:t1 ex:raw "late" .')
    world.load(world.target, 'ex:t1 ex:status "on time" .')
    world.rule(mode="Supersede")
    assert world.run()["validation"]["conforms"]
    assert world.lines() == {triple("t1", "late"), triple("t1", "on time")}


def test_a_run_that_derives_nothing_can_still_break_a_shape(world):
    world.load(world.target, 'ex:t1 ex:status "late" .')
    world.load(world.graph("needs-t1"), """
        ex:T1 a sh:NodeShape ; sh:targetNode ex:t1 ; sh:property [ sh:path ex:status ; sh:minCount 1 ] .""")
    world.rule(mode="Replace", shapes=[world.graph("needs-t1")])
    assert world.run(422)["results"][0]["focusNode"] == f"{EX}t1"
    assert world.lines() == {triple("t1", "late")}


@pytest.mark.parametrize("mode", ["Append", "Supersede"])
def test_a_run_that_adds_nothing_is_not_refused_for_what_is_missing(world, mode):
    world.load(world.graph("needs-t1"), """
        ex:T1 a sh:NodeShape ; sh:targetNode ex:t1 ; sh:property [ sh:path ex:status ; sh:minCount 1 ] .""")
    world.rule(mode=mode, shapes=[world.graph("needs-t1")])
    assert world.run()["validation"]["conforms"]


def test_a_run_that_derives_nothing_may_empty_the_target(world):
    world.load(world.target, 'ex:t1 ex:status "late" .')
    world.rule(mode="Replace")
    assert world.run()["validation"]["conforms"]
    assert world.lines() == set()


def test_the_mode_and_target_of_this_run_are_the_ones_checked(world):
    other = world.graph("other")
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(other, 'ex:t1 ex:status "late" .')
    world.rule()
    world.run()  # fine for its own target
    assert world.run(422, target_graph=other)["targetGraph"] == other
    world.run(target_graph=other, write_mode="replace")
    assert world.lines(other) == {triple("t1", "on time")}


# --- shapes ---------------------------------------------------------------------------------


def test_warnings_are_reported_and_do_not_refuse(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.graph("advice"), """
        ex:Advice a sh:NodeShape ; sh:targetSubjectsOf ex:status ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ; sh:severity sh:Warning ] .""")
    world.rule(shapes=[world.shapes, world.graph("advice")])
    found = world.run()["validation"]
    assert found["conforms"] and found["violations"] == 0 and found["warnings"] == 1
    assert found["results"][0]["focusNode"] == f"{EX}t1"


def test_every_shapes_graph_a_rule_names_applies(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.graph("names"), """
        ex:Named a sh:NodeShape ; sh:targetSubjectsOf ex:status ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .""")
    world.rule(shapes=[world.shapes, world.graph("names")])
    assert world.run(422)["violations"] == 1


@pytest.mark.parametrize("known", [True, False])
def test_a_shapes_graph_that_is_missing_refuses_the_run(world, known):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.rule(shapes=[world.graph("mispelt")] + [world.shapes] * known)
    detail = world.run(400)
    assert detail["error"] == "rule_error" and "mispelt" in detail["message"]
    assert world.lines() == set() and world.scratch() == []


def test_a_shape_the_bridge_cannot_enforce_refuses_the_run(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.load(world.shapes, """
        ex:Crossing a sh:NodeShape ; sh:targetSubjectsOf ex:status ;
            sh:sparql [ sh:select "SELECT $this WHERE { GRAPH ?g { $this ?p ?o } }" ] .""")
    world.rule()
    assert "graph-crossing" in world.run(400)["message"]
    assert world.lines() == set()


def test_a_name_that_is_no_graph_warns_when_loaded_and_refuses_when_run(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    world.rule(shapes=[], extra='; hb:validateWith "yes"')
    assert any("validateWith" in w for w in world.call("GET", "/named-rules")["warnings"])
    assert "'yes'" not in world.run(400)["message"]
    assert world.lines() == set()


def test_the_registry_and_a_dry_run_say_what_a_rule_is_checked_against(world):
    world.rule()
    assert world.call("GET", "/named-rules")["rules"][0]["validateWith"] == [world.shapes]
    assert world.call("GET", "/named-rule/derive")["validateWith"] == [world.shapes]
    assert world.run(dry_run=True)["validateWith"] == [world.shapes]


# --- the lock -------------------------------------------------------------------------------


@pytest.mark.parametrize(("raw", "status"), [("on time", 200), ("exploded", 422)])
def test_the_check_and_the_write_share_one_hold_of_the_write_lock(world, monkeypatch, raw, status):
    fuseki = world.client.app.state.fuseki
    seen = {}

    def watch(name, wanted):
        real = getattr(fuseki, name)

        async def wrapped(conn, *args, **kw):
            if wanted(str(args), kw):
                seen[name] = write_lock.for_conn(conn).locked()
            seen["lock"] = write_lock.for_conn(conn)
            return await real(conn, *args, **kw)

        monkeypatch.setattr(fuseki, name, wrapped)

    watch("construct", lambda args, kw: True)
    watch("shacl_validate", lambda args, kw: True)
    watch("update", lambda args, kw: "ADD SILENT" in args)
    world.load(world.source, f'ex:t1 ex:raw "{raw}" .')
    world.rule()
    world.run(status)
    # Not held while the CONSTRUCT runs, which can be slow; held for the check and the write.
    assert seen["construct"] is False and seen["shacl_validate"] is True
    assert seen.get("update") is (True if status == 200 else None)
    assert not seen["lock"].locked()


def test_a_checked_rule_can_still_reduce_a_push(world):
    """A reduction runs inside a push, which holds the lock already. Waiting for it there would
    hang every later write."""
    world.rule(
        "reduce", mode="Replace",
        body=f"CONSTRUCT {{ ?s <{EX}status> ?o }} WHERE {{ GRAPH {{{{scope_graph}}}} {{ ?s <{EX}status> ?o }} }}",
        extra='; hb:parameter [ hb:name "scope_graph" ; hb:datatype "xsd:anyURI" ]',
    )
    done = world.call(
        "POST", "/graph/push", graph_iri=world.target, turtle=f'{triple("t1", "late")} .',
        mode="merge", shapes_graph=world.shapes, reduction_rule_id="reduce",
    )
    assert done["validated"] and world.lines() == {triple("t1", "late")}


# --- every way of running a rule --------------------------------------------------------------


def test_run_all_reports_the_refused_rule_and_goes_on_if_asked(world):
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    world.rule("checked", extra="; hb:order 1")
    world.rule("unchecked", shapes=[], target=world.graph("other"), extra="; hb:order 2")
    done = world.call("POST", "/named-rules/run", stop_on_error=False)
    assert [e["ruleId"] for e in done["errors"]] == ["checked"]
    assert done["errors"][0]["detail"]["error"] == "shacl_violation"
    assert [r["ruleId"] for r in done["results"]] == ["unchecked"]
    assert world.lines() == set()


def test_a_pipeline_stage_fails_and_its_record_quotes_no_data(world):
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    world.rule()
    world.call("POST", "/pipeline", id="nightly", manifest=PREFIXES + """
        ex:stage a build:Stage ; build:id "derive" ; build:transformer "rule" ; build:rule "derive" .""")
    done = world.call("POST", "/pipeline-run", pipeline="nightly", wait=True)
    stage = done["stages"][0]
    assert stage["status"] == "Failed" and "1 violation of" in stage["detail"]
    assert "exploded" not in stage["detail"] and "t2" not in stage["detail"]
    assert world.lines() == set()


def test_a_scheduled_task_fails_and_its_record_quotes_no_data(world):
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    world.rule()
    conn = Conn(
        base_url=getattr(world.backend, "url", "http://unused"), dataset=world.ds,
        overridden=False, bank_name="local",
    )
    scheduler = Scheduler(world.client.app.state.fuseki, admin_conn=conn)
    task = Task(iri="urn:example:task", id="nightly", action_class="GraphWrite", rule="derive")
    record = world.client.portal.call(scheduler.fire, task)
    assert record.outcome == "failed" and "1 violation of" in record.detail
    assert "exploded" not in record.detail
    assert world.lines() == set()


def _trigger(world, **settings):
    """A trigger that runs ``derive`` for each train with a raw status."""
    world.rule(body=(
        f"CONSTRUCT {{ $this <{EX}status> ?o }} WHERE {{ GRAPH <{world.source}> {{ $this <{EX}raw> ?o }} }}"
    ))
    world.load(world.graph("named-queries"), f"""
        <urn:{world.ds}:named-query:raw> a hb:NamedQuery ; hb:id "raw" ;
            hb:sparql "SELECT ?focus WHERE {{ GRAPH <{world.source}> {{ ?focus <{EX}raw> ?o }} }}" .""")
    world.call(
        "POST", "/named-trigger", id="on-raw", trigger_kind="StateTrigger", condition="raw",
        on_fire="derive", **settings,
    )
    return world.call("POST", "/named-trigger/on-raw/evaluate")["firings"]


def test_a_trigger_that_runs_the_rule_itself_fails_for_the_bad_one_only(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" . ex:t2 ex:raw "exploded" .')
    firings = {f["focus"]: f for f in _trigger(world, review_required=False)}
    assert firings[f"{EX}t1"]["outcome"] == "executed"
    assert firings[f"{EX}t2"]["outcome"] == "failed"
    assert "exploded" not in firings[f"{EX}t2"]["detail"]
    assert world.lines() == {triple("t1", "on time")}


def _candidate(world) -> dict:
    assert [f["outcome"] for f in _trigger(world)] == ["proposed"]
    (candidate,) = world.call("GET", "/candidates")["candidates"]
    assert candidate["validateWith"] == [world.shapes]
    return {**candidate, "id": candidate["iri"].rsplit(":", 1)[-1]}


def test_approving_a_proposal_checks_it_with_the_shapes_of_the_rule(world):
    """SHACL_REQUIRED is off here, so nothing else would check it."""
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    path = f"/candidate/{_candidate(world)['id']}/approve"
    assert world.call("POST", path, 422)["error"] == "shacl_violation"
    assert world.lines() == set()
    assert world.call("GET", "/candidates")["candidates"][0]["status"] == "Pending"
    # The reviewer's own choice still wins, as it did.
    world.call("POST", path, shapes_graph="")
    assert world.lines() == {triple("t2", "exploded")}


def test_approving_a_good_proposal_writes_it(world):
    world.load(world.source, 'ex:t1 ex:raw "on time" .')
    done = world.call("POST", f"/candidate/{_candidate(world)['id']}/approve")
    assert done["validated"] and world.lines() == {triple("t1", "on time")}


def test_a_proposal_whose_shapes_have_gone_is_not_approved_unchecked(world):
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    path = f"/candidate/{_candidate(world)['id']}/approve"
    world.call("POST", "/graph-op", operation="drop", target=world.shapes)
    world.load(world.graph("shacl"), STATUS_SHAPES)
    world.call("POST", path, 400)
    assert world.lines() == set()


# --- who may see the results ------------------------------------------------------------------


def test_somebody_who_cannot_read_the_shapes_gets_counts_and_no_data(world):
    private = world.graph("persona:advisor:user:alice")
    world.load(private, STATUS_SHAPES)
    world.load(world.source, 'ex:t2 ex:raw "exploded" .')
    world.rule(shapes=[private])
    world.load(world.graph("holons"), f"""
        <{world.target}> <https://w3id.org/holon/grantsWrite> <urn:{world.ds}:person:jane> .""")
    assert "results" in world.run(422)
    detail = world.run(422, who="jane")
    assert detail["violations"] == 1 and "resultsWithheld" in detail
    assert "results" not in detail and "report" not in detail
    assert "exploded" not in str(detail) and "t2" not in str(detail)
