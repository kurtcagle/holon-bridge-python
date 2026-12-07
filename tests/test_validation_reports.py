"""Stored validation reports: where they go, what they hold, who may write them.

The store is ``RdfStore`` (the real SPARQL the routes issue, run against rdflib)
with ``shacl_validate`` backed by pyshacl, so a recorded report is a genuine
SHACL report and not a canned one.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pyshacl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, RDF, XSD

from holonbridge import holon_catalog as hc
from holonbridge import validation_report as vr
from holonbridge.acl import Animus
from holonbridge.config import Settings
from holonbridge.conn import HOLON_ROLES, Conn
from holonbridge.deps import get_client, require_animus, require_conn
from holonbridge.routes import catalog as catalog_routes
from holonbridge.routes import validation_reports as report_routes
from holonbridge.shacl import ValidationReport, parse_report

from ._identity import PERSON_IRI
from ._rdfstore import RdfStore

SH = Namespace("http://www.w3.org/ns/shacl#")
HOLON = Namespace("https://w3id.org/holon/")
EX = Namespace("https://example.org/t/")

SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/t/> .
ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
    sh:property [ sh:path ex:name ; sh:minCount 1 ; sh:message "a person needs a name" ] ;
    sh:property [ sh:path ex:nick ; sh:minCount 1 ; sh:severity sh:Warning ;
                  sh:message "a nickname is advised" ] .
"""

GOOD = """
@prefix ex: <https://example.org/t/> .
ex:ann a ex:Person ; ex:name "Ann" ; ex:nick "A" .
"""

BAD = """
@prefix ex: <https://example.org/t/> .
ex:ann a ex:Person ; ex:name "Ann" .
ex:bob a ex:Person .
"""


class ShaclStore(RdfStore):
    """RdfStore whose SHACL service is pyshacl, validating the named graph."""

    def __init__(self) -> None:
        super().__init__()
        self.admin = True
        self.validated: list[str] = []

    async def shacl_validate(self, conn, *, target_graph: str, shapes_turtle: str) -> str:
        self.validated.append(target_graph)
        data = Graph()
        for triple in self.ds.graph(URIRef(target_graph)):
            data.add(triple)
        _, report, _ = pyshacl.validate(
            data, shacl_graph=shapes_turtle, shacl_graph_format="turtle", inference="none"
        )
        return report.serialize(format="turtle")


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


@pytest.fixture
def store() -> ShaclStore:
    return ShaclStore()


@pytest.fixture
def conn() -> Conn:
    return Conn(base_url="http://localhost:3030", dataset="rt", overridden=False, bank_name="local")


@pytest.fixture
def client(store, conn):
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(catalog_routes.router)
    app.include_router(report_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person=PERSON_IRI, real_person=PERSON_IRI)

    app.dependency_overrides[require_conn] = lambda: conn
    app.dependency_overrides[get_client] = lambda: store
    app.dependency_overrides[require_animus] = _animus
    return TestClient(app)


def make_holon(client, slug="wiz", roles=("scene", "shape", "report")):
    response = client.post("/catalog/holon", json={"slug": slug, "roles": list(roles)})
    assert response.status_code == 201, response.text
    entry = response.json()
    by_role = {g["role"]: g["iri"] for g in entry["graphs"]}
    return entry["holon"], by_role


def reports_in(store, graph_iri):
    g = Graph()
    for triple in store.ds.graph(URIRef(graph_iri)):
        g.add(triple)
    return g


# --- the role and where it points ------------------------------------------------


def test_report_is_a_holon_role_and_a_dataset_graph():
    assert "report" in HOLON_ROLES
    conn = Conn(base_url="x", dataset="rt", overridden=False, bank_name="local")
    assert conn.graph("validation-reports") == "urn:rt:validation-reports"
    assert conn.holon_graph("urn:holon:x-1", "report", 2).endswith(":g:report:2")


