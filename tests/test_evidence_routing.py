"""Evidence is not a command: approving a candidate never writes fluent state.

Real ``propose_pipeline_candidate``, ``approve_candidate``, ``write_turtle_to_graph`` and
``get_candidate`` against rdflib's SPARQL engine. Fluent state is a current value, a pointer to
the current assertion, a ledger entry and the predicates that tie one to a fluent; approval
merges the rest and records those as ``hev:DivertedClaim`` nodes on the candidate.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import RDF

from holonbridge import evidence
from holonbridge.acl import Animus
from holonbridge.conn import Conn
from holonbridge.config import Settings
from holonbridge.deps import get_client, require_animus, require_conn
from holonbridge.routes import triggers as trigger_routes
from holonbridge.triggers import (
    CandidateError,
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


def _claims(store, candidate: str) -> list[dict]:
    g = store.ds.graph(URIRef(CANDIDATES))
    out = []
    for node in g.objects(URIRef(candidate), URIRef(f"{HEVT}divertedClaim")):
        one = lambda p: next(iter(g.objects(node, URIRef(f"{HEVT}{p}"))), None)  # noqa: E731
        out.append({
            "s": one("claimSubject"), "st": one("claimSubjectText"),
            "p": one("claimPredicate"), "o": one("claimObject"), "ot": one("claimObjectText"),
            "type": (node, RDF.type, URIRef(f"{HEVT}DivertedClaim")) in g,
        })
    return out


@pytest.fixture
def store():
    s = RdfStore()
    s.ds.graph(URIRef(SCENE)).add((URIRef(FLUENT), URIRef(f"{HOLON}currentValue"), Literal(1)))
    return s


# --- the split ------------------------------------------------------------------------


def test_nothing_diverted_leaves_the_turtle_untouched():
    text = PREFIXES + ORDINARY
    split = evidence.partition(text)
    assert split.clean and split.kept == text


def test_each_kind_of_fluent_state_is_diverted_and_the_rest_kept():
    text = PREFIXES + "\n".join([ORDINARY, VALUE, POINTER, ASSERTION,
                                 "ex:other hevt:supersedes ex:assertion-8 .",
                                 "ex:other2 hevt:invalidatedAt \"2026-01-01T00:00:00Z\"^^xsd:dateTime ."])
    split = evidence.partition(text)
    kept = Graph().parse(data=split.kept, format="turtle")
    assert {str(s) for s in kept.subjects()} == {f"{EX}warehouse"} and len(kept) == 2
    got = {(str(s), str(p)) for s, p, _ in split.diverted}
    assert (FLUENT, f"{HOLON}currentValue") in got and (FLUENT, f"{HOLON}currentAssertion") in got
    assert (f"{EX}other", f"{HEVT}supersedes") in got and (f"{EX}other2", f"{HEVT}invalidatedAt") in got
    # every triple of the ledger entry goes, not only the predicate that gave it away
    entry = {str(p) for s, p, _ in split.diverted if str(s) == f"{EX}assertion-9"}
    assert entry == {str(RDF.type), f"{HEVT}hasValue", f"{HEVT}forFluent"}
    assert len(split.diverted) == 7  # value, pointer, three ledger triples, supersedes, invalidatedAt


def test_declaring_a_fluent_is_modelling_and_is_not_diverted():
    text = PREFIXES + f"<{FLUENT}> holon:fluentProperty ex:stockLevel . ex:warehouse ex:holds <{FLUENT}> ."
    assert evidence.partition(text).clean


def test_a_ledger_entry_is_recognised_by_its_type_alone():
    split = evidence.partition(PREFIXES + "ex:a a hevt:StateAssertion ; hevt:hasValue 3 .")
    assert len(split.diverted) == 2 and split.kept == ""


def test_a_ledger_entry_is_recognised_by_forfluent_alone():
    split = evidence.partition(PREFIXES + "ex:a hevt:forFluent ex:f ; hevt:hasValue 3 ; ex:note \"x\" .")
    assert len(split.diverted) == 3 and split.kept == ""


def test_turtle_that_does_not_parse_is_returned_unchanged():
    assert evidence.partition("this is { not turtle").kept == "this is { not turtle"
    assert evidence.partition("").kept == "" and evidence.partition("   ").clean


def test_claim_iris_are_deterministic():
    split = evidence.partition(PREFIXES + VALUE)
    assert evidence.claim_iri("urn:c:1", split.diverted[0]) == evidence.claim_iri("urn:c:1", split.diverted[0])
    assert evidence.claim_iri("urn:c:1", split.diverted[0]) != evidence.claim_iri("urn:c:2", split.diverted[0])


# --- approval -------------------------------------------------------------------------


async def test_a_clean_candidate_is_merged_exactly_as_before(store):
    iri = await _propose(store, ORDINARY)
    result = await _approve(store, iri)
    assert "divertedFluentTriples" not in result and "diverted" not in result
    assert len(_graph(store, TARGET)) == 2  # type and label, nothing else
    assert _claims(store, iri) == []
    assert (await get_candidate(store, CONN, iri)).status == "Approved"


async def test_approval_merges_the_ordinary_triples_and_never_writes_fluent_state(store):
    iri = await _propose(store, "\n".join([ORDINARY, VALUE, POINTER, ASSERTION]), target=SCENE)
    result = await _approve(store, iri)
    scene = _graph(store, SCENE)
    # the ordinary triples landed
    assert (URIRef(HOLDER), URIRef(f"{EX}label"), Literal("North")) in scene
    # the fluent keeps its value: no second currentValue, no pointer, no ledger entry
    assert list(scene.objects(URIRef(FLUENT), URIRef(f"{HOLON}currentValue"))) == [Literal(1)]
    assert list(scene.objects(URIRef(FLUENT), URIRef(f"{HOLON}currentAssertion"))) == []
    assert (URIRef(f"{EX}assertion-9"), None, None) not in scene
    assert result["divertedFluentTriples"] == 5 and len(result["diverted"]) == 5
    assert (await get_candidate(store, CONN, iri)).status == "Approved"


async def test_the_diverted_triples_are_kept_as_claims_on_the_candidate(store):
    iri = await _propose(store, VALUE + "\n" + POINTER)
    await _approve(store, iri)
    claims = _claims(store, iri)
    assert len(claims) == 2 and all(c["type"] for c in claims)
    assert {(str(c["s"]), str(c["p"])) for c in claims} == {
        (FLUENT, f"{HOLON}currentValue"), (FLUENT, f"{HOLON}currentAssertion"),
    }
    by_pred = {str(c["p"]): c for c in claims}
    assert by_pred[f"{HOLON}currentAssertion"]["o"] == URIRef(f"{EX}assertion-9")
    assert str(by_pred[f"{HOLON}currentValue"]["ot"]) == '"99"^^<http://www.w3.org/2001/XMLSchema#integer>'
    g = store.ds.graph(URIRef(CANDIDATES))
    assert list(g.objects(URIRef(iri), URIRef(f"{HEVT}divertedFluentTriples"))) == [Literal(2)]
    # a claim is not live data: no triple of the working graphs says what it says
    assert (URIRef(FLUENT), URIRef(f"{HOLON}currentValue"), Literal(99)) not in store.ds


async def test_a_blank_node_subject_is_recorded_as_text_not_as_a_link(store):
    iri = await _propose(store, '[] holon:currentValue 7 .')
    await _approve(store, iri)
    [claim] = _claims(store, iri)
    assert claim["s"] is None and str(claim["st"]).startswith("_:")


async def test_a_candidate_that_is_all_fluent_state_merges_nothing_and_still_decides(store, monkeypatch):
    iri = await _propose(store, VALUE, target=TARGET)

    async def _no_write(**_kw):
        raise AssertionError("an all-fluent candidate must not reach the write path")

    monkeypatch.setattr("holonbridge.triggers.write_turtle_to_graph", _no_write)
    result = await _approve(store, iri)
    assert len(_graph(store, TARGET)) == 0
    assert result["validated"] is False and result["divertedFluentTriples"] == 1
    assert (await get_candidate(store, CONN, iri)).status == "Approved"
    assert len(_claims(store, iri)) == 1


async def test_the_decision_and_its_claims_are_one_update(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    before = len(store.updates)
    await _approve(store, iri)
    decisions = [u for u in store.updates[before:] if "hev:decisionId" in u]
    assert len(decisions) == 1 and "hev:DivertedClaim" in decisions[0]


async def test_a_refused_merge_leaves_the_candidate_pending_with_no_claims(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    store.admin = False
    store.write_grant = False
    candidate = await get_candidate(store, CONN, iri)
    with pytest.raises(HTTPException) as err:
        await approve_candidate(store, CONN, candidate, animus=_animus())
    assert err.value.status_code == 403
    assert (await get_candidate(store, CONN, iri)).status == "Pending" and _claims(store, iri) == []


async def test_only_the_first_claims_are_recorded_but_the_total_always_is(store, monkeypatch):
    monkeypatch.setattr(evidence, "MAX_RECORDED_CLAIMS", 2)
    iri = await _propose(store, "\n".join(f"<{FLUENT}{i}> holon:currentValue {i} ." for i in range(5)))
    result = await _approve(store, iri)
    g = store.ds.graph(URIRef(CANDIDATES))
    assert len(_claims(store, iri)) == 2
    assert list(g.objects(URIRef(iri), URIRef(f"{HEVT}divertedFluentTriples"))) == [Literal(5)]
    assert result["divertedFluentTriples"] == 5 and len(result["diverted"]) == 2


async def test_rejecting_records_no_claims(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    candidate = await get_candidate(store, CONN, iri)
    await reject_candidate(store, CONN, candidate, animus=_animus(), reason="no")
    assert _claims(store, iri) == [] and (await get_candidate(store, CONN, iri)).status == "Rejected"


async def test_a_decided_candidate_cannot_be_approved_again_and_records_nothing_new(store):
    iri = await _propose(store, VALUE)
    await _approve(store, iri)
    candidate = await get_candidate(store, CONN, iri)
    with pytest.raises(CandidateError):
        await approve_candidate(store, CONN, candidate, animus=_animus())
    assert len(_claims(store, iri)) == 1


async def test_the_approval_route_reports_what_was_diverted(store):
    iri = await _propose(store, ORDINARY + "\n" + VALUE)
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(trigger_routes.router)

    async def _a() -> Animus:
        return _animus()

    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _a
    store.admin = True
    cid = iri.rsplit(":", 1)[1]
    body = TestClient(app).post(f"/candidate/{cid}/approve").json()
    assert body["status"] == "Approved" and body["divertedFluentTriples"] == 1
    assert body["diverted"][0]["p"] == f"<{HOLON}currentValue>"
