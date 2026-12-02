"""Contract test: with no catalog entry, the read path emits the queries it always did.

``tests/data/legacy_read_queries.json`` was generated from the code as it stood
before the catalog-aware read path (Phase 3). A holon that is not catalogued,
and the implicit root, must still produce those exact strings, so a dataset
without a catalog sees no change at all.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from holonbridge import holon_catalog as hc
from holonbridge.conn import Conn
from holonbridge.persona_scope import resolve_scope_graphs

sys.path.insert(0, str(Path(__file__).parent))

DATA = Path(__file__).parent / "data" / "legacy_read_queries.json"
CONN = Conn(base_url="http://fuseki.test", dataset="example", overridden=False, bank_name="local")
IRI = "urn:example:account"


class Recorder:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def select(self, conn, query):
        self.queries.append(query)
        return {"results": {"bindings": []}}

    async def construct(self, conn, query):
        self.queries.append(query)
        return ""


def _build(holon=None):
    import asyncio

    from holonbridge import holon as H
    from holonbridge.persona_scope import build_neighbour_query, build_state_query

    graphs = H.read_graphs(CONN, holon)
    out: dict = {}
    for name, kw in {
        "ground": dict(person_id=None, persona=None),
        "persona": dict(person_id="urn:example:person:kurt", persona="analyst"),
    }.items():
        scope = resolve_scope_graphs(CONN, holon=holon, **kw)
        out[f"scope_{name}"] = [[g.iri, g.rank, g.role] for g in scope]
        out[f"state_{name}"] = build_state_query(IRI, scope)
        for d, root in (("up", "isPartOf"), ("down", "isPartOf"), ("across", "isConnectedTo")):
            for hide in (False, True):
                out[f"nb_{name}_{d}_{hide}"] = build_neighbour_query(
                    CONN, IRI, scope, root=root, direction=d, hide_tombstoned=hide,
                    ontology_graphs=graphs.ontology if graphs else None,
                )
        out[f"nb_{name}_scene"] = build_neighbour_query(
            CONN, IRI, scope, root="isPartOf", direction="up", include_scene=True,
            ontology_graphs=graphs.ontology if graphs else None,
        )
    out["asof"] = H.as_of_query(CONN, IRI, observed_at="2026-01-01T00:00:00+00:00", graphs=graphs)
    out["asof_ins"] = H.as_of_query(
        CONN, IRI, observed_at="2026-01-01T00:00:00+00:00",
        inserted_at="2026-02-01T00:00:00+00:00", graphs=graphs,
    )
    r = Recorder()
    asyncio.run(H._list_mode_fluents(r, CONN, IRI, graphs))
    out["list_mode"] = r.queries
    r = Recorder()
    asyncio.run(H._boundary_shapes(r, CONN, IRI, graphs))
    out["boundary"] = r.queries
    return out


@pytest.fixture(scope="module")
def golden() -> dict:
    return json.loads(DATA.read_text())


def test_no_holon_is_byte_identical_to_the_legacy_queries(golden):
    assert _build(None) == golden


def test_the_implicit_root_is_byte_identical_to_the_legacy_queries(golden):
    assert _build(hc.implicit_root(CONN)) == golden
