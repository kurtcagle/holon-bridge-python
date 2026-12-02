"""Capture every query the legacy (no-holon) fluent path sends, whitespace-collapsed.

Used by ``test_fluent_legacy_golden.py`` and to (re)generate
``tests/data/legacy_fluent_queries.json``. Timestamps and scratch tokens are replaced
so the capture is deterministic.
"""

from __future__ import annotations

import re

from rdflib import Literal, URIRef
from rdflib.namespace import XSD

from holonbridge import fluent as fluent_mod
from holonbridge import fluent_transaction as tx_mod
from holonbridge.fluent import Operation, prior_value, update_fluent
from holonbridge.fluent_transaction import FluentOp, update_fluents

from .test_fluent_ledger_race import FLUENT, HEVT, HOLON, PROP, RdflibStore, _conn, _seed

OTHER = "urn:ds:fluent:fuel"
OTHER_PROP = "urn:ds:prop:fuel"
SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/> .
ex:AnyShape a sh:NodeShape ; sh:targetClass ex:Nothing .
"""

_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)?")
_HEX = re.compile(r"[0-9a-f]{32}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def norm(text: str) -> str:
    text = _TS.sub("<TS>", text)
    text = _UUID.sub("<UUID>", text)
    text = _HEX.sub("<HEX>", text)
    return " ".join(text.split())


class Recording(RdflibStore):
    def __init__(self, shapes: str = "") -> None:
        super().__init__(shapes)
        self.log: list[tuple[str, str]] = []

    async def select(self, conn, query):
        self.log.append(("select", query))
        return await super().select(conn, query)

    async def update(self, conn, sparql):
        self.log.append(("update", sparql))
        await super().update(conn, sparql)

    async def construct(self, conn, query):
        self.log.append(("construct", query))
        return await super().construct(conn, query)

    async def get_graph(self, conn, graph_iri):
        self.log.append(("get_graph", graph_iri))
        return await super().get_graph(conn, graph_iri)


def _seed_other(store, conn):
    holons = store.ds.graph(URIRef(conn.holons_graph))
    holons.add((URIRef(OTHER), URIRef(f"{HOLON}fluentProperty"), URIRef(OTHER_PROP)))
    store.ds.graph(URIRef(conn.ontology_graph)).add(
        (URIRef(OTHER_PROP), URIRef(f"{HOLON}fluentOperationMode"), URIRef(f"{HOLON}NumericAccumulator"))
    )
    ten = Literal("10", datatype=XSD.decimal)
    store.ds.graph(URIRef(conn.scene_graph)).add((URIRef(OTHER), URIRef(f"{HOLON}currentValue"), ten))
    store.ds.graph(URIRef(conn.scene_graph)).add(
        (URIRef(OTHER), URIRef(f"{HOLON}currentAssertion"), URIRef("urn:ds:assertion:seed-fuel"))
    )
    store.ds.graph(URIRef(conn.graph("events"))).add(
        (URIRef("urn:ds:assertion:seed-fuel"), URIRef(f"{HEVT}forFluent"), URIRef(OTHER))
    )
    store.ds.graph(URIRef(conn.graph("events"))).add(
        (URIRef("urn:ds:assertion:seed-fuel"), URIRef(f"{HEVT}hasValue"), ten)
    )


async def capture(**extra) -> dict[str, list]:
    """Run the legacy fluent flows and return the normalised queries of each."""
    out: dict[str, list] = {}

    async def noop(*_a, **_k):
        return None

    saved = fluent_mod._evaluate_state_triggers, tx_mod._evaluate_state_triggers
    fluent_mod._evaluate_state_triggers = noop
    tx_mod._evaluate_state_triggers = noop
    try:
        for name, shapes in (("ungated", ""), ("gated", SHAPES), ("holder", SHAPES)):
            conn, store = _conn(), Recording(shapes)
            _seed(store, conn)
            _seed_other(store, conn)
            scope = "holder" if name == "holder" else "assertion"
            await update_fluent(store, conn, fluent=FLUENT, operation=Operation.SET, value=2,
                                asserted_by="urn:ds:person:a", gate_scope=scope, **extra)
            await prior_value(store, conn, fluent=FLUENT, **extra)
            await update_fluents(
                store, conn,
                ops=[FluentOp(fluent=FLUENT, operation=Operation.SET, value=3),
                     FluentOp(fluent=OTHER, operation=Operation.INSERT, value=5)],
                asserted_by="urn:ds:person:a", gate_scope=scope, **extra,
            )
            out[name] = [[kind, norm(q)] for kind, q in store.log]
    finally:
        fluent_mod._evaluate_state_triggers, tx_mod._evaluate_state_triggers = saved
    return out
