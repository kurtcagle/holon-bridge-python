"""Extract a subordinate holon: move a set of subjects out of a catalogued holon into
a new one.

``extract(parent, subjects, slug=...)`` catalogues a new holon C and, in the *same*
SPARQL Update request, moves every triple whose subject is in ``subjects`` from the
parent's own scene graphs into C's first scene graph, moves the fluent ledger entries of
any of those subjects from the parent's fluent graphs into C's first fluent graph, and
records containment: ``C holon:isPartOf P`` (in a scene graph of each, so each side
lists the other as a neighbour) and ``s holon:isPartOf C`` for every moved subject.

One update request is one transaction on Jena, so the entry, the move and the links all
happen or none do. That is the whole of the undo story: there is nothing to put back,
unlike :mod:`holonbridge.succession`, which is several steps. (Atomicity is Jena's
behaviour, not something this module enforces; it has not been run against a live Jena.)

What is deliberately *not* done, so nobody has to find out the hard way:

* **Subjects keep their IRIs.** Nothing is renamed, so every reference to a moved
  subject, in this holon or any other, still resolves. C's own IRI is new
  (``urn:holon:{slug}-{uuid}``); the moved subjects are its parts.
* **Only triples whose subject is in the set move.** Triples *about* a moved subject
  that sit in another subject's description stay where they are.
* **A blank-node object refuses the move** (409 ``blank_node_objects``). A blank node
  cannot be moved by identity unless its own triples go too, and following them would
  mean guessing where the subject set ends.
* **Only the parent's own scene and fluent graphs are read.** A subject described only
  in a referenced graph is not the parent's to move and is reported missing. Event,
  shape, named-query and reactor graphs are not touched. ``hevt:Transaction`` resources
  stay with the parent because one transaction may span moved and unmoved fluents.
* **Fluent triggers do not fire** for the move, and lifecycle is not consulted (it is
  not holon-aware; see the plan's Phase 3 limits).
* **No portal is left behind.** The plan allowed one, optionally; it is not built.
* C inherits the parent's ``restricted`` flag, so extracting from a read-gated holon
  never leaks its content into an open one, and (unless told not to) a copy of the
  parent's references, so the moved subjects are still read in the same context.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final, Sequence

from . import holon_catalog as hc
from . import write_lock
from .conn import Conn
from .fluent import HEVT_NS
from .fuseki import FusekiClient

MAX_SUBJECTS: Final = 500
_IS_PART_OF: Final = hc.HOLON + "isPartOf"


@dataclass(frozen=True)
class Extracted:
    parent: str
    holon: hc.HolonGraphs
    subjects: tuple[str, ...]
    scene_triples: int
    ledger_entries: int
    ledger_triples: int

    def as_dict(self) -> dict:
        return {
            "parent": self.parent,
            "holon": self.holon.holon,
            "subjects": list(self.subjects),
            "moved": {
                "scene_triples": self.scene_triples,
                "ledger_entries": self.ledger_entries,
                "ledger_triples": self.ledger_triples,
            },
            "left_behind": [f"{self.holon.holon} holon:isPartOf {self.parent}"],
        }


def _refuse(code: str, message: str, status: int = 400) -> hc.CatalogError:
    return hc.CatalogError(code, message, status=status)


def _values(items: Sequence[str]) -> str:
    return " ".join(f"<{i}>" for i in items)


def _clean_subjects(subjects: Sequence[str], parent: hc.HolonGraphs, snap: hc.CatalogSnapshot) -> tuple[str, ...]:
    unique = tuple(dict.fromkeys(subjects))
    if not unique:
        raise _refuse("no_subjects", "name at least one subject to extract")
    if len(unique) > MAX_SUBJECTS:
        raise _refuse(
            "too_many_subjects", f"at most {MAX_SUBJECTS} subjects can be extracted at once, got {len(unique)}"
        )
    for subject in unique:
        hc._iri(subject)  # refuses anything that could change the shape of the update
        if subject == parent.holon or subject in snap.entries:
            raise _refuse(
                "subject_is_a_holon",
                f"{subject} is a catalogued holon; a holon cannot be extracted as a subject of another",
            )
    return unique


async def _count(client: FusekiClient, conn: Conn, query: str, *names: str) -> tuple[int, ...]:
    result = await client.select(conn, query)
    rows = result.get("results", {}).get("bindings", [])
    row = rows[0] if rows else {}
    return tuple(int(row.get(name, {}).get("value", "0")) for name in names)


async def extract(
    client: FusekiClient,
    conn: Conn,
    parent: str,
    *,
    slug: str,
    subjects: Sequence[str],
    label: str | None = None,
    roles: Sequence[str] = hc.DEFAULT_ROLES,
    inherit_references: bool = True,
) -> Extracted:
    """Create a holon ``slug`` from ``subjects`` of the catalogued holon ``parent``.

    Raises :class:`holon_catalog.CatalogError`: 404 for an unknown parent or a subject
    the parent does not own a description of, 409 for a taken slug, a blank-node
    object, or ledger entries with no fluent graph to go to, 400 for bad input.
    """
    hc.validate_slug(slug)
    role_list = hc._validate_roles(roles)

    async with write_lock.for_conn(conn):
        snap = await hc.snapshot(client, conn, refresh=True)
        parent_entry = await hc._require_entry(snap, parent)
        if slug in snap.by_slug:
            raise _refuse("slug_taken", f"slug {slug!r} is already catalogued", 409)
        wanted = _clean_subjects(subjects, parent_entry, snap)

        scene_graphs = parent_entry.own("scene")
        ledger_graphs = parent_entry.own("fluent")
        gs, ss = _values(scene_graphs), _values(wanted)

        found_rows = (
            await client.select(
                conn,
                f"SELECT DISTINCT ?s WHERE {{ VALUES ?g {{ {gs} }} VALUES ?s {{ {ss} }} GRAPH ?g {{ ?s ?p ?o }} }}",
            )
        ).get("results", {}).get("bindings", [])
        found = {b["s"]["value"] for b in found_rows}
        missing = [s for s in wanted if s not in found]
        if missing:
            raise _refuse(
                "subject_not_found",
                f"{parent_entry.holon} has no description of {', '.join(missing)} in its own scene graphs",
                404,
            )

        (blank,) = await _count(
            client,
            conn,
            f"SELECT (COUNT(*) AS ?n) WHERE {{ VALUES ?g {{ {gs} }} VALUES ?s {{ {ss} }} "
            f"GRAPH ?g {{ ?s ?p ?o FILTER(isBlank(?o)) }} }}",
            "n",
        )
        (scene_triples,) = await _count(
            client,
            conn,
            f"SELECT (COUNT(*) AS ?n) WHERE {{ VALUES ?g {{ {gs} }} VALUES ?s {{ {ss} }} GRAPH ?g {{ ?s ?p ?o }} }}",
            "n",
        )

        entries = ledger_triples = 0
        if ledger_graphs:
            lg = _values(ledger_graphs)
            ledger_where = (
                f"VALUES ?g {{ {lg} }} VALUES ?f {{ {ss} }} "
                f"GRAPH ?g {{ ?a <{HEVT_NS}forFluent> ?f . ?a ?p ?o"
            )
            entries, ledger_triples = await _count(
                client,
                conn,
                f"SELECT (COUNT(DISTINCT ?a) AS ?e) (COUNT(*) AS ?t) WHERE {{ {ledger_where} }} }}",
                "e",
                "t",
            )
            (ledger_blank,) = await _count(
                client,
                conn,
                f"SELECT (COUNT(*) AS ?n) WHERE {{ {ledger_where} FILTER(isBlank(?o)) }} }}",
                "n",
            )
            blank += ledger_blank
        if blank:
            raise _refuse(
                "blank_node_objects",
                f"{blank} triple(s) of the subjects have a blank node as object; a blank node cannot "
                "be moved by identity, so nothing was moved",
                409,
            )
        if entries and "fluent" not in role_list:
            raise _refuse(
                "no_graph_for_role",
                "the subjects have fluent ledger entries to move; the new holon needs a 'fluent' role",
                409,
            )

        holon = hc.mint_holon_iri(slug, guid=str(uuid.uuid4()))
        new_scene = conn.holon_graph(holon, "scene", 1)
        references = parent_entry.references if inherit_references else ()
        operations = [
            hc.entry_insert(
                conn,
                holon=holon,
                slug=slug,
                label=label,
                roles=role_list,
                restricted=parent_entry.restricted,
                references=references,
            ),
            f"DELETE {{ GRAPH ?g {{ ?s ?p ?o }} }} INSERT {{ GRAPH <{new_scene}> {{ ?s ?p ?o }} }} "
            f"WHERE {{ VALUES ?g {{ {gs} }} VALUES ?s {{ {ss} }} GRAPH ?g {{ ?s ?p ?o }} }}",
        ]
        if entries:
            new_ledger = conn.holon_graph(holon, "fluent", 1)
            operations.append(
                f"DELETE {{ GRAPH ?g {{ ?a ?p ?o }} }} INSERT {{ GRAPH <{new_ledger}> {{ ?a ?p ?o }} }} "
                f"WHERE {{ {ledger_where} }} }}"
            )
        parts = "".join(f"  <{s}> <{_IS_PART_OF}> <{holon}> .\n" for s in wanted)
        operations.append(
            f"INSERT DATA {{\n"
            f"  GRAPH <{scene_graphs[0]}> {{ <{holon}> <{_IS_PART_OF}> <{parent_entry.holon}> . }}\n"
            f"  GRAPH <{new_scene}> {{\n  <{holon}> <{_IS_PART_OF}> <{parent_entry.holon}> .\n{parts}  }}\n"
            f"}}"
        )

        await client.update(conn, " ;\n".join(operations))
        hc.invalidate(conn)
        snap = await hc.snapshot(client, conn, refresh=True)

    return Extracted(
        parent=parent_entry.holon,
        holon=snap.entries[holon],
        subjects=wanted,
        scene_triples=scene_triples,
        ledger_entries=entries,
        ledger_triples=ledger_triples,
    )