def test_the_implicit_root_reports_to_the_dataset_graph(conn):
    root = hc.implicit_root(conn)
    assert root.own("report") == (conn.graph("validation-reports"),)


async def test_a_catalogued_holon_reports_to_its_own_graph(store, conn, client):
    holon, graphs = make_holon(client)
    target = await vr.resolve_report_graph(store, conn, "wiz")
    assert target.holon == holon and target.graph == graphs["report"]
    assert target.graph != conn.graph("validation-reports")


async def test_no_holon_means_the_dataset_graph(store, conn):
    target = await vr.resolve_report_graph(store, conn, None)
    assert target.holon is None and target.graph == conn.graph("validation-reports")


async def test_a_holon_without_a_report_graph_is_refused_not_redirected(store, conn, client):
    make_holon(client, roles=("scene",))
    with pytest.raises(vr.ReportError) as err:
        await vr.resolve_report_graph(store, conn, "wiz")
    assert err.value.code == "no_report_graph" and err.value.status == 409
    assert "add_holon_graph" in str(err.value)


async def test_an_unknown_holon_is_a_404(store, conn):
    with pytest.raises(vr.ReportError) as err:
        await vr.resolve_report_graph(store, conn, "ghost")
    assert err.value.code == "unknown_holon" and err.value.status == 404


def test_location_route_reports_declared_and_undeclared(client, conn):
    _, graphs = make_holon(client, slug="has", roles=("scene", "report"))
    make_holon(client, slug="lacks", roles=("scene",))
    assert client.get("/validation-report/location", params={"holon": "has"}).json() == {
        "holon": client.get("/catalog/holon/has").json()["holon"],
        "declared": True,
        "reportGraph": graphs["report"],
        "implicitRoot": False,
    }
    lacks = client.get("/validation-report/location", params={"holon": "lacks"}).json()
    assert lacks["declared"] is False and lacks["reportGraph"] is None
    root = client.get("/validation-report/location").json()
    assert root["reportGraph"] == conn.graph("validation-reports") and root["implicitRoot"] is True


# --- recording a report ------------------------------------------------------------


def test_recording_a_report_for_the_dataset(client, store, conn):
    store.add_turtle(conn.graph("shacl"), SHAPES)
    store.add_turtle("urn:rt:data", BAD)
    response = client.post("/validation-report", json={"target_graphs": ["urn:rt:data"]})
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["conforms"] is False and out["violations"] == 1 and out["warnings"] == 2
    assert out["reportGraph"] == conn.graph("validation-reports")
    assert out["shapesGraphs"] == [conn.graph("shacl")]

    g = reports_in(store, out["reportGraph"])
    report = URIRef(out["reportIri"])
    assert (report, RDF.type, SH.ValidationReport) in g
    assert (report, RDF.type, HOLON.StoredValidationReport) in g
    assert g.value(report, SH.conforms) == Literal(False)
    assert g.value(report, HOLON.violationCount) == Literal(1, datatype=XSD.integer)
    assert g.value(report, HOLON.warningCount) == Literal(2, datatype=XSD.integer)
    assert (report, HOLON.validatedGraph, URIRef("urn:rt:data")) in g
    assert (report, HOLON.shapesGraph, URIRef(conn.graph("shacl"))) in g
    assert (report, HOLON.validatedBy, URIRef(PERSON_IRI)) in g
    assert g.value(report, DCTERMS.created).datatype == XSD.dateTime
    # The implicit root is not a holon, so nothing claims one.
    assert g.value(report, HOLON.validatedHolon) is None

    results = sorted(g.objects(report, SH.result))
    assert len(results) == 3  # bob: no name, no nickname; ann: no nickname
    assert all(str(r).startswith(f"{out['reportIri']}:result:") for r in results)
    focus = {g.value(r, SH.focusNode) for r in results}
    assert focus == {EX.bob, EX.ann}
    severities = {g.value(r, SH.resultSeverity) for r in results}
    assert severities == {SH.Violation, SH.Warning}
    assert all(g.value(r, HOLON.pack) == Literal("local") for r in results)


