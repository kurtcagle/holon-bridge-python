"""Per-fluent write grants and the holon catalog (a grant is scoped to a holon, or dataset-wide).

A write through a holon (``holon`` on the fluent routes) goes to that holon's own graphs, so a
grant for it must be for that holon: a dataset-wide grant never covers it, a holon's grant never
covers a dataset-wide write or another holon's. Same real routes and harness as
``test_fluent_grants.py``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from rdflib import URIRef
from rdflib.namespace import RDF

from holonbridge import fluent_grants as fg
from holonbridge import holon_catalog as hc

from .test_fluent_grants import (  # noqa: F401  (fixtures reused as-is)
    F1, F2, OTHER, PROC, GStore, api, stored_grant, store,
)
from .test_fluent_identity import (  # noqa: F401
    ADMIN, AUDIT, EVENTS, HB, HOLONS, JANE, JOHN, SCENE, SEQUENCES, Recorder, _reset_audit, audit_entries,
    conn, grant, recorder, update, who,
)

GUID_A = "11111111-aaaa-4bbb-8ccc-dddddddddddd"
GUID_B = "22222222-aaaa-4bbb-8ccc-dddddddddddd"


@pytest.fixture(autouse=True)
def _fresh():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


@pytest.fixture
def world(store, conn):
    """Two catalogued holons that can each take a fluent write."""
    entries = {}

    async def build():
        for slug, guid in (("alpha", GUID_A), ("beta", GUID_B)):
            entries[slug] = await hc.create_entry(
                store, conn, slug=slug, guid=guid, roles=("scene", "fluent", "event")
            )

    asyncio.run(build())
    return entries


def _holon_grant(store, holon: str | None, *, fluents=(), prefixes=(), slug="h1", person=JANE) -> str:
    now = datetime.now(timezone.utc)
    iri = fg.grant_iri(HOLONS, slug)
    ttl = fg.build_grant(
        iri=iri, grantee=person, granted_by=ADMIN, fluents=list(fluents), prefixes=list(prefixes),
        granted_at=now, valid_until=None, holon=holon,
    )
    store.ds.get_context(URIRef(HOLONS)).parse(data=ttl, format="turtle")
    return iri


def _many(api, holon, *fluents):
    body = {"operations": [{"fluent": f, "operation": "Set", "value": 1} for f in fluents]}
    if holon:
        body["holon"] = holon
    return api.post("/fluent/update-many", json=body)


# --- a grant made for a holon -----------------------------------------------------------


def test_a_holons_grant_covers_a_write_through_that_holon(api, recorder, store, world):
    _holon_grant(store, world["alpha"].holon, prefixes=[PROC])
    r = update(api, fluent=F1, holon="alpha")
    assert r.status_code == 200, r.text
    assert [u["fluent"] for u in recorder.updates] == [F1]
    assert recorder.updates[0]["graphs"].holon == world["alpha"].holon  # written in alpha's own graphs


def test_a_holons_grant_does_not_cover_a_dataset_wide_write(api, recorder, store, world):
    _holon_grant(store, world["alpha"].holon, prefixes=[PROC])
    assert update(api, fluent=F1).status_code == 403
    assert recorder.updates == []


def test_a_holons_grant_does_not_cover_another_holon(api, recorder, store, world):
    _holon_grant(store, world["alpha"].holon, prefixes=[PROC])
    assert update(api, fluent=F1, holon="beta").status_code == 403
    assert recorder.updates == []


def test_a_dataset_wide_grant_does_not_cover_a_write_through_a_holon(api, recorder, store, world):
    stored_grant(store, prefixes=[PROC])
    assert update(api, fluent=F1).status_code == 200  # still covers the dataset-wide write
    assert update(api, fluent=F1, holon="alpha").status_code == 403
    assert len(recorder.updates) == 1 and "graphs" not in recorder.updates[0]


def test_both_a_dataset_wide_and_a_holon_grant_each_cover_their_own_scope(api, recorder, store, world):
    stored_grant(store, fluents=[F1], slug="wide")
    _holon_grant(store, world["alpha"].holon, fluents=[F2], slug="alpha")
    assert update(api, fluent=F1).status_code == 200
    assert update(api, fluent=F2, holon="alpha").status_code == 200
    assert update(api, fluent=F2).status_code == 403
    assert update(api, fluent=F1, holon="alpha").status_code == 403


def test_a_batch_through_a_holon_needs_every_fluent_covered_by_that_holons_grant(api, recorder, store, world):
    _holon_grant(store, world["alpha"].holon, prefixes=[PROC])
    assert _many(api, "alpha", F1, OTHER).status_code == 403 and recorder.updates == []
    _many(api, "alpha", F1, F2)
    assert recorder.updates == [{"many": [F1, F2]}]
    assert _many(api, "beta", F1, F2).status_code == 403 and len(recorder.updates) == 1


def test_a_record_naming_two_holons_covers_nothing(api, recorder, store, world):
    iri = _holon_grant(store, world["alpha"].holon, fluents=[F1])
    store.ds.get_context(URIRef(HOLONS)).add(
        (URIRef(iri), URIRef(fg.HOLON + "inHolon"), URIRef(world["beta"].holon))
    )
    assert update(api, fluent=F1, holon="alpha").status_code == 403
    assert update(api, fluent=F1, holon="beta").status_code == 403
    assert update(api, fluent=F1).status_code == 403
    assert recorder.updates == []


def test_graph_grants_on_the_holons_own_graphs_still_authorise_without_a_fluent_grant(api, recorder, store, world):
    a = world["alpha"]
    grant(store, a.own("fluent")[0], a.own("scene")[0], SEQUENCES)
    assert update(api, fluent=F1, holon="alpha").status_code == 200
    assert update(api, fluent=F1, holon="beta").status_code == 403  # nothing on beta's graphs


def _authorised(store) -> list[tuple[str, str]]:
    g = store.ds.get_context(URIRef(AUDIT))
    return [
        (str(by), str(reason))
        for e in g.subjects(RDF.type, HB.AuditEntry)
        for by in g.objects(e, HB.authorisedBy)
        for reason in g.objects(e, HB.authorisedReason)
    ]


def test_the_audit_record_names_the_holons_grant(api, store, world):
    iri = _holon_grant(store, world["alpha"].holon, fluents=[F1])
    assert update(api, fluent=F1, holon="alpha").status_code == 200
    assert _authorised(store) == [(iri, f"fluent grant: {iri}")]


def test_a_batch_covered_by_two_grants_names_both_and_keeps_one_iri_as_the_authoriser(api, store, world):
    one = _holon_grant(store, world["alpha"].holon, fluents=[F1], slug="a1")
    two = _holon_grant(store, world["alpha"].holon, fluents=[F2], slug="a2")
    _many(api, "alpha", F1, F2)
    [(by, reason)] = _authorised(store)
    assert by == min(one, two)
    assert one in reason and two in reason and "," in reason


# --- the library ----------------------------------------------------------------------


def test_find_cover_matches_only_the_scope_asked_for(store, world):
    _holon_grant(store, world["alpha"].holon, fluents=[F1], slug="a")
    stored_grant(store, fluents=[F2], slug="wide")

    async def q(query):
        return await store.select(None, query)

    async def cover(fluents, holon=None):
        return await fg.find_cover(q, HOLONS, person=JANE, fluents=fluents, holon=holon)

    assert asyncio.run(cover([F1], world["alpha"].holon)) is not None
    assert asyncio.run(cover([F1])) is None
    assert asyncio.run(cover([F2])) is not None
    assert asyncio.run(cover([F2], world["alpha"].holon)) is None
    assert asyncio.run(cover([F1], world["beta"].holon)) is None


def test_build_grant_without_a_holon_writes_no_scope():
    ttl = fg.build_grant(
        iri="urn:example:fluentgrant:x", grantee=JANE, granted_by=ADMIN, fluents=[F1], prefixes=[],
        granted_at=datetime.now(timezone.utc), valid_until=None,
    )
    assert "inHolon" not in ttl


# --- the admin routes ------------------------------------------------------------------


def test_an_admin_makes_a_grant_for_a_holon_by_slug_and_it_is_stored_under_the_catalog_iri(api, who, store, world):
    who.update(person=ADMIN, real=ADMIN)
    r = api.post("/fluent-grant", json={"grantee": JANE, "prefixes": [PROC], "holon": "alpha"})
    assert r.status_code == 200, r.text
    assert r.json()["holon"] == world["alpha"].holon
    stored = list(store.ds.get_context(URIRef(HOLONS)).objects(URIRef(r.json()["grant"]), URIRef(fg.HOLON + "inHolon")))
    assert [str(o) for o in stored] == [world["alpha"].holon]
    listed = api.get("/fluent-grant", params={"grantee": JANE}).json()["grants"]
    assert [g["holon"] for g in listed] == [world["alpha"].holon]
    assert "invalid_scope" not in listed[0]


def test_a_dataset_wide_grant_made_through_the_route_has_no_holon(api, who, store, world):
    who.update(person=ADMIN, real=ADMIN)
    r = api.post("/fluent-grant", json={"grantee": JANE, "prefixes": [PROC]})
    assert r.status_code == 200 and r.json()["holon"] is None
    assert api.get("/fluent-grant").json()["grants"][0]["holon"] is None
    assert not list(store.ds.get_context(URIRef(HOLONS)).subjects(URIRef(fg.HOLON + "inHolon"), None))


def test_a_grant_for_an_unknown_holon_is_refused_and_writes_nothing(api, who, store, world):
    who.update(person=ADMIN, real=ADMIN)
    r = api.post("/fluent-grant", json={"grantee": JANE, "prefixes": [PROC], "holon": "nobody"})
    assert r.status_code == 404 and r.json()["detail"]["error"] == "unknown_holon"
    assert not list(store.ds.get_context(URIRef(HOLONS)).subjects(None, URIRef(fg.HOLON + "FluentGrant")))


def test_the_participant_follows_a_holon_grant_through_create_and_revoke(api, who, recorder, store, world):
    who.update(person=ADMIN, real=ADMIN)
    made = api.post("/fluent-grant", json={"grantee": JANE, "prefixes": [PROC], "holon": "alpha"}).json()
    who.update(person=JANE, real=JANE)
    assert update(api, fluent=F1, holon="alpha").status_code == 200
    assert update(api, fluent=F1).status_code == 403
    assert update(api, fluent=F1, holon="beta").status_code == 403
    who.update(person=ADMIN, real=ADMIN)
    assert api.post("/fluent-grant/revoke", json={"grant": made["grant"]}).json()["revoked"] is True
    who.update(person=JANE, real=JANE)
    assert update(api, fluent=F1, holon="alpha").status_code == 403
    assert len(recorder.updates) == 1


def test_only_an_admin_can_make_a_holon_grant(api, who, store, world):
    assert api.post("/fluent-grant", json={"grantee": JANE, "prefixes": [PROC], "holon": "alpha"}).status_code == 403
    assert not list(store.ds.get_context(URIRef(HOLONS)).subjects(None, URIRef(fg.HOLON + "FluentGrant")))
