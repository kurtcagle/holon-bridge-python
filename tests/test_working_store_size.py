"""The running size of a working store, and the line logged for each call.

The size is what the limit is checked against and what an update answers with, so it must equal
a full count after every operation, successful or not. A full count is slow on a large store, so
it must also not happen where the size can be worked out.
"""

from __future__ import annotations

import logging
import random
import re
import threading

import pytest

ox = pytest.importorskip("pyoxigraph")

from holonbridge.working_store import (  # noqa: E402
    Owner,
    WorkingStore,
    WorkingStoreError,
    WorkingStores,
    data_quads,
    refuse_egress,
)

from .test_working_store import LEXICAL, XSD, G  # noqa: E402

NONE = frozenset()
NOTES = "urn:notes"


class Watched:
    """A store that counts how often it is scanned, and can fail where told to."""

    def __init__(self, db):
        self._db, self.scans, self.fail = db, 0, None

    def __getattr__(self, name):
        if name == self.fail:
            raise OSError("disk")
        return getattr(self._db, name)

    def __contains__(self, quad):
        return quad in self._db

    def __len__(self):
        self.scans += 1
        return len(self._db)

    def __iter__(self):
        return iter(self._db)


@pytest.fixture
def store(tmp_path):
    s = WorkingStore(tmp_path / "s", Owner("a", "T"), max_copy=1000, max_total=1000)
    s._db = Watched(s._store())
    s.update(f"INSERT DATA {{ GRAPH <{NOTES}> {{ <urn:a> <urn:b> 1, 2, 3 }} }}", hidden=NONE)
    s._db.scans = 0
    return s


def full_count(store):
    return sum(1 for _ in store._store())


def check_out(store, text, graph=G, **kw):
    return store.check_out(graph, text, bank="local", dataset="rail", person="urn:p", **kw)


def triples(n, name="s"):
    return "".join(f"<urn:{name}{i}> <urn:p> <urn:o> .\n" for i in range(n))


def update(store, text):
    out = store.update(text, hidden=NONE)
    assert out["triples"] == full_count(store) == store.known_size
    return out["triples"]


# --- updates that only name triples ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "size"),
    [
        ("INSERT DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 4 } }", 4),
        ("INSERT DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 1 } }", 3),  # there already
        ("INSERT DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 01, 4, 4, 04 } }", 4),
        ("INSERT DATA { <urn:a> <urn:b> 1 }", 4),  # another graph, so another triple
        ("INSERT DATA { GRAPH <urn:empty> { } }", 3),
        ("PREFIX : <urn:> BASE <urn:x> insert data { graph :notes { :a :b 5 . _:x :c [ :d 1 ] } } ;", 6),
        ("INSERT DATA { <urn:a> <urn:b> 9 } ; # DELETE\n INSERT DATA { <urn:a> <urn:b> 9, 8 }", 5),
        ("INSERT DATA { <urn:a> <urn:b> <urn:c> {| <urn:by> <urn:d> |} }", 6),
        ("INSERT DATA { <urn:a> <urn:b> '} ; CLEAR ALL ; {' }", 4),
        ("DELETE DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 1 } }", 2),
        ("DELETE DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 01, 1, 7 } }", 2),
        ("DELETE DATA { <urn:a> <urn:b> 1 }", 3),
        ("PREFIX : <urn:> INSERT DATA { :it\\'s :b '} ; CLEAR ALL ; {' }", 4),
        ("DELETE DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 1 } };\r\nDELETE DATA { GRAPH <urn:notes> { <urn:a> <urn:b> 1, 2 } }", 1),
    ],
)
def test_naming_triples_keeps_the_size_exact_without_a_scan(store, text, size):
    assert update(store, text) == size
    assert store._db.scans == 0