def test_a_conforming_graph_stores_a_conforming_report(client, store, conn):
    store.add_turtle(conn.graph("shacl"), SHAPES)
    store.add_turtle("urn:rt:data", GOOD)
    out = client.post("/validation-report", json={"target_graphs": ["urn:rt:data"]}).json()
    assert out["conforms"] is True and out["violations"] == 0
    g = reports_in(store, out["reportGraph"])
    assert g.value(URIRef(out["reportIri"]), SH.conforms) == Literal(True)
    assert list(g.objects(URIRef(out["reportIri"]), SH.result)) == []


def test_a_holons_report_goes_to_its_own_graph_with_its_own_shapes(client, store, conn):
    holon, graphs = make_holon(client)
    store.add_turtle(graphs["shape"], SHAPES)
    store.add_turtle(graphs["scene"], BAD)
    out = client.post(
        "/validation-report", json={"holon": "wiz", "target_graphs": [graphs["scene"]]}
    ).json()
    assert out["reportGraph"] == graphs["report"] and out["holon"] == holon
    assert out["shapesGraphs"] == [graphs["shape"]]
    g = reports_in(store, graphs["report"])
    assert g.value(URIRef(out["reportIri"]), HOLON.validatedHolon) == URIRef(holon)
    # Nothing leaked into the dataset-wide report graph.
    assert len(reports_in(store, conn.graph("validation-reports"))) == 0


def test_several_graphs_are_validated_as_one_body_of_data(client, store):
    shapes = """
    @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <https://example.org/t/> .
    ex:S a sh:NodeShape ; sh:targetClass ex:Item ;
        sh:property [ sh:path ex:ruling ; sh:minCount 1 ] .
    """
    _, graphs = make_holon(client)
    store.add_turtle(graphs["shape"], shapes)
    store.add_turtle(graphs["scene"], "@prefix ex: <https://example.org/t/> . ex:i1 a ex:Item .")
    store.add_turtle("urn:rt:log", '@prefix ex: <https://example.org/t/> . ex:i1 ex:ruling "ok" .')
    # The holon's scope is its own graphs, so the log has to be one of them.
    store.add_turtle(graphs["report"], "")  # keep the graph present
    alone = client.post(
        "/validation-report", json={"holon": "wiz", "target_graphs": [graphs["scene"]]}
    ).json()
    assert alone["conforms"] is False
    # Naming a graph outside the holon is refused, not silently merged.
    outside = client.post(
        "/validation-report",
        json={"holon": "wiz", "target_graphs": [graphs["scene"], "urn:rt:log"]},
    )
    assert outside.status_code == 400
    assert outside.json()["detail"]["error"] == "graph_outside_holon"


def test_merging_graphs_in_the_dataset_satisfies_a_cross_graph_constraint(client, store, conn):
    shapes = """
    @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <https://example.org/t/> .
    ex:S a sh:NodeShape ; sh:targetClass ex:Item ;
        sh:property [ sh:path ex:ruling ; sh:minCount 1 ] .
    """
    store.add_turtle(conn.graph("shacl"), shapes)
    store.add_turtle("urn:rt:draft", "@prefix ex: <https://example.org/t/> . ex:i1 a ex:Item .")
    store.add_turtle("urn:rt:log", '@prefix ex: <https://example.org/t/> . ex:i1 ex:ruling "ok" .')
    alone = client.post("/validation-report", json={"target_graphs": ["urn:rt:draft"]}).json()
    assert alone["conforms"] is False
    merged = client.post(
        "/validation-report", json={"target_graphs": ["urn:rt:draft", "urn:rt:log"]}
    ).json()
    assert merged["conforms"] is True
    # The merge happened in a scratch graph; the store's own graphs are untouched.
    assert len(store.ds.graph(URIRef("urn:rt:draft"))) == 1
    assert not any(str(g.identifier).startswith("urn:rt:scratch:") for g in store.ds.graphs())


