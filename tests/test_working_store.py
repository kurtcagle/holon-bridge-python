"""Persistent working stores: ``/working/*`` and ``holonbridge.working_store``.

The properties, in the order tested:

- work in a store changes nothing in Fuseki; a push sends exactly what changed, once;
- a push is all or nothing, and never overwrites a change made since the copy;
- a store belongs to one login and one instance, survives a restart, and answers only for
  datasets its owner administers *now*;
- the push passes the same gates as any other write;
- nothing in a query can make the bridge fetch an address;
- a half-made copy, a normalised literal or a renamed blank node is never mistaken for a change.

Runs against pyoxigraph standing in for Fuseki (``_oxfuseki``). ``test_working_store_jena.py``
repeats the round trip on a real one.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

ox = pytest.importorskip("pyoxigraph")

from fastapi.testclient import TestClient  # noqa: E402

from holonbridge.config import Settings  # noqa: E402
from holonbridge.fuseki import FusekiTimeout  # noqa: E402
from holonbridge.lifecycle import LIFECYCLE_PROPERTY  # noqa: E402
from holonbridge.routes import working as routes  # noqa: E402
from holonbridge.server import create_app  # noqa: E402
from holonbridge.working_store import (  # noqa: E402
    Owner,
    WorkingStore,
    WorkingStoreError,
    WorkingStores,
    parse_ntriples,
    refuse_egress,
    same_graph,
)

from ._oxfuseki import OxFuseki  # noqa: E402

TOKENS = {
    "alice-identity-token-0123456789abcdef": "alice",
    "bob-identity-token-0123456789abcdefgh": "bob",
    "jane-identity-token-0123456789abcdefg": "jane",
}
TOKEN_OF = {login: token for token, login in TOKENS.items()}
XSD = "http://www.w3.org/2001/XMLSchema#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"

IDENTITIES = """
@prefix holon: <https://w3id.org/holon/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<urn:{ds}:person:{who}> a holon:Person ; rdfs:label "{who}" ;
    holon:hasExternalIdentity <urn:{ds}:person:{who}:identity> .
<urn:{ds}:person:{who}:identity> a holon:GitHubIdentity ; holon:identifier "{who}" .
"""
ADMIN = "<urn:{ds}:person:{who}> <https://w3id.org/holon/hasRole> <urn:{ds}:role:admin> ."
SHAPES = f"""
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <urn:example:> .
ex:TrainShape a sh:NodeShape ; sh:targetClass ex:Train ;
    sh:property [ sh:path ex:name ; sh:minCount 1 ; sh:datatype <{XSD}string> ] .
