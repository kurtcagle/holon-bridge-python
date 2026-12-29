"""Evidence is not a command: a candidate carrying fluent state cannot be approved.

Real ``propose_pipeline_candidate``, ``approve_candidate``, ``write_turtle_to_graph`` and
``get_candidate`` against rdflib's SPARQL engine. Fluent state is a current value, a pointer to
the current assertion, a ledger entry and the predicates that tie one to a fluent. Approval
refuses a candidate that has any: nothing is merged, it stays Pending, and it can be rejected.
"""

from __future__ import annotations

import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from holonbridge import evidence
from holonbridge.acl import Animus
from holonbridge.conn import Conn
from holonbridge.config import Settings
from holonbridge.deps import get_client, require_animus, require_conn
from holonbridge.routes import triggers as trigger_routes
from holonbridge.triggers import (
    CandidateError,
    CandidateUnreadable,
    FluentStateInEvidence,
    approve_candidate,
    get_candidate,
    propose_pipeline_candidate,
    reject_candidate,
)

from ._identity import PERSON_IRI
from ._rdfstore import RdfStore

HOLON = "https://w3id.org/holon/"
HEVT = "https://w3id.org/holon/event/"
EX = "urn:ex:"
FLUENT = f"{EX}fluent:stock"
HOLDER = f"{EX}warehouse"
CONN = Conn(base_url="http://localhost:3030", dataset="ev", overridden=False, bank_name="local")
SCENE = CONN.scene_graph
TARGET = f"{EX}working"
CANDIDATES = CONN.graph("candidates")