# --- everything else -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "size"),
    [
        ("DELETE WHERE { GRAPH <urn:notes> { ?s ?p 1 } }", 2),
        ("DELETE { GRAPH ?g { ?s ?p ?o } } INSERT { GRAPH ?g { ?s ?p 9 } } WHERE { GRAPH ?g { ?s ?p ?o } }", 1),
        ("INSERT { ?s ?p ?o } WHERE { GRAPH <urn:notes> { ?s ?p ?o } }", 6),
        ("CLEAR GRAPH <urn:notes>", 0),
        ("CLEAR ALL", 0),
        ("DROP GRAPH <urn:notes>", 0),
        ("CREATE GRAPH <urn:new>", 3),
        ("COPY <urn:notes> TO <urn:two>", 6),
        ("ADD <urn:notes> TO <urn:two>", 6),
        ("MOVE <urn:notes> TO <urn:two>", 3),
        ("INSERT DATA { <urn:a> <urn:b> 1 } ; DELETE DATA { <urn:a> <urn:b> 1 }", 3),
        ("INSERT DATA { <urn:a> <urn:b> 1 } ; CLEAR ALL", 0),
        ("INSERT DATA { <urn:a> <urn:b> 1 } # c\r; CLEAR ALL", 0),
        ("PREFIX : <urn:> INSERT DATA { :a :b 1 } ; COPY:notes TO:two", 7),
        ("PREFIX : <urn:> INSERT DATA { :a :b 1 } ; COPY :notes TO :two ;", 7),
    ],
)
def test_any_other_update_is_counted_once_and_exactly(store, text, size):
    assert update(store, text) == size
    assert store._db.scans == 1


def test_only_updates_that_name_every_triple_are_worked_out():
    def inserts(text):
        found = data_quads(text, refuse_egress(text))
        return found and (found[0], len(found[1]))

    assert inserts("INSERT DATA { <urn:a> <urn:b> 1, 01 }") == (True, 1)
    assert inserts("DELETE DATA { <urn:a> <urn:b> 1, 2 }") == (False, 2)
    for text in (
        "", "INSERT", "INSERT DATA", "INSERT DATA {", "INSERT DATA { oops }", "nonsense { }",
        "INSERT DATA { <urn:a> <urn:b> 1 } CLEAR ALL",
        "INSERT { <urn:a> <urn:b> 1 } WHERE { }",
        "WITH <urn:g> DELETE { ?s ?p ?o } WHERE { ?s ?p ?o }",
        "INSERT DATA " + "{" * 50 + "}" * 50,
    ):
        assert inserts(text) is None, text


# --- copies ----------------------------------------------------------------------------------


def test_copies_keep_the_size_exact(store):
    check_out(store, triples(10))
    assert store.known_size == full_count(store) == 13
    update(store, f"INSERT DATA {{ GRAPH <{G}> {{ <urn:mine> <urn:p> <urn:o> }} }}")
    check_out(store, triples(4), discard_changes=True)  # replaces the edited copy
    assert store.known_size == full_count(store) == 7

    update(store, f"DELETE DATA {{ GRAPH <{G}> {{ <urn:s0> <urn:p> <urn:o> }} }}")
    store.begin_push(G)
    store.finish_push(G, triples(3, "t"), person="urn:p")
    store.end_push()
    assert store.known_size == full_count(store) == 6

    store.discard(G)
    assert store.known_size == full_count(store) == 3
    store.discard(NOTES)
    assert store.known_size == full_count(store) == 0
    assert store._db.scans == 0


def test_two_spellings_of_one_number_count_once(store):
    check_out(store, LEXICAL + f'\n<urn:s0> <urn:p> "1"^^<{XSD}integer> .')
    assert store.known_size == full_count(store) == 3 + 7


def test_discarding_everything_leaves_nothing(store):
    check_out(store, triples(10))
    store.discard(None)
    assert store.known_size == full_count(store) == 0
    assert update(store, "INSERT DATA { <urn:a> <urn:b> 1 }") == 1


