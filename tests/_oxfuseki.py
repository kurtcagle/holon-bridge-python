"""A stand-in for ``FusekiClient`` that runs the real SPARQL, on pyoxigraph.

For tests of the working store, which need what the rdflib double cannot give: N-Triples output,
RDF 1.2 terms, blank-node labels that stay the same between two reads (as Jena's do), several
datasets at once, and identity, role and grant checks answered from data and not from a stub.
SHACL goes through pyshacl. Literals come back in Oxigraph's normal form, so tests about lexical
forms belong in the Jena lane or on the local half alone.
"""

from __future__ import annotations

import json

import pyoxigraph as ox

from holonbridge.fuseki import FusekiError

NT = ox.RdfFormat.N_TRIPLES
TTL = ox.RdfFormat.TURTLE


class OxFuseki:
    def __init__(self) -> None:
        self.datasets: dict[str, ox.Store] = {}
        self.updates: list[tuple[str, str]] = []
        self.before_update = None
        self.after_update = None

    def ds(self, name: str) -> ox.Store:
        return self.datasets.setdefault(name, ox.Store())

    def add(self, dataset: str, graph: str, turtle: str) -> None:
        self.ds(dataset).load(turtle.encode(), format=TTL, to_graph=ox.NamedNode(graph))

    def lines(self, dataset: str, graph: str) -> set[str]:
        node = ox.NamedNode(graph)
        return {str(q.triple) for q in self.ds(dataset).quads_for_pattern(None, None, None, node)}

    async def aclose(self) -> None:
        return None

    async def select(self, conn, query, *, default_graph=None, **_):
        default = [ox.NamedNode(default_graph)] if default_graph else None
        try:
            result = self.ds(conn.dataset).query(query, default_graph=default)
        except SyntaxError as exc:
            raise FusekiError(400, str(exc)) from exc
        return json.loads(result.serialize(format=ox.QueryResultsFormat.JSON))

    async def construct(self, conn, query, **_):
        return self.ds(conn.dataset).query(query).serialize(format=TTL).decode()

    async def update(self, conn, update):
        ours = "DATA {" in update and "GRAPH <urn:" in update and ":audit>" not in update
        if ours and self.before_update:
            self.before_update()
        try:
            self.ds(conn.dataset).update(update)
        except SyntaxError as exc:
            raise FusekiError(400, str(exc)) from exc
        self.updates.append((conn.dataset, update))
        if ours and self.after_update:
            self.after_update()

    async def get_graph(self, conn, graph_iri, **_):
        store, node = self.ds(conn.dataset), ox.NamedNode(graph_iri)
        return store.dump(format=TTL, from_graph=node).decode()

    async def get_graph_ntriples(self, conn, graph_iri):
        store, node = self.ds(conn.dataset), ox.NamedNode(graph_iri)
        return store.dump(format=NT, from_graph=node).decode()

    async def post_graph(self, conn, graph_iri, turtle):
        self.add(conn.dataset, graph_iri, turtle)

    async def put_graph(self, conn, graph_iri, turtle):
        self.ds(conn.dataset).remove_graph(ox.NamedNode(graph_iri))
        self.add(conn.dataset, graph_iri, turtle)

    async def drop_graph(self, conn, graph_iri):
        self.ds(conn.dataset).remove_graph(ox.NamedNode(graph_iri))

    async def shacl_validate(self, conn, *, target_graph, shapes_turtle):
        from pyshacl import validate  # noqa: PLC0415
        from rdflib import Graph  # noqa: PLC0415

        data = Graph().parse(data=await self.get_graph(conn, target_graph), format="turtle")
        shapes = Graph().parse(data=shapes_turtle, format="turtle")
        _, report, _ = validate(data, shacl_graph=shapes)
        return report.serialize(format="turtle")
