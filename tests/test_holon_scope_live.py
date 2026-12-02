"""Holon-scoped queries against real Jena Fuseki.

Skipped unless ``HOLONBRIDGE_TEST_FUSEKI_URL`` is set (see ``test_get_holon_asof_live.py``).
The unit tests in ``test_holon_catalog_scoped.py`` run against an emulation of what the
SPARQL Protocol asks of a store. This checks the emulation against the real thing: that
with ``default-graph-uri`` and ``named-graph-uri`` on the request Fuseki

* makes the default graph the merge of the listed default graphs,
* matches ``GRAPH <g>`` only for the listed named graphs, and
* lets the protocol dataset replace ``FROM`` / ``FROM NAMED`` in the query text.

Uses scratch graphs under a test-only prefix and drops them afterwards.
"""

from __future__ import annotations

import os

import httpx
import pytest

from holonbridge.conn import Conn
from holonbridge.fuseki import FusekiClient

URL = os.environ.get("HOLONBRIDGE_TEST_FUSEKI_URL", "").rstrip("/")
DATASET = os.environ.get("HOLONBRIDGE_TEST_FUSEKI_DATASET", "example")

pytestmark = pytest.mark.skipif(not URL, reason="HOLONBRIDGE_TEST_FUSEKI_URL not set")

IN_A = "urn:test:scope:in-a"
IN_B = "urn:test:scope:in-b"
OUT = "urn:test:scope:out"
GRAPHS = {IN_A: "urn:test:s:a", IN_B: "urn:test:s:b", OUT: "urn:test:s:out"}


@pytest.fixture
async def live():
    conn = Conn(base_url=URL, dataset=DATASET, overridden=False, bank_name="local")
    async with httpx.AsyncClient() as http:
        for iri, subject in GRAPHS.items():
            ttl = f"<{subject}> a <urn:test:Thing> ."
            r = await http.put(
                f"{URL}/{DATASET}/data", params={"graph": iri}, content=ttl,
                headers={"Content-Type": "text/turtle"},
            )
            assert r.status_code in (200, 201, 204), r.text
        client = FusekiClient()
        try:
            yield client, conn
        finally:
            await client.aclose()
            for iri in GRAPHS:
                await http.delete(f"{URL}/{DATASET}/data", params={"graph": iri})


async def _subjects(client, conn, query, **kw) -> set[str]:
    result = await client.select(conn, query, **kw)
    return {b["s"]["value"] for b in result["results"]["bindings"]}


DEFAULT = "SELECT ?s WHERE { ?s a <urn:test:Thing> }"
NAMED = "SELECT ?s WHERE { GRAPH ?g { ?s a <urn:test:Thing> } FILTER(STRSTARTS(STR(?g), 'urn:test:scope:')) }"


async def test_the_default_graph_is_the_merge_of_the_listed_graphs(live):
    client, conn = live
    got = await _subjects(client, conn, DEFAULT, default_graphs=[IN_A, IN_B], named_graphs=[IN_A, IN_B])
    assert got == {"urn:test:s:a", "urn:test:s:b"}


async def test_a_graph_outside_the_named_set_matches_nothing(live):
    client, conn = live
    q = f"SELECT ?s WHERE {{ GRAPH <{OUT}> {{ ?s a <urn:test:Thing> }} }}"
    assert await _subjects(client, conn, q, default_graphs=[IN_A], named_graphs=[IN_A, IN_B]) == set()
    assert await _subjects(client, conn, NAMED, default_graphs=[IN_A], named_graphs=[IN_A, IN_B]) == {
        "urn:test:s:a",
        "urn:test:s:b",
    }


async def test_the_protocol_dataset_replaces_from_in_the_query_text(live):
    client, conn = live
    q = f"SELECT ?s FROM <{OUT}> WHERE {{ ?s a <urn:test:Thing> }}"
    got = await _subjects(client, conn, q, default_graphs=[IN_A], named_graphs=[IN_A])
    assert got == {"urn:test:s:a"}