# --- failures and restarts -------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "INSERT nonsense",
        "INSERT DATA { <urn:x> <urn:b> 1 } ; nonsense",
        "INSERT DATA { <urn:x> <urn:b> ?v }",
        "DELETE DATA { _:b <urn:b> 1 }",
        "INSERT DATA { <urn:x> <urn:b> 1 } ; CREATE GRAPH <urn:notes>",
        "INSERT DATA { <urn:x> <urn:b> 1 } ; DROP GRAPH <urn:nowhere>",
    ],
)
def test_a_failed_update_changes_neither_the_store_nor_its_size(store, text):
    with pytest.raises(WorkingStoreError) as exc:
        store.update(text, hidden=NONE)
    assert exc.value.code == "update_failed"
    assert full_count(store) == 3 and store.known_size in (3, None)
    assert update(store, "INSERT DATA { <urn:y> <urn:b> 1 }") == 4


@pytest.mark.parametrize("step", ["update", "clear_graph", "bulk_extend", "remove_graph", "clear"])
def test_a_store_that_fails_part_way_is_counted_again(store, step):
    check_out(store, triples(5))
    store._db.fail = step
    with pytest.raises((WorkingStoreError, OSError)):
        if step == "update":
            store.update("INSERT DATA { <urn:y> <urn:b> 1 }", hidden=NONE)
        elif step == "remove_graph":
            store.discard(G)
        elif step == "clear":
            store.discard(None)
        else:
            check_out(store, triples(8))
    assert store.known_size is None
    store._db.fail = None
    update(store, "INSERT DATA { <urn:y> <urn:b> 1 }")


def test_a_reopened_store_is_counted_afresh(store):
    check_out(store, triples(5))
    store.close()
    assert store.known_size is None
    again = WorkingStore(store.directory, store.owner, max_copy=1000, max_total=1000)
    assert again.describe(hidden=NONE)["copies"] and again.known_size is None, "reading is free"
    assert update(again, "INSERT DATA { <urn:y> <urn:b> 1 }") == 9


# --- the limit -------------------------------------------------------------------------------


def test_the_limit_counts_what_is_there_now(store):
    store.max_total = 5
    update(store, f"INSERT DATA {{ GRAPH <{NOTES}> {{ <urn:a> <urn:b> 1, 2, 3 }} }}")  # none new
    assert update(store, "INSERT DATA { <urn:a> <urn:b> 4 }") == 4
    assert update(store, "INSERT DATA { <urn:a> <urn:b> 5 }") == 5
    for text in ("INSERT DATA { <urn:a> <urn:b> 6 }", "CLEAR ALL"):
        with pytest.raises(WorkingStoreError) as exc:
            store.update(text, hidden=NONE)
        assert exc.value.code == "working_store_full"
    with pytest.raises(WorkingStoreError) as exc:
        check_out(store, triples(1))
    assert exc.value.code == "working_store_full"
    store.discard(NOTES)
    check_out(store, triples(3))
    assert store.known_size == full_count(store) == 5


def test_one_update_can_still_go_past_the_limit(store):
    """As before: the size is checked before an update runs, not what it would add."""
    store.max_total = 4
    assert update(store, "INSERT DATA { <urn:a> <urn:b> 4, 5, 6 }") == 6


