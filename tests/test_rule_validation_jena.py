"""``hb:validateWith`` on a real Jena Fuseki (``pytest -m jena``; see ``jena_support``).

Runs every test of ``test_rule_validation`` again. What only a real one can show: that Jena takes
the updates that build the state to check, that its SHACL service sees that state, and that an
empty graph, which it answers with a 404, is still checked.

Needs a dataset with a ``/shacl`` endpoint, which ``fuseki-server --mem`` does not give: point
``HOLONBRIDGE_TEST_JENA_URL`` at a scratch server and set ``HOLONBRIDGE_TEST_JENA_SHACL=1``.
"""

from __future__ import annotations

import os

import httpx
import pytest

pytest.importorskip("pyoxigraph")
pytest.importorskip("pyshacl")

from fastapi.testclient import TestClient  # noqa: E402

from holonbridge.config import Settings  # noqa: E402
from holonbridge.server import create_app  # noqa: E402

from . import jena_support as js  # noqa: E402
from .test_jena_acl_lane import jena_server  # noqa: E402, F401
from .test_rule_validation import *  # noqa: E402, F403
from .test_rule_validation import TOKENS, World  # noqa: E402

pytestmark = [
    pytest.mark.jena,
    pytest.mark.skipif(not os.environ.get("HOLONBRIDGE_TEST_JENA_SHACL"), reason="needs /shacl"),
]


class JenaBackend:
    def __init__(self, url: str):
        self.url = url

    def add(self, ds: str, graph: str, turtle: str) -> None:
        httpx.post(f"{self.url}/{ds}/data", params={"graph": graph}, content=turtle.encode(),
                   headers={"Content-Type": "text/turtle"}).raise_for_status()

    def lines(self, ds: str, graph: str) -> set[str]:
        r = httpx.get(f"{self.url}/{ds}/data", params={"graph": graph},
                      headers={"Accept": "application/n-triples"})
        return set() if r.status_code == 404 else set(r.text.strip().splitlines())

    def graphs(self, ds: str) -> list[str]:
        query = "SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }"
        r = httpx.get(f"{self.url}/{ds}/query", params={"query": query})
        return [row["g"]["value"] for row in r.json()["results"]["bindings"]]


@pytest.fixture
def make_world(jena_server, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("HOLONBRIDGE_PERSONA_STATE_FILE", str(tmp_path / "persona.json"))
    monkeypatch.setenv("HOLONBRIDGE_FOCUS_STATE_FILE", str(tmp_path / "focus.json"))
    jena_server.reset()
    settings = Settings(
        fuseki_url=jena_server.url, fuseki_dataset=js.DATASET, identity_tokens=TOKENS,
        bearer_token=None, named_query_ttl=0.0, config_path=tmp_path / "none.json",
    )
    with TestClient(create_app(settings)) as client:
        yield lambda: World(JenaBackend(jena_server.url), js.DATASET, client)
