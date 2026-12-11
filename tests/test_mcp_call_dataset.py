"""The optional per-call ``dataset`` argument (2026-12-11).

``sparql_select``, ``sparql_update``, ``validate_turtle`` and ``whoami`` take
``dataset``. Named, it becomes that one request's ``X-Dataset-Override``,
ahead of the caller's saved ``switch_dataset`` choice, and leaves the saved
choice alone. Not named, the call behaves exactly as before.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from holonbridge_mcp import session
from holonbridge_mcp.identity import current_github_login
from holonbridge_mcp.tools import core, identity, shacl


@pytest.fixture
def wire(monkeypatch, tmp_path):
    """Record the headers of every request the tools send, and pin the
    caller's saved override to ``chloe`` without touching ``~/.holonbridge``."""
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(respond)
        return real(*args, **kwargs)

    monkeypatch.setattr(session.httpx, "AsyncClient", client)
    monkeypatch.setattr(session, "BRIDGE_URL", "http://bridge.test")
    monkeypatch.setattr(session, "_dataset_overrides", {"kurt": "chloe"})
    monkeypatch.setattr(session, "_dataset_override_sources", {"kurt": "explicit"})
    monkeypatch.setattr(session, "_persist_dataset", lambda login, name: None)
    token = current_github_login.set("kurt")
    yield seen
    current_github_login.reset(token)


CALLS = {
    "sparql_select": lambda ds: core.sparql_select("ASK {}", dataset=ds),
    "sparql_update": lambda ds: core.sparql_update("INSERT DATA {}", dataset=ds),
    "validate_turtle": lambda ds: shacl.validate_turtle("<a> <b> <c> .", dataset=ds),
    "whoami": lambda ds: identity.whoami(dataset=ds),
}


@pytest.mark.parametrize("tool", sorted(CALLS))
async def test_a_named_dataset_wins_for_that_call_only(wire, tool):
    await CALLS[tool]("hcg")
    assert wire[-1].headers["X-Dataset-Override"] == "hcg"
    # the saved choice is untouched, and the next unnamed call uses it again
    assert session.current_dataset_override() == "chloe"
    await CALLS[tool](None)
    assert wire[-1].headers["X-Dataset-Override"] == "chloe"


@pytest.mark.parametrize("tool", sorted(CALLS))
@pytest.mark.parametrize("blank", [None, "", "   "])
async def test_no_dataset_behaves_as_before(wire, tool, blank):
    await CALLS[tool](blank)
    assert wire[-1].headers["X-Dataset-Override"] == "chloe"


async def test_with_no_saved_choice_a_named_dataset_still_applies(wire, monkeypatch):
    monkeypatch.setattr(session, "_dataset_overrides", {"kurt": ""})
    await core.sparql_select("ASK {}")
    assert "X-Dataset-Override" not in wire[-1].headers
    await core.sparql_select("ASK {}", dataset="hcg")
    assert wire[-1].headers["X-Dataset-Override"] == "hcg"


@pytest.mark.parametrize("bad", ["../etc", "hcg/x", "a b", "x" * 129, "hcg?x=1"])
async def test_an_illegal_name_is_refused_before_any_request(wire, bad):
    with pytest.raises(ValueError):
        await core.sparql_update("INSERT DATA {}", dataset=bad)
    assert wire == []


async def test_concurrent_calls_do_not_see_each_others_dataset(wire):
    """The argument lives in a ContextVar, so two calls in flight at once each
    keep their own dataset."""
    await asyncio.gather(
        core.sparql_select("ASK {}", dataset="hcg"),
        core.sparql_select("ASK {}"),
        core.sparql_select("ASK {}", dataset="bridgerton"),
    )
    got = sorted(r.headers["X-Dataset-Override"] for r in wire)
    assert got == ["bridgerton", "chloe", "hcg"]