# --- any order -------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(8))
def test_the_size_is_right_after_any_sequence(store, seed):
    rng = random.Random(seed)
    store.max_total = 10_000

    def data():
        values = " , ".join(rng.choice(("1", "01", "2", "'2'", "3.0", "3.00")) for _ in range(3))
        return f"{{ GRAPH <urn:g{rng.randrange(3)}> {{ <urn:s{rng.randrange(4)}> <urn:p> {values} }} }}"

    def step():
        kind = rng.randrange(9)
        a, b = rng.sample(["urn:g0", "urn:g1", "urn:g2"], 2)
        if kind < 3:
            update(store, f"INSERT DATA {data()}")
        elif kind < 5:
            update(store, f"DELETE DATA {data()} ; DELETE DATA {data()}")
        elif kind == 5:
            update(store, f"{rng.choice(('COPY', 'MOVE', 'ADD'))} SILENT <{a}> TO <{b}>")
        elif kind == 6:
            update(store, f"DELETE WHERE {{ GRAPH <{a}> {{ ?s ?p 1 }} }}")
        elif kind == 7:
            check_out(store, triples(rng.randrange(6)), discard_changes=True)
        else:
            store.discard(rng.choice([G, None]))

    for _ in range(60):
        try:
            step()
        except WorkingStoreError as exc:
            assert exc.code in ("no_such_graph", "update_failed"), exc.message
        assert store.known_size in (None, full_count(store))


# --- the log ---------------------------------------------------------------------------------

LINE = re.compile(
    r"working-store op=(\S+) result=(\S+) pool_ms=(\d+\.\d) lock_ms=(\d+\.\d) work_ms=(\d+\.\d) "
    r"triples=(\d+|-) rows=(\d+|-)"
)


def logged(caplog):
    lines = [r.getMessage() for r in caplog.records if r.name == "holonbridge.working_store"]
    found = [LINE.fullmatch(line) for line in lines]
    assert all(found), lines
    return [m.groups() for m in found]


async def test_each_call_is_logged_with_sizes_and_nothing_private(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="holonbridge.working_store")
    stores, owner = WorkingStores(tmp_path), Owner("secret-login", "T")
    try:
        await stores.run(owner, lambda s: s.update("INSERT DATA { <urn:secret> <urn:p> 1, 2 }", hidden=NONE), op="update")
        await stores.run(owner, lambda s: s.query("SELECT * { <urn:secret> ?p ?o }", hidden=NONE, limit=9), op="query")
        for bad in ("SELECT secret", "SELECT * { SERVICE <urn:secret> {} }"):
            with pytest.raises(WorkingStoreError):
                await stores.run(owner, lambda s, bad=bad: s.query(bad, hidden=NONE, limit=9), op="query")
        with pytest.raises(KeyError):
            await stores.run(owner, lambda s: {}["secret"])
    finally:
        await stores.aclose()
    assert [(op, result, size, rows) for op, result, _, _, _, size, rows in logged(caplog)] == [
        ("update", "ok", "2", "-"),
        ("query", "ok", "2", "2"),
        ("query", "query_failed", "2", "-"),
        ("query", "no_network_access", "2", "-"),
        ("call", "KeyError", "2", "-"),
    ]
    assert "secret" not in caplog.text


async def test_waiting_is_logged_apart_from_working(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="holonbridge.working_store")
    stores, owner = WorkingStores(tmp_path), Owner("a", "T")
    entered, release = threading.Event(), threading.Event()

    def hold(_store):
        entered.set()
        release.wait(10)

    try:
        with pytest.raises(WorkingStoreError):
            await stores.run(owner, hold, op="slow", timeout=0.01)
        assert entered.wait(5)
        monkeypatch.setattr("holonbridge.working_store._LOCK_WAIT", 0.05)
        with pytest.raises(WorkingStoreError) as exc:
            await stores.run(owner, lambda s: None, op="refused")
        assert exc.value.code == "working_store_busy"
        monkeypatch.setattr("holonbridge.working_store._LOCK_WAIT", 10)
        threading.Timer(0.1, release.set).start()
        await stores.run(owner, lambda s: None, op="queued")
    finally:
        release.set()
        await stores.aclose()
    calls = {op: (result, float(lock), float(work)) for op, result, _, lock, work, _, _ in logged(caplog)}
    result, lock, work = calls["refused"]
    assert result == "working_store_busy" and lock >= 40 and work == 0
    result, lock, work = calls["queued"]
    assert result == "ok" and lock >= 80 and work < lock
    assert calls["slow"][2] >= 100
