"""``get_holon`` on a resource held inside a catalogued holon.

The case this covers: the to-do holon in ds:chloe keeps its tasks in its own
scene graph, joined to the list by ``chloe:isTaskIn`` and to each other by
``chloe:subtaskOf`` (both ``rdfs:subPropertyOf holon:isPartOf``). A task has no
catalog entry of its own, so ``get_holon`` on a task used to take the
dataset-wide path, never searched the to-do graph, and showed neither its state
nor its subtasks. ``holon_holder.resolve_holder`` now finds the holon that holds
it, and the route reads the task from that holon's graphs.

Same store set-up as ``test_holon_catalog_read.py``: rdflib with the default graph
*not* a union, so a query that forgot a ``GRAPH`` clause finds nothing.
"""

from __future__ import annotations

import re

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import Dataset, URIRef

from holonbridge import holon_catalog as hc
from holonbridge.acl import Animus
from holonbridge.conn import Conn
from holonbridge.deps import get_client, get_personas, require_animus, require_conn
from holonbridge.holon_holder import resolve_holder
from holonbridge.persona_state import PersonaStore
from holonbridge.routes import holon_routes

from ._rdfstore import RdfStore

CONN = Conn(base_url="http://fuseki.test", dataset="example", overridden=False, bank_name="local")
GUID_TODO = "11111111-2222-4333-8444-555555555555"
GUID_OTHER = "66666666-7777-4888-8999-aaaaaaaaaaaa"

TASK = "urn:example:task:parent"
SUB_1 = "urn:example:task:sub-1"
SUB_2 = "urn:example:task:sub-2"
SHARED = "urn:example:task:shared"
LEGACY = "urn:example:task:legacy"

ONTOLOGY_TTL = """
@prefix holon: <https://w3id.org/holon/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <https://example.org/> .
ex:isTaskIn rdfs:subPropertyOf holon:isPartOf .
ex:subtaskOf rdfs:subPropertyOf holon:isPartOf .
"""


def _todo_ttl(todo: str) -> str:
    return f"""
@prefix ex: <https://example.org/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{todo}> a ex:TodoList ; rdfs:label "To-Do" .
<{TASK}> a ex:Task ; rdfs:label "Parent task" ; ex:isTaskIn <{todo}> .
<{SUB_1}> a ex:Task ; rdfs:label "First subtask" ; ex:subtaskOf <{TASK}> .
<{SUB_2}> a ex:Task ; rdfs:label "Second subtask" ; ex:subtaskOf <{TASK}> .
<{SHARED}> a ex:Task .
<{LEGACY}> a ex:Task .
"""


def _load(ds: Dataset, iri: str, ttl: str) -> None:
    ds.get_context(URIRef(iri)).parse(data=ttl, format="turtle")


@pytest.fixture(autouse=True)
def _fresh_cache():
    hc._cache._entries.clear()
    yield
    hc._cache._entries.clear()


@pytest.fixture
async def world():
    """A to-do holon holding three tasks in its own scene graph, a second holon
    that also describes SHARED, and the dataset-wide scene graph describing
    LEGACY."""
    store = RdfStore()
    store.admin = True
    store.ds = Dataset()  # default graph is NOT a union
    todo = await hc.create_entry(store, CONN, slug="todo", guid=GUID_TODO)
    other = await hc.create_entry(store, CONN, slug="other", guid=GUID_OTHER)
    _load(store.ds, CONN.ontology_graph, ONTOLOGY_TTL)
    _load(store.ds, todo.own("scene")[0], _todo_ttl(todo.holon))
    _load(store.ds, other.own("scene")[0], f"<{SHARED}> <https://example.org/note> \"also here\" .")
    _load(store.ds, CONN.scene_graph, f"<{LEGACY}> <https://example.org/note> \"dataset-wide\" .")
    store.todo, store.other = todo, other
    return store


@pytest.fixture
def http(world, tmp_path):
    app = FastAPI()
    app.include_router(holon_routes.router)

    async def _animus() -> Animus:
        return Animus("x", "GitHubIdentity", person="urn:example:person:kurt",
                      real_person="urn:example:person:kurt")

    app.dependency_overrides[require_conn] = lambda: CONN
    app.dependency_overrides[get_client] = lambda: world
    app.dependency_overrides[require_animus] = _animus
    app.dependency_overrides[get_personas] = lambda: PersonaStore(tmp_path / "personas.json")
    return TestClient(app)


def _frontmatter(text: str) -> dict:
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, text[:200]
    return yaml.safe_load(match.group(1))


# --- resolve_holder ---------------------------------------------------------------


async def test_a_task_resolves_to_the_holon_that_holds_it(world):
    holder = await resolve_holder(world, CONN, TASK)
    assert holder is not None and holder.holon == world.todo.holon


async def test_a_resource_the_dataset_wide_graphs_describe_keeps_the_old_path(world):
    _load(world.ds, CONN.scene_graph, f"<{TASK}> <https://example.org/note> \"legacy too\" .")
    assert await resolve_holder(world, CONN, TASK) is None
    assert await resolve_holder(world, CONN, LEGACY) is None


async def test_a_resource_two_holons_hold_is_not_guessed(world):
    assert await resolve_holder(world, CONN, SHARED) is None


async def test_unknown_or_unsafe_iris_have_no_holder(world):
    assert await resolve_holder(world, CONN, "urn:example:nowhere") is None
    assert await resolve_holder(world, CONN, "not an iri") is None
    assert await resolve_holder(world, CONN, "urn:x> } } DROP ALL #") is None


# --- the route ----------------------------------------------------------------------


def test_a_task_shows_its_subtasks_and_its_list(http, world):
    resp = http.get("/holon", params={"iri": TASK})
    assert resp.status_code == 200, resp.text
    fm = _frontmatter(resp.text)
    assert fm["id"] == TASK
    assert fm["heldBy"] == world.todo.holon
    assert fm["projection"]["children"] == 2
    assert fm["projection"]["parents"] == 1
    assert f"`{SUB_1}`" in resp.text and f"`{SUB_2}`" in resp.text
    assert f"`{world.todo.holon}`" in resp.text
    assert "Parent task" in resp.text  # the task's own state is read too


def test_a_subtask_shows_its_parent_task(http, world):
    fm = _frontmatter(http.get("/holon", params={"iri": SUB_1}).text)
    assert fm["heldBy"] == world.todo.holon
    assert fm["projection"]["parents"] == 1
    assert fm["projection"]["children"] == 0


def test_the_todo_holon_itself_is_read_as_before(http, world):
    resp = http.get("/holon", params={"iri": "todo"})
    assert resp.status_code == 200
    fm = _frontmatter(resp.text)
    assert fm["id"] == world.todo.holon
    assert "heldBy" not in fm
    assert fm["projection"]["children"] == 1  # the top-level task, via isTaskIn


def test_a_dataset_wide_resource_is_read_as_before(http, world):
    resp = http.get("/holon", params={"iri": LEGACY})
    assert resp.status_code == 200
    fm = _frontmatter(resp.text)
    assert "heldBy" not in fm and "catalog" not in fm
    assert "dataset-wide" in resp.text


async def test_a_restricted_holder_gates_its_tasks(http, world):
    await hc.set_read_access(world, CONN, "todo", restricted=True)
    world.admin = False
    assert http.get("/holon", params={"iri": TASK}).status_code == 403
