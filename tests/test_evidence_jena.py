"""What the fluent check reads is what Jena stores (``pytest -m jena``; see ``jena_support``).

A candidate is checked by one parser and stored by another, so a difference between the two is a
way past the check. Each text here states fluent state once Jena has read it.
"""

from __future__ import annotations

import httpx
import pytest

from holonbridge import evidence

from . import jena_support as js
from .test_evidence_routing import PREFIXES, QUOTED, RDF_12, STATED
from .test_jena_acl_lane import jena_server  # noqa: F401

pytestmark = pytest.mark.jena
GRAPH = "urn:test:evidence"


def states_fluent_state(server, turtle: str) -> bool:
    data = f"{server.url}/{js.DATASET}/data"
    headers = {"Content-Type": "text/turtle; charset=utf-8"}
    httpx.put(data, params={"graph": GRAPH}, content=turtle.encode(), headers=headers).raise_for_status()
    predicates = " ".join(f"<{p}>" for p in evidence.STATE_PREDICATES)
    ask = f"""ASK {{ GRAPH <{GRAPH}> {{
        {{ VALUES ?p {{ {predicates} }} ?s ?p ?o }} UNION {{ ?s a <{evidence.STATE_ASSERTION}> }} }} }}"""
    answer = httpx.get(f"{server.url}/{js.DATASET}/query", params={"query": ask})
    return answer.json()["boolean"]


@pytest.mark.parametrize("text", STATED.values(), ids=STATED.keys())
def test_what_jena_stores_as_fluent_state_is_found(jena_server, text):  # noqa: F811
    assert states_fluent_state(jena_server, PREFIXES + text), "this text no longer proves anything"
    assert evidence.fluent_state_triples(PREFIXES + text)


def test_a_quoted_value_is_not_stored_as_a_stated_one(jena_server):  # noqa: F811
    assert not states_fluent_state(jena_server, PREFIXES + QUOTED + RDF_12)