def test_context_graphs_are_merged_read_only(client, store, conn):
    shapes = """
    @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <https://example.org/t/> .
    ex:S a sh:NodeShape ; sh:targetClass ex:Item ;
        sh:property [ sh:path ex:kind ; sh:class ex:Kind ] .
    """
    store.add_turtle(conn.graph("shacl"), shapes)
    store.add_turtle("urn:rt:data", "@prefix ex: <https://example.org/t/> . ex:i1 a ex:Item ; ex:kind ex:k1 .")
    store.add_turtle("urn:rt:onto", "@prefix ex: <https://example.org/t/> . ex:k1 a ex:Kind .")
    bare = client.post("/validation-report", json={"target_graphs": ["urn:rt:data"]}).json()
    assert bare["conforms"] is False
    with_ctx = client.post(
        "/validation-report",
        json={"target_graphs": ["urn:rt:data"], "context_graphs": ["urn:rt:onto"]},
    ).json()
    assert with_ctx["conforms"] is True and with_ctx["contextGraphs"] == ["urn:rt:onto"]
    assert len(store.ds.graph(URIRef("urn:rt:data"))) == 2


# --- refusals ---------------------------------------------------------------------


def test_an_empty_target_is_an_error_not_a_clean_report(client, store, conn):
    store.add_turtle(conn.graph("shacl"), SHAPES)
    response = client.post("/validation-report", json={"target_graphs": ["urn:rt:nothing"]})
    assert response.status_code == 400
    assert "empty or absent" in response.json()["detail"]
    assert len(reports_in(store, conn.graph("validation-reports"))) == 0


def test_no_shapes_is_an_error(client, store):
    _, graphs = make_holon(client, roles=("scene", "report"))
    store.add_turtle(graphs["scene"], GOOD)
    response = client.post(
        "/validation-report", json={"holon": "wiz", "target_graphs": [graphs["scene"]]}
    )
    assert response.status_code == 400 and response.json()["detail"]["error"] == "no_shapes"