"""

G = "urn:rail:trains"
TRAINS = """
@prefix ex: <urn:example:> .
ex:t1 a ex:Train ; ex:name "Elizabeth" ; ex:cars 9 .
ex:t2 a ex:Train ; ex:name "Mildmay" ; ex:cars 5 .
"""


@pytest.fixture
def fuseki():
    store = OxFuseki()
    for ds in ("rail", "books"):
        for who in ("alice", "bob", "jane"):
            store.add(ds, f"urn:{ds}:holons", IDENTITIES.format(ds=ds, who=who))
        for who in ("alice", "bob"):
            store.add(ds, f"urn:{ds}:holons", ADMIN.format(ds=ds, who=who))
    store.add("rail", G, TRAINS)
    store.add("books", "urn:books:list", "<urn:example:b1> <urn:example:about> <urn:example:t1> .")
    return store


@pytest.fixture
def settings(tmp_path):
    return Settings(
        fuseki_dataset="rail", identity_tokens=TOKENS, bearer_token=None,
        config_path=tmp_path / "none.json", working_store_dir=tmp_path / "working",
    )


class Api:
    """Calls as one login, dataset and instance."""

    def __init__(self, client: TestClient, who="alice", dataset="", instance=""):
        self.client = client
        self.headers = {"Authorization": f"Bearer {TOKEN_OF[who]}"}
        if dataset:
            self.headers["X-Dataset-Override"] = dataset
        if instance:
            self.headers["X-Holon-Instance"] = instance

    def post(self, path, status=200, **body):
        r = self.client.post(f"/working/{path}", json=body, headers=self.headers)
        assert r.status_code == status, r.text
        return r.json() if status == 200 else r.json()["detail"]

    def out(self, graph=G, status=200, **kw):
        return self.post("check-out", status, graph=graph, **kw)

    def update(self, text, status=200):
        return self.post("update", status, update=text)

    def push(self, graph=G, status=200, **kw):
        return self.post("push", status, graph=graph, **kw)

    def rows(self, query):
        found = self.post("query", query=query)["results"]["bindings"]
        return [{k: v["value"] for k, v in row.items()} for row in found]

    def changes(self, graph=G, status=200):
        r = self.client.get("/working/changes", params={"graph": graph}, headers=self.headers)
        assert r.status_code == status, r.text
        return r.json() if status == 200 else r.json()["detail"]

    def describe(self, status=200):
        r = self.client.get("/working", headers=self.headers)
        assert r.status_code == status, r.text
        return r.json() if status == 200 else r.json()["detail"]


@pytest.fixture
def app(fuseki, settings, monkeypatch, tmp_path):
    monkeypatch.setattr("holonbridge.server.make_client", lambda *a, **k: fuseki)
    monkeypatch.setenv("HOLONBRIDGE_PERSONA_STATE_FILE", str(tmp_path / "persona.json"))
    monkeypatch.setenv("HOLONBRIDGE_FOCUS_STATE_FILE", str(tmp_path / "focus.json"))
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def alice(app):
    return Api(app)


ADD = f'INSERT DATA {{ GRAPH <{G}> {{ <urn:example:t3> a <urn:example:Train> ; <urn:example:name> "Windrush" }} }}'
RENAME = f"""DELETE {{ GRAPH <{G}> {{ ?t <urn:example:name> "Mildmay" }} }}
INSERT {{ GRAPH <{G}> {{ ?t <urn:example:name> "Weaver" }} }}
WHERE {{ GRAPH <{G}> {{ ?t <urn:example:name> "Mildmay" }} }}"""


# --- the round trip --------------------------------------------------------------------------


def test_changes_stay_private_until_pushed_and_then_only_they_are_sent(alice, fuseki):
    before = fuseki.lines("rail", G)
    out = alice.out()
    assert (out["triples"], out["pushable"], out["refreshed"]) == (6, True, False)
    alice.update(ADD)
    alice.update(RENAME)
    assert fuseki.lines("rail", G) == before

    seen = alice.changes()
    assert (seen["added"], seen["removed"]) == (3, 1)
    assert seen["removedTriples"] == ['<urn:example:t2> <urn:example:name> "Mildmay"']

    fuseki.updates.clear()
    done = alice.push()
    assert done["pushed"] and (done["added"], done["removed"]) == (3, 1)
    writes = [u for ds, u in fuseki.updates if f"<{G}>" in u and "DATA" in u]
    assert len(writes) == 1, "one request, so one transaction"
    assert "Elizabeth" not in writes[0], "an untouched triple is never sent"
    after = fuseki.lines("rail", G)
    assert '<urn:example:t2> <urn:example:name> "Weaver"' in after and len(after) == 8

    assert not alice.changes()["changed"], "the copy is in step again"
    assert alice.push()["note"] == "nothing has changed"


def test_a_dry_run_checks_everything_and_writes_nothing(alice, fuseki):
    alice.out()
    alice.update(ADD)
    before = fuseki.lines("rail", G)
    done = alice.push(dry_run=True)
    assert done["dryRun"] and not done["pushed"] and done["added"] == 2
    assert fuseki.lines("rail", G) == before and alice.changes()["changed"]


def test_a_new_graph_starts_as_an_empty_copy(alice, fuseki):
    assert alice.out("urn:rail:new")["triples"] == 0
    alice.update("INSERT DATA { GRAPH <urn:rail:new> { <urn:a> <urn:b> <urn:c> } }")
    assert alice.push("urn:rail:new")["pushed"]
    assert fuseki.lines("rail", "urn:rail:new") == {"<urn:a> <urn:b> <urn:c>"}


def test_a_private_graph_is_never_pushed(alice):
    alice.update("INSERT DATA { GRAPH <urn:notes> { <urn:a> <urn:b> <urn:c> } }")
    assert alice.push("urn:notes", 404)["error"] == "not_checked_out"
    assert alice.describe()["privateGraphs"] == [{"graph": "urn:notes", "triples": 1}]
    assert alice.out("urn:notes", 409)["error"] == "graph_name_taken"


def test_checking_out_again_never_silently_loses_changes(alice):
    alice.out()
    assert alice.out()["refreshed"], "an unchanged copy is simply refreshed"
    alice.update(ADD)
    assert alice.out(status=409)["error"] == "unpushed_changes"
    assert alice.changes()["added"] == 2
    alice.out(discard_changes=True)
    assert not alice.changes()["changed"]


# --- all or nothing --------------------------------------------------------------------------


def test_a_push_stops_when_the_original_has_moved(alice, fuseki):
    alice.out()
    alice.update(ADD)
    fuseki.add("rail", G, "<urn:example:t9> <urn:example:name> \"Suffragette\" .")
    before = fuseki.lines("rail", G)
    no = alice.push(status=409)
    assert no["error"] == "original_moved"
    assert no["theirs"]["addedTriples"] == ['<urn:example:t9> <urn:example:name> "Suffragette"']
    assert no["yours"]["added"] == 2
    assert fuseki.lines("rail", G) == before
    assert alice.changes()["added"] == 2, "the work is still there"


def test_a_write_that_slips_in_during_the_push_is_not_overwritten(alice, fuseki):
    """Some writers do not take the dataset lock. This is why changes are sent, not the graph."""
    alice.out()
    alice.update(ADD)

    def slip_in():
        fuseki.before_update = None
        fuseki.add("rail", G, "<urn:example:t9> <urn:example:cars> 3 .")

    fuseki.before_update = slip_in
    alice.push()
    assert any("t9" in line for line in fuseki.lines("rail", G))
    assert not alice.changes()["changed"] and alice.rows(
        "SELECT ?n { <urn:example:t9> <urn:example:cars> ?n }"
    )


def test_a_push_whose_answer_was_lost_is_recognised(alice, fuseki):
    alice.out()
    alice.update(ADD)

    def lose_the_answer():
        fuseki.after_update = None
        raise FusekiTimeout(60)

    fuseki.after_update = lose_the_answer
    assert alice.push(status=504)["error"] == "push_unconfirmed"
    count = len(fuseki.lines("rail", G))
    again = alice.push()
    assert again["alreadyApplied"] and not again["pushed"]
    assert len(fuseki.lines("rail", G)) == count and not alice.changes()["changed"]


def test_a_copy_that_cannot_be_refreshed_does_not_turn_a_push_into_a_failure(alice, monkeypatch):
    alice.out()
    alice.update(ADD)

    def broken(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(WorkingStore, "finish_push", broken)
    done = alice.push()
    assert done["pushed"] and done["copy"] is None


def test_the_store_is_held_still_during_a_push_and_released_after_a_refusal(alice, fuseki, app):
    alice.out()
    alice.update(ADD)
    seen = []

    def meddle():
        fuseki.before_update = None
        owner = Owner("alice", "GitHubIdentity")
        store = app.app.state.working._stores[owner.directory]
        with pytest.raises(WorkingStoreError) as exc:
            store.update(RENAME, hidden=frozenset())
        seen.append(exc.value.code)

    fuseki.before_update = meddle
    alice.push()
    assert seen == ["push_in_progress"]
    fuseki.add("rail", G, "<urn:x> <urn:y> <urn:z> .")
    alice.update(RENAME)
    alice.push(status=409)
    alice.update("INSERT DATA { GRAPH <urn:n> { <urn:a> <urn:b> <urn:c> } }")


def test_a_push_that_was_never_released_lapses(tmp_path, monkeypatch):
    monkeypatch.setattr("holonbridge.working_store._PUSH_HOLD", 0.05)
    store = WorkingStore(tmp_path / "s", Owner("a", "T"), max_copy=1000, max_total=1000)
    _out(store, "<urn:a> <urn:b> <urn:c> .")
    store.begin_push(G)
    with pytest.raises(WorkingStoreError) as exc:
        store.update(ADD, hidden=frozenset())
    assert exc.value.code == "push_in_progress"
    time.sleep(0.06)
    store.update(ADD, hidden=frozenset())
    with pytest.raises(WorkingStoreError) as exc:
        store.finish_push(G, "", person="urn:p")  # must not wipe that change
    assert exc.value.code == "push_hold_lapsed" and store.changes(G).added


# --- whose store -----------------------------------------------------------------------------


def test_off_unless_a_directory_is_set(fuseki, settings, monkeypatch):
    settings.working_store_dir = None
    monkeypatch.setattr("holonbridge.server.make_client", lambda *a, **k: fuseki)
    with TestClient(create_app(settings)) as client:
        assert Api(client).describe(503)["error"] == "working_store_off"


def test_administrators_only(app, settings):
    jane = Api(app, "jane")
    for call in (
        lambda: jane.describe(403), lambda: jane.out(status=403), lambda: jane.update(ADD, 403),
        lambda: jane.push(status=403), lambda: jane.post("query", 403, query="ASK {}"),
        lambda: jane.post("discard", 403, everything=True), lambda: jane.changes(status=403),
    ):
        assert call() == "admin role required"
    assert not settings.working_store_dir.exists()


def test_refused_while_acting_as_someone_else(app, alice):
    app.app.state.acting_as.set(real_person="urn:rail:person:alice", target_person="urn:rail:person:bob")
    assert alice.describe(409)["error"] == "acting_as"


def test_each_login_and_each_instance_has_its_own_store(app, alice):
    alice.out()
    assert alice.describe()["copies"]
    for other in (Api(app, "bob"), Api(app, instance="laptop")):
        assert other.describe()["copies"] == []
        assert other.rows("SELECT * { ?s ?p ?o }") == []
    assert Api(app, instance="../../etc").describe(400)["error"] == "bad_instance"


def test_owner_directories_never_collide():
    owners = [
        Owner("a_b", "T"), Owner("a.b", "T"), Owner("a/b", "T"), Owner("a_b", "U"),
        Owner("a_b", "T", "x"), Owner("..", "T"), Owner("A_B", "T"),
    ]
    names = {o.directory for o in owners}
    assert len(names) == len(owners)
    assert all("/" not in n and "." not in n for n in names)


def test_a_store_survives_a_restart(fuseki, settings, monkeypatch):
    monkeypatch.setattr("holonbridge.server.make_client", lambda *a, **k: fuseki)
    with TestClient(create_app(settings)) as client:
        Api(client).out()
        Api(client).update(ADD)
    with TestClient(create_app(settings)) as client:
        assert Api(client).changes()["added"] == 2
        assert Api(client).push()["pushed"]


# --- several datasets ------------------------------------------------------------------------


def test_copies_from_two_datasets_join_and_each_goes_home(app, fuseki, alice):
    books = Api(app, dataset="books")
    alice.out()
    books.out("urn:books:list")
    joined = alice.rows(
        "SELECT ?name { ?b <urn:example:about> ?t . ?t <urn:example:name> ?name }"
    )
    assert joined == [{"name": "Elizabeth"}]

    alice.update("INSERT DATA { GRAPH <urn:books:list> { <urn:example:b2> <urn:p> <urn:o> } }")
    rail_audit = len(fuseki.lines("rail", "urn:rail:audit"))
    done = alice.push("urn:books:list")  # the request still names "rail"
    assert done["dataset"] == "books"
    assert "<urn:example:b2> <urn:p> <urn:o>" in fuseki.lines("books", "urn:books:list")
    assert not fuseki.lines("rail", "urn:books:list")
    log = "\n".join(fuseki.lines("books", "urn:books:audit"))
    assert "/working/push" in log and "urn:books:person:alice" in log
    assert len(fuseki.lines("rail", "urn:rail:audit")) == rail_audit


def test_losing_a_dataset_hides_its_copies(app, fuseki, alice):
    books = Api(app, dataset="books")
    alice.out()
    books.out("urn:books:list")
    fuseki.ds("books").update(f"DELETE DATA {{ GRAPH <urn:books:holons> {{ {ADMIN.format(ds='books', who='alice')} }} }}")

    seen = alice.describe()
    assert [c["graph"] for c in seen["copies"]] == [G] and seen["hidden"] == ["urn:books:list"]
    assert alice.rows("SELECT * { GRAPH <urn:books:list> { ?s ?p ?o } }") == []
    assert alice.rows("SELECT * FROM <urn:books:list> { ?s <urn:example:about> ?o }") == []
    assert alice.changes("urn:books:list", 403)["error"] == "source_access_lost"
    assert alice.push("urn:books:list", 403)["error"] == "source_access_lost"
    leak = f"INSERT {{ GRAPH <{G}> {{ ?s ?p ?o }} }} WHERE {{ GRAPH <urn:books:list> {{ ?s ?p ?o }} }}"
    assert alice.update(leak, 403)["error"] == "hidden_copies"
    alice.post("discard", graph="urn:books:list")
    alice.update(ADD)


def test_one_name_from_two_datasets_is_refused(app, fuseki, alice):
    fuseki.add("books", G, "<urn:a> <urn:b> <urn:c> .")
    alice.out()
    assert Api(app, dataset="books").out(status=409)["error"] == "graph_name_taken"


# --- the gates -------------------------------------------------------------------------------


def test_shacl_judges_the_result_so_a_removal_can_be_refused(alice, fuseki):
    fuseki.add("rail", "urn:rail:shacl", SHAPES)
    alice.out()
    alice.update(f'DELETE DATA {{ GRAPH <{G}> {{ <urn:example:t1> <urn:example:name> "Elizabeth" }} }}')
    before = fuseki.lines("rail", G)
    assert alice.push(status=422)["error"] == "shacl_violation"
    assert fuseki.lines("rail", G) == before
    alice.update(f'INSERT DATA {{ GRAPH <{G}> {{ <urn:example:t1> <urn:example:name> "Lizzie" }} }}')
    assert alice.push()["validated"]
    assert not [n for n in fuseki.ds("rail").named_graphs() if "scratch" in n.value]


def test_an_old_violation_does_not_block_an_unrelated_push(alice, fuseki):
    fuseki.add("rail", G, "<urn:example:nameless> a <urn:example:Train> .")
    fuseki.add("rail", "urn:rail:shacl", SHAPES)
    alice.out()
    alice.update(ADD)
    assert alice.push()["pushed"]


@pytest.mark.parametrize(("graph", "role"), [("urn:rail:events", "event"), ("urn:rail:scene", "scene")])
def test_fluent_state_can_be_copied_but_not_pushed(alice, fuseki, graph, role):
    out = alice.out(graph)
    assert not out["pushable"] and role in out["note"]
    alice.update(f"INSERT DATA {{ GRAPH <{graph}> {{ <urn:a> <urn:b> <urn:c> }} }}")
    assert alice.push(graph, 409)["error"] == "fluent_state"
    assert not fuseki.lines("rail", graph)


def test_the_lifecycle_freeze_applies(alice):
    alice.out()
    alice.update(f"INSERT DATA {{ GRAPH <{G}> {{ <urn:example:t1> <{LIFECYCLE_PROPERTY}> <urn:f> }} }}")
    assert alice.push(status=409)["error"] == "lifecycle_governed"


def test_the_audit_graph_cannot_be_written_through_a_push(alice, fuseki):
    alice.out("urn:rail:audit")
    alice.update("INSERT DATA { GRAPH <urn:rail:audit> { <urn:a> <urn:b> <urn:forged> } }")
    alice.push("urn:rail:audit", 403)
    assert not any("forged" in line for line in fuseki.lines("rail", "urn:rail:audit"))


def test_emptying_a_graph_needs_saying_twice(alice, fuseki):
    fuseki.add("rail", G, "".join(f"<urn:s{i}> <urn:p> <urn:o> .\n" for i in range(30)))
    alice.out()
    alice.update("DROP ALL")
    assert alice.push(status=409)["error"] == "push_would_shrink_graph"
    assert len(fuseki.lines("rail", G)) == 36
    assert alice.push(force_shrink=True)["pushed"]
    assert not fuseki.lines("rail", G)


def test_a_push_evaluates_triggers_once_it_has_landed(alice, monkeypatch):
    calls = []

    async def spy(client, conn, **kw):
        calls.append((conn.dataset, kw["graphs"], kw["touched"]))

    monkeypatch.setattr(routes, "after_write", spy)
    alice.out()
    alice.update(ADD)
    alice.push(dry_run=True)
    assert calls == []
    alice.push()
    assert calls == [("rail", [G], frozenset({f"{RDF}type", "urn:example:name"}))]


# --- blank nodes and RDF 1.2 -----------------------------------------------------------------

BNODES = "<urn:a> <urn:has> [ <urn:v> 1 ] . <urn:a> <urn:p> <urn:b> {| <urn:by> <urn:kurt> |} ."


def test_new_blank_nodes_can_be_pushed_and_untouched_ones_do_not_matter(alice, fuseki):
    fuseki.add("rail", G, BNODES)
    alice.out()
    alice.update(f"INSERT DATA {{ GRAPH <{G}> {{ <urn:c> <urn:p> <urn:d> {{| <urn:by> <urn:chloe> |}} }} }}")
    assert alice.changes()["blockedByBlankNodes"] == []
    assert alice.push()["pushed"]
    assert sum("reifies" in line for line in fuseki.lines("rail", G)) == 2
    assert not alice.changes()["changed"]


@pytest.mark.parametrize(
    "edit",
    [
        "DELETE {{ GRAPH <{g}> {{ ?x <urn:v> 1 }} }} WHERE {{ GRAPH <{g}> {{ ?x <urn:v> 1 }} }}",
        "INSERT {{ GRAPH <{g}> {{ ?x <urn:w> 2 }} }} WHERE {{ GRAPH <{g}> {{ ?x <urn:v> 1 }} }}",
        "DELETE WHERE {{ GRAPH <{g}> {{ ?r <urn:by> <urn:kurt> }} }}",
    ],
)
def test_changing_an_existing_blank_node_is_refused_whole(alice, fuseki, edit):
    fuseki.add("rail", G, BNODES)
    alice.out()
    alice.update(edit.format(g=G))
    alice.update(ADD)
    before = fuseki.lines("rail", G)
    assert alice.push(status=409)["error"] == "blank_nodes"
    assert fuseki.lines("rail", G) == before


def test_same_graph_ignores_labels_and_nothing_else():
    def g(text):
        return parse_ntriples(text)

    a = g('_:x <urn:p> "1" .\n<urn:s> <urn:p> _:x .\n_:y <urn:p> "2" .')
    assert same_graph(a, g('_:n <urn:p> "2" .\n_:m <urn:p> "1" .\n<urn:s> <urn:p> _:m .'))
    assert not same_graph(a, g('_:n <urn:p> "2" .\n_:m <urn:p> "1" .\n<urn:s> <urn:p> _:n .'))
    assert not same_graph(a, g('_:x <urn:p> "1" .\n<urn:s> <urn:p> _:x .'))
    assert not same_graph(g("<urn:a> <urn:b> <urn:c> ."), g("<urn:a> <urn:b> <urn:d> ."))


# --- no way out ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "SELECT * { SERVICE <http://169.254.169.254/> { ?s ?p ?o } }",
        "select*{service<http://x/>{?s ?p ?o}}",
        "SELECT * { ?s ?p 1SERVICE<http://x/>{} }",
        "SELECT * { ?s ?p true.SERVICE SILENT ?x { ?a ?b ?c } }",
        "SELECT * { ?s ?p '#' . SERVICE <http://x/> {} }",
        "SELECT * { ?s ?p <http://x/#> . SERVICE <http://x/> {} }",
        "SELECT * { FILTER(1<2)SERVICE<http://x/>{} FILTER(3>2) }",
        "SELECT * { ?s ?p \"\"\"a\"b\"\"\" SERVICE <http://x/> {} }",
        "LOAD <http://x/> INTO GRAPH <urn:g>",
        "INSERT DATA { <urn:a> <urn:b> <urn:c> };LOAD<http://x/>",
        "# SELECT\nLOAD SILENT <http://x/>",
    ],
)
def test_anything_that_would_fetch_is_refused(text):
    with pytest.raises(WorkingStoreError) as exc:
        refuse_egress(text)
    assert exc.value.code == "no_network_access"


@pytest.mark.parametrize(
    "text",
    [
        'SELECT ?service { ?service ex:SERVICE "SERVICE <http://x/>" }',
        "PREFIX load: <urn:LOAD#> SELECT * { load:a load:LOAD $load } # SERVICE",
        "SELECT * { <http://x/SERVICE> ?p '''LOAD''' }",
        "SELECT * { _:service <urn:p> ex:a\\-service }",
    ],
)
def test_the_words_alone_are_harmless(text):
    refuse_egress(text, update=False)


def test_the_routes_refuse_them(alice):
    q = "SELECT * { SERVICE <http://127.0.0.1:9/> { ?s ?p ?o } }"
    assert alice.post("query", 400, query=q)["error"] == "no_network_access"
    assert alice.update("LOAD <http://127.0.0.1:9/>", 400)["error"] == "no_network_access"


# --- answers ---------------------------------------------------------------------------------


def test_query_forms_and_limits(alice, settings):
    alice.out()
    assert alice.post("query", query="ASK { ?s <urn:example:cars> 9 }")["boolean"] is True
    built = alice.post("query", query="CONSTRUCT WHERE { ?s <urn:example:cars> ?n }")
    assert built["triples"] == 2 and "urn:example:t1" in built["turtle"]
    settings.working_store_max_rows = 2
    some = alice.post("query", query="SELECT * { ?s ?p ?o }")
    assert some["truncated"] and len(some["results"]["bindings"]) == 2
    assert alice.post("query", 400, query="SELECT nonsense")["error"] == "query_failed"
    assert alice.update("INSERT nonsense", 400)["error"] == "update_failed"


def test_results_carry_rdf_12_terms(alice):
    alice.update(
        'INSERT DATA { GRAPH <urn:n> { <urn:a> <urn:p> "hi"@en--ltr , <<( <urn:x> <urn:y> 1 )>> } }'
    )
    rows = alice.post("query", query="SELECT ?o { ?s ?p ?o }")["results"]["bindings"]
    by_type = {r["o"]["type"]: r["o"] for r in rows}
    assert by_type["literal"] == {"type": "literal", "value": "hi", "xml:lang": "en", "its:dir": "ltr"}
    assert by_type["triple"]["value"]["object"]["datatype"] == f"{XSD}integer"


def test_size_limits(alice, app, settings, fuseki):
    settings.working_store_max_copy = 5
    assert alice.out(status=413)["error"] == "graph_too_large"
    settings.working_store_max_copy = 100
    app.app.state.working._limits["max_total"] = 7
    bob = Api(app, "bob")
    bob.out()
    fuseki.add("rail", "urn:rail:b", "<urn:a> <urn:b> <urn:c>, <urn:d> .")
    assert bob.out("urn:rail:b", 413)["error"] == "working_store_full"
    bob.update(ADD)
    assert bob.update(RENAME, 413)["error"] == "working_store_full"


def test_discarding_and_the_counts_that_would_argue_for_a_scratch_store(alice, settings):
    alice.out()
    alice.update(ADD)
    assert alice.post("discard", graph=G)["changesLost"] == {"added": 2, "removed": 0}
    alice.out()
    alice.update(ADD)
    alice.push()
    alice.update("INSERT DATA { GRAPH <urn:notes> { <urn:a> <urn:b> <urn:c> } }")
    assert alice.post("discard", graph="urn:notes")["private"]
    assert alice.post("discard", 404, graph="urn:nothing")["error"] == "no_such_graph"
    assert alice.post("discard", 400, graph="not an iri")["error"] == "bad_iri"
    alice.post("discard", 400)
    assert alice.post("discard", everything=True)["copies"] == 1
    seen = alice.describe()
    assert seen["copies"] == [] == seen["privateGraphs"]
    assert seen["counts"] == {"copied": 2, "pushed": 1, "discarded": 2, "discardedWithChanges": 1}
    assert not list(settings.working_store_dir.glob("*/base/*"))


# --- the local half --------------------------------------------------------------------------


@pytest.fixture
def local(tmp_path):
    return WorkingStore(tmp_path / "s", Owner("a", "T"), max_copy=1000, max_total=1000)


def _out(store, text, **kw):
    return store.check_out(G, text, bank="local", dataset="rail", person="urn:p", **kw)


LEXICAL = "\n".join(
    f'<urn:s{i}> <urn:p> "{v}"^^<{XSD}{t}> .'
    for i, (v, t) in enumerate(
        [("01", "integer"), ("1.50", "decimal"), ("1", "boolean"), ("1.0E0", "double"),
         ("2026-01-01T00:00:00.000+00:00", "dateTime"), ("P1Y0M", "duration"), ("abc", "integer")]
    )
)


def test_a_literal_oxigraph_normalises_is_not_a_change(local):
    _out(local, LEXICAL)
    assert not local.changes(G)


def test_a_removal_is_reported_as_the_source_wrote_it(local):
    _out(local, LEXICAL + f'\n<urn:s0> <urn:p> "1"^^<{XSD}integer> .')
    local.update(f"DELETE WHERE {{ GRAPH <{G}> {{ <urn:s0> ?p ?o }} }}", hidden=frozenset())
    assert sorted(local.changes(G).removed) == [
        f'<urn:s0> <urn:p> "01"^^<{XSD}integer>', f'<urn:s0> <urn:p> "1"^^<{XSD}integer>',
    ]


def test_normalised_literals_inside_triple_terms(local):
    _out(local, f'_:r <{RDF}reifies> <<( <urn:a> <urn:p> "01"^^<{XSD}integer> )>> .')
    assert not local.changes(G)


def test_an_interrupted_copy_is_never_read_as_a_deletion(local):
    _out(local, "<urn:a> <urn:b> <urn:c> .")

    class Dies:
        def __init__(self, db):
            self._db = db

        def __getattr__(self, name):
            return getattr(self._db, name)

        def __len__(self):
            return len(self._db)

        def bulk_extend(self, quads):
            raise KeyboardInterrupt

    local._db = Dies(local._store())
    with pytest.raises(KeyboardInterrupt):
        _out(local, "<urn:a> <urn:b> <urn:d> .")
    local.close()

    again = WorkingStore(local.directory, local.owner, max_copy=1000, max_total=1000)
    for call in (lambda: again.changes(G), lambda: again.begin_push(G)):
        with pytest.raises(WorkingStoreError) as exc:
            call()
        assert exc.value.code == "copy_incomplete"
    asked = again.query(f"ASK {{ GRAPH <{G}> {{ ?s ?p ?o }} }}", hidden=frozenset(), limit=1)
    assert asked["boolean"] is False
    _out(again, "<urn:a> <urn:b> <urn:d> .")
    assert not again.changes(G)


def test_unreadable_records_stop_the_store_instead_of_being_guessed(local):
    _out(local, "<urn:a> <urn:b> <urn:c> .")
    local._meta_path.write_text("{oops")
    fresh = WorkingStore(local.directory, local.owner, max_copy=10, max_total=10)
    with pytest.raises(WorkingStoreError) as exc:
        fresh.changes(G)
    assert exc.value.code == "working_store_damaged"


def test_a_store_opened_elsewhere_says_so(local):
    _out(local, "<urn:a> <urn:b> <urn:c> .")
    second = WorkingStore(local.directory, local.owner, max_copy=10, max_total=10)
    with pytest.raises(WorkingStoreError) as exc:
        second.changes(G)
    assert (exc.value.status, exc.value.code) == (503, "working_store_unavailable")


async def test_idle_stores_close_and_reopen(tmp_path):
    stores = WorkingStores(tmp_path, max_open=2)
    owners = [Owner(f"p{i}", "T") for i in range(5)]
    try:
        for owner in owners * 2:
            await stores.run(owner, lambda s: s.describe(hidden=frozenset()))
            await stores.run(
                owner,
                lambda s: s.update("INSERT DATA { GRAPH <urn:n> { <urn:a> <urn:b> <urn:c> } }", hidden=frozenset()),
            )
            assert sum(s.is_open for s in stores._stores.values()) <= 2
        got = await asyncio.gather(
            *(stores.run(o, lambda s: s.describe(hidden=frozenset())) for o in owners)
        )
        assert [g["privateGraphs"][0]["triples"] for g in got] == [1] * 5
    finally:
        await stores.aclose()


async def test_a_refusal_does_not_keep_a_closed_store_locked(tmp_path):
    """pyoxigraph unlocks a directory only when nothing refers to the store any more, and a
    traceback refers to every local variable on the way."""
    stores, kept = WorkingStores(tmp_path, max_open=1), []
    a, b = Owner("a", "T"), Owner("b", "T")
    try:
        for _ in range(3):
            for owner in (a, b):
                with pytest.raises(WorkingStoreError) as exc:
                    await stores.run(owner, lambda s: s.discard("urn:nothing"))
                assert exc.value.code == "no_such_graph"
                kept.append(exc.value)
    finally:
        await stores.aclose()


async def test_a_slow_query_times_out_and_keeps_only_its_own_store_busy(tmp_path, monkeypatch):
    monkeypatch.setattr("holonbridge.working_store._LOCK_WAIT", 0.05)
    stores, release = WorkingStores(tmp_path), threading.Event()
    slow, other = Owner("slow", "T"), Owner("other", "T")
    try:
        started = time.monotonic()
        with pytest.raises(WorkingStoreError) as exc:
            await stores.run(slow, lambda s: release.wait(10), timeout=0.1)
        assert exc.value.code == "query_timeout" and time.monotonic() - started < 5
        with pytest.raises(WorkingStoreError) as exc:
            await stores.run(slow, lambda s: 1)
        assert exc.value.code == "working_store_busy"
        assert await stores.run(other, lambda s: 2) == 2
        release.set()
        monkeypatch.setattr("holonbridge.working_store._LOCK_WAIT", 5)
        assert await stores.run(slow, lambda s: 3) == 3
    finally:
        release.set()
        await stores.aclose()


# --- MCP -------------------------------------------------------------------------------------


async def test_the_mcp_tools_reach_the_routes(monkeypatch, app):
    from holonbridge_mcp import session
    from holonbridge_mcp.tools import working as tools

    sent = []

    async def call(method, path, *, json_body=None, params=None, text=False):
        r = app.request(method, path, json=json_body, params=params, headers=Api(app).headers)
        sent.append((path, r.status_code))
        return r.json()

    monkeypatch.setattr(tools, "_call", call)
    await tools.check_out_graph(G)
    await tools.update_working_store(ADD)
    assert (await tools.compare_working_graph(G))["added"] == 2
    assert (await tools.push_working_graph(G, dry_run=True))["dryRun"]
    assert (await tools.push_working_graph(G))["pushed"]
    assert (await tools.query_working_store("ASK { <urn:example:t3> ?p ?o }"))["boolean"]
    assert (await tools.get_working_store())["copies"]
    await tools.discard_working_graph(everything=True)
    assert {status for _, status in sent} == {200}

    names = {t.name for t in await session.mcp.list_tools()}
    assert {"check_out_graph", "push_working_graph", "discard_working_graph"} <= names


def test_the_mcp_process_names_its_instance(monkeypatch):
    from holonbridge_mcp import session

    monkeypatch.setattr(session, "INSTANCE", "")
    assert "X-Holon-Instance" not in session._headers()
    monkeypatch.setattr(session, "INSTANCE", "studio")
    assert session._headers()["X-Holon-Instance"] == "studio"


def test_the_records_name_the_owner_for_the_operator(alice, settings):
    alice.out()
    (path,) = settings.working_store_dir.glob("*/copies.json")
    assert path.parent.name.startswith("alice-")
    assert json.loads(path.read_text())["owner"]["externalId"] == "alice"
    assert path.parent.stat().st_mode & 0o077 == 0