PREFIXES = f"""@prefix holon: <{HOLON}> .
@prefix hevt: <{HEVT}> .
@prefix ex: <{EX}> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""

ORDINARY = "ex:warehouse a ex:Site ; ex:label \"North\" ."
VALUE = f"<{FLUENT}> holon:currentValue 99 ."
POINTER = f"<{FLUENT}> holon:currentAssertion ex:assertion-9 ."
ASSERTION = "ex:assertion-9 a hevt:StateAssertion ; hevt:hasValue 99 ; hevt:forFluent ex:fluent:stock ."


def _animus() -> Animus:
    return Animus("x", "GitHubIdentity", person=PERSON_IRI, real_person=PERSON_IRI)


async def _propose(store, turtle: str, *, target: str = TARGET) -> str:
    return await propose_pipeline_candidate(
        store, CONN, pipeline_id="p", stage_id="s", message_iri=f"{EX}message:1",
        turtle=PREFIXES + turtle, target_graph=target,
    )


async def _approve(store, iri: str, **kw):
    store.admin = True
    candidate = await get_candidate(store, CONN, iri)
    return await approve_candidate(store, CONN, candidate, animus=_animus(), **kw)


def _graph(store, iri: str) -> Graph:
    g = Graph()
    for t in store.ds.graph(URIRef(iri)):
        g.add(t)
    return g


@pytest.fixture
def store():
    s = RdfStore()
    s.ds.graph(URIRef(SCENE)).add((URIRef(FLUENT), URIRef(f"{HOLON}currentValue"), Literal(1)))
    return s


# --- detection ------------------------------------------------------------------------


def test_nothing_is_found_in_ordinary_evidence():
    assert evidence.fluent_state_triples(PREFIXES + ORDINARY) == ()


def test_each_kind_of_fluent_state_is_found_and_the_rest_is_not():
    text = PREFIXES + "\n".join([ORDINARY, VALUE, POINTER, ASSERTION,
                                 "ex:other hevt:supersedes ex:assertion-8 .",
                                 "ex:other2 hevt:invalidatedAt \"2026-01-01T00:00:00Z\"^^xsd:dateTime ."])
    found = evidence.fluent_state_triples(text)
    got = {(str(s), str(p)) for s, p, _ in found}
    assert (FLUENT, f"{HOLON}currentValue") in got and (FLUENT, f"{HOLON}currentAssertion") in got
    assert (f"{EX}other", f"{HEVT}supersedes") in got and (f"{EX}other2", f"{HEVT}invalidatedAt") in got
    # every triple of the ledger entry counts, not only the predicate that gave it away
    entry = {str(p) for s, p, _ in found if str(s) == f"{EX}assertion-9"}
    assert entry == {str(RDF.type), f"{HEVT}hasValue", f"{HEVT}forFluent"}
    assert len(found) == 7  # value, pointer, three ledger triples, supersedes, invalidatedAt
    assert f"{EX}warehouse" not in {str(s) for s, _, _ in found}


def test_declaring_a_fluent_is_modelling_and_is_not_found():
    text = PREFIXES + f"<{FLUENT}> holon:fluentProperty ex:stockLevel . ex:warehouse ex:holds <{FLUENT}> ."
    assert evidence.fluent_state_triples(text) == ()


def test_a_ledger_entry_is_recognised_by_its_type_alone():
    assert len(evidence.fluent_state_triples(PREFIXES + "ex:a a hevt:StateAssertion ; hevt:hasValue 3 .")) == 2


def test_a_ledger_entry_is_recognised_by_forfluent_alone():
    found = evidence.fluent_state_triples(
        PREFIXES + 'ex:a hevt:forFluent ex:f ; hevt:hasValue 3 ; ex:note "x" .'
    )
    assert len(found) == 3


def test_empty_turtle_has_no_fluent_state():
    assert evidence.fluent_state_triples("") == () and evidence.fluent_state_triples("   ") == ()


def test_turtle_that_does_not_parse_cannot_be_cleared():
    for text in ("this is { not turtle", VALUE, PREFIXES + "ex:a ex:b"):
        with pytest.raises(evidence.UnreadableEvidence):
            evidence.fluent_state_triples(text)


RDF_12 = "ex:claim <http://www.w3.org/1999/02/22-rdf-syntax-ns#reifies> <<( ex:site ex:is ex:open )>> ."
STATED = {
    "beside a triple term": VALUE + RDF_12,
    "beside a language direction": VALUE + ' ex:a ex:b "x"@en--ltr .',
    "annotated": f"<{FLUENT}> holon:currentValue 99 {{| ex:by ex:kurt |}} .",
    "with a reifier": f"<{FLUENT}> holon:currentValue 99 ~ ex:claim .",
    "as an annotation": "ex:a ex:b ex:c {| hevt:forFluent ex:f |} .",
    "after a comment that ends at a carriage return": "ex:a ex:b ex:c . # note\r " + VALUE + "\n",
    "with carriage returns for line ends": f"<{FLUENT}>\rholon:currentValue\r99 .",
    "beside an unusual IRI": VALUE + " ex:a ex:b <http://x/a|b> .",
    "beside a relative IRI": VALUE + " ex:a ex:b <c> .",
    "relative to a base": f"@base <{HOLON}> . <{FLUENT}> <currentValue> 99 .",
    "through a dot segment": f"<{FLUENT}> <https://w3id.org/x/../holon/currentValue> 99 .",
    "through a prefix with one": f"@prefix d: <{HOLON}x/../> . <{FLUENT}> d:currentValue 99 .",
    "with an escape": f"<{FLUENT}> <{HOLON}\\u0063urrentValue> 99 .",
    "an entry known by its type": "@prefix d: <https://w3id.org/./holon/event/> . ex:a a d:StateAssertion .",
}


@pytest.mark.parametrize("text", STATED.values(), ids=STATED.keys())
def test_stated_fluent_state_is_found_however_it_is_written(text):
    found = evidence.fluent_state_triples(PREFIXES + text)
    assert found and all(evidence.describe(t)["p"].startswith("<") for t in found)


def test_a_byte_order_mark_hides_nothing():
    assert len(evidence.fluent_state_triples("\ufeff" + PREFIXES + VALUE)) == 1


QUOTED = (
    "ex:claim <http://www.w3.org/1999/02/22-rdf-syntax-ns#reifies> "
    f"<<( <{FLUENT}> holon:currentValue 99 )>> ."
)


def test_a_value_that_is_only_quoted_is_not_fluent_state():
    assert evidence.fluent_state_triples(PREFIXES + QUOTED) == ()
    assert evidence.fluent_state_triples(PREFIXES + RDF_12) == ()


def test_the_switch_refuses_a_quoted_value_too(monkeypatch):
    monkeypatch.setattr(evidence, "REFUSE_QUOTED_STATE", True)
    nested = f"ex:a ex:says <<( ex:b ex:says <<( <{FLUENT}> holon:currentValue 99 )>> )>> ."
    for text in (QUOTED, nested):
        [(subject, predicate, _)] = evidence.fluent_state_triples(PREFIXES + text)
        assert (str(subject), str(predicate)) == (FLUENT, f"{HOLON}currentValue")
    assert evidence.fluent_state_triples(PREFIXES + RDF_12) == ()


def test_without_the_parser_nothing_is_cleared(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyoxigraph", None)
    with pytest.raises(evidence.UnreadableEvidence, match="not installed"):
        evidence.fluent_state_triples(PREFIXES + ORDINARY)


def test_the_order_is_sorted_and_so_stable():
    found = evidence.fluent_state_triples(PREFIXES + POINTER + "\n" + VALUE + "\n" + ASSERTION)
    assert list(found) == sorted(found, key=lambda t: tuple(map(str, t)))


# --- approval -------------------------------------------------------------------------


async def test_clean_evidence_is_merged_as_before(store):
    iri = await _propose(store, ORDINARY)
    result = await _approve(store, iri)
    assert result["ok"] is True and "diverted" not in result
    assert len(_graph(store, TARGET)) == 2
    assert (await get_candidate(store, CONN, iri)).status == "Approved"


async def test_evidence_carrying_fluent_state_is_refused_whole_and_stays_pending(store):
    iri = await _propose(store, "\n".join([ORDINARY, VALUE, POINTER, ASSERTION]), target=SCENE)
    scene_before = set(_graph(store, SCENE))
    with pytest.raises(FluentStateInEvidence) as err:
        await _approve(store, iri)
    assert len(err.value.triples) == 5
    # nothing merged: not the fluent state, and not the ordinary triples either
    assert set(_graph(store, SCENE)) == scene_before
    assert (URIRef(HOLDER), None, None) not in _graph(store, SCENE)
    assert (await get_candidate(store, CONN, iri)).status == "Pending"


async def test_a_refusal_writes_nothing_at_all(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    before = len(store.updates)
    with pytest.raises(FluentStateInEvidence):
        await _approve(store, iri)
    assert store.updates[before:] == []


@pytest.mark.parametrize("text", [STATED["beside a triple term"], STATED["annotated"]])
async def test_rdf_12_evidence_is_checked_like_any_other(store, text):
    iri = await _propose(store, text, target=SCENE)
    before = len(store.updates)
    with pytest.raises(FluentStateInEvidence):
        await _approve(store, iri)
    assert store.updates[before:] == []
    assert (await get_candidate(store, CONN, iri)).status == "Pending"


async def test_rdf_12_evidence_without_fluent_state_is_merged_as_it_was_staged(store, monkeypatch):
    posted = []

    async def post_graph(conn, graph_iri, turtle):  # rdflib, behind the stub, cannot read it
        posted.append((graph_iri, turtle))

    monkeypatch.setattr(store, "post_graph", post_graph)
    iri = await _propose(store, RDF_12 + QUOTED)
    await _approve(store, iri)
    assert posted == [(TARGET, PREFIXES + RDF_12 + QUOTED)]
    assert (await get_candidate(store, CONN, iri)).status == "Approved"


async def test_evidence_that_cannot_be_read_is_refused_and_can_be_rejected(store):
    iri = await _propose(store, "ex:a ex:b")
    before = len(store.updates)
    with pytest.raises(CandidateUnreadable):
        await _approve(store, iri)
    assert store.updates[before:] == []
    candidate = await get_candidate(store, CONN, iri)
    assert candidate.status == "Pending"
    await reject_candidate(store, CONN, candidate, animus=_animus(), reason="unreadable")
    assert (await get_candidate(store, CONN, iri)).status == "Rejected"


async def test_a_refusal_can_be_followed_by_a_rejection(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    with pytest.raises(FluentStateInEvidence):
        await _approve(store, iri)
    candidate = await get_candidate(store, CONN, iri)
    await reject_candidate(store, CONN, candidate, animus=_animus(), reason="carries fluent state")
    assert (await get_candidate(store, CONN, iri)).status == "Rejected"


async def test_a_decided_candidate_is_reported_as_decided_not_as_fluent_state(store):
    iri = await _propose(store, ORDINARY)
    await _approve(store, iri)
    candidate = await get_candidate(store, CONN, iri)
    with pytest.raises(CandidateError) as err:
        await approve_candidate(store, CONN, candidate, animus=_animus())
    assert not isinstance(err.value, FluentStateInEvidence)


def _app(store) -> FastAPI:
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(trigger_routes.router)

    async def _a() -> Animus:
        return _animus()

    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _a
    store.admin = True
    return app


async def test_unreadable_evidence_is_a_422_of_its_own(store):
    iri = await _propose(store, "ex:a ex:b")
    resp = TestClient(_app(store)).post(f"/candidate/{iri.rsplit(':', 1)[1]}/approve")
    assert (resp.status_code, resp.json()["detail"]["error"]) == (422, "evidence_unreadable")


async def test_the_refusal_is_a_422_that_names_the_triples(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    app = _app(store)
    cid = iri.rsplit(":", 1)[1]
    resp = TestClient(app).post(f"/candidate/{cid}/approve")
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["error"] == "fluent_state_in_evidence" and detail["total"] == 1
    assert detail["triples"][0]["p"] == f"<{HOLON}currentValue>"
    assert TestClient(app).get(f"/candidate/{cid}").json()["status"] == "Pending"


async def test_the_listing_of_offending_triples_is_capped_but_the_total_is_not(store, monkeypatch):
    monkeypatch.setattr(evidence, "MAX_LISTED", 2)
    iri = await _propose(store, "\n".join(f"<{FLUENT}{i}> holon:currentValue {i} ." for i in range(5)))
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(trigger_routes.router)

    async def _a() -> Animus:
        return _animus()

    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _a
    store.admin = True
    detail = TestClient(app).post(f"/candidate/{iri.rsplit(':', 1)[1]}/approve").json()["detail"]
    assert detail["total"] == 5 and len(detail["triples"]) == 2