def test_a_holon_with_no_report_graph_is_a_409(client, store):
    _, graphs = make_holon(client, roles=("scene", "shape"))
    store.add_turtle(graphs["shape"], SHAPES)
    store.add_turtle(graphs["scene"], GOOD)
    response = client.post(
        "/validation-report", json={"holon": "wiz", "target_graphs": [graphs["scene"]]}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "no_report_graph"


def test_writing_a_report_needs_write_access_and_costs_nothing_when_refused(client, store, conn):
    store.add_turtle(conn.graph("shacl"), SHAPES)
    store.add_turtle("urn:rt:data", BAD)
    store.admin = False
    store.write_grant = False
    response = client.post("/validation-report", json={"target_graphs": ["urn:rt:data"]})
    assert response.status_code == 403
    assert store.validated == []  # refused before any validation ran
    assert len(reports_in(store, conn.graph("validation-reports"))) == 0


def test_an_unsafe_graph_iri_is_refused(client):
    response = client.post("/validation-report", json={"target_graphs": ["urn:x> } DROP ALL #"]})
    assert response.status_code == 400


# --- history ----------------------------------------------------------------------


def test_reports_accumulate_and_none_is_overwritten(client, store, conn):
    store.add_turtle(conn.graph("shacl"), SHAPES)
    store.add_turtle("urn:rt:data", BAD)
    first = client.post("/validation-report", json={"target_graphs": ["urn:rt:data"]}).json()
    second = client.post("/validation-report", json={"target_graphs": ["urn:rt:data"]}).json()
    assert first["reportIri"] != second["reportIri"]
    g = reports_in(store, conn.graph("validation-reports"))
    assert {first["reportIri"], second["reportIri"]} <= {
        str(s) for s in g.subjects(RDF.type, HOLON.StoredValidationReport)
    }


def test_the_latest_report_is_found_by_query_not_by_a_flag():
    base = datetime(2026, 12, 7, 19, 0, 0, tzinfo=timezone.utc)
    store_graph = Graph()
    for n, (offset, conforms) in enumerate([(0, False), (5, False), (9, True)]):
        pack = ValidationReport(conforms=conforms, turtle="")
        store_graph += vr.build_report_graph(
            packs=[("local", pack)],
            report_iri=f"urn:report:r{n}",
            target_graphs=["urn:rt:data"],
            shapes_graphs=["urn:rt:shacl"],
            holon=None,
            created=base + timedelta(milliseconds=offset),
            validated_by=None,
        )
    rows = list(store_graph.query(vr.LATEST_REPORT_QUERY))
    assert [str(r.report) for r in rows] == ["urn:report:r2"]
    assert rows[0].conforms.toPython() is True


def test_two_runs_in_the_same_second_still_order():
    a = datetime(2026, 12, 7, 19, 0, 0, 100000, tzinfo=timezone.utc)
    b = a + timedelta(milliseconds=3)
    assert vr.timestamp(a) < vr.timestamp(b)
    assert vr.timestamp(a).endswith("Z") and ".100" in vr.timestamp(a)


# --- building the triples ---------------------------------------------------------


REPORT_WITH_PATH = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <https://example.org/t/> .
[] a sh:ValidationReport ; sh:conforms false ;
   sh:result [ a sh:ValidationResult ; sh:focusNode ex:a ;
       sh:resultPath [ sh:inversePath ex:parent ] ;
       sh:sourceShape ex:S ; sh:resultSeverity sh:Violation ;
       sh:sourceConstraintComponent sh:MinCountConstraintComponent ;
       sh:value "v" ; sh:resultMessage "needs a parent" ] .
"""


def test_results_get_iris_and_path_expressions_survive():
    pack = parse_report(REPORT_WITH_PATH)
    g = vr.build_report_graph(
        packs=[("local", pack)],
        report_iri="urn:report:t",
        target_graphs=["urn:rt:d"],
        shapes_graphs=["urn:rt:s"],
        holon=None,
        created=datetime(2026, 12, 7, tzinfo=timezone.utc),
        validated_by=None,
    )
    (result,) = g.objects(URIRef("urn:report:t"), SH.result)
    assert str(result) == "urn:report:t:result:1"
    path = g.value(result, SH.resultPath)
    assert (path, SH.inversePath, EX.parent) in g
    # A literal value stays a literal, an IRI focus node stays an IRI.
    assert g.value(result, SH.value) == Literal("v")
    assert g.value(result, SH.focusNode) == EX.a
    # The only blank node in the report is the path expression.
    from rdflib import BNode

    assert {n for t in g for n in t if isinstance(n, BNode)} == {path}


def test_both_packs_fold_into_one_report():
    local = parse_report(REPORT_WITH_PATH)
    context = parse_report(REPORT_WITH_PATH.replace("ex:a ", "ex:b ").replace("ex:S ", "ex:T "))
    g = vr.build_report_graph(
        packs=[("local", local), ("context", context)],
        report_iri="urn:report:t",
        target_graphs=["urn:rt:d"],
        shapes_graphs=["urn:rt:s"],
        holon="urn:holon:wiz-1",
        created=datetime(2026, 12, 7, tzinfo=timezone.utc),
        validated_by=PERSON_IRI,
    )
    results = list(g.objects(URIRef("urn:report:t"), SH.result))
    assert len(results) == 2
    assert {str(g.value(r, HOLON.pack)) for r in results} == {"local", "context"}
    assert g.value(URIRef("urn:report:t"), HOLON.violationCount) == Literal(2, datatype=XSD.integer)
    assert g.value(URIRef("urn:report:t"), SH.conforms) == Literal(False)
