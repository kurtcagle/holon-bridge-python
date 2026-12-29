"""The holon catalog: which holons exist, and which graphs make up each one.

A dataset has always been one big set of role graphs (``urn:{dataset}:scene``,
``urn:{dataset}:events`` ...). The catalog adds a finer unit. A *catalogued*
holon owns any number of top-level named graphs per role (shape, scene, event,
fluent, named-query, reactor, report, evidence), and may *reference* graphs it does
not own (a shared ontology, a taxonomy, a parent's shapes) through explicit, ordered
edges. Nothing is inherited implicitly.

Design decisions this module implements (see
``docs/architecture/holon-catalog-plan.databook.md``):

- **One graph, unscoped.** The catalog is the ``catalog`` graph role. It is
  never persona-scoped, because the persona overlay suppresses a lower-ranked
  graph's triples per predicate, which would silently hide a holon's graph
  pointers. Only administrators and the bridge write it (``acl.check_write`` and
  ``check_replace`` enforce that through :func:`is_catalog_graph`).
- **Ownership comes from here, never from an IRI.** A graph IRI is minted by
  ``Conn.holon_graph`` from the holon IRI, but nothing parses it back.
  :func:`owner_of` is the single source of truth.
- **One direction asserted.** The catalog states holon -> graph. The inverse
  (graph -> holon) is derived when the catalog is loaded, in line with the
  query-time-inverse principle used for ``across`` neighbours in ``holon.py``.
- **Declare eagerly, materialise lazily.** A catalogued graph exists in the
  catalog from the moment the holon is created, but nothing is written to the
  store for it. TDB2 drops an empty graph anyway, so seeding one would be both
  wasteful and misleading; the graph appears with its first triple.
- **No catalog, no change.** A dataset with no catalog entries behaves exactly
  as before. :func:`resolve_or_root` returns an *implicit root* holon whose
  graphs are today's dataset-wide ones, with ``fluent`` resolving to the same
  graph as ``event`` (history still lives in the events graph there).
- **One holon per graph, several roles allowed.** A holon may declare one graph
  under two roles (``event`` and ``fluent`` over the same graph is the legacy
  shape). Two different holons may not own the same graph.

Phase 1 of the plan: this module is additive. Nothing else calls it yet except
the ACL guard on the catalog graph itself.

Callers of the write functions must not already hold ``write_lock.for_conn``:
the lock is not reentrant, and every write here takes it so that ordinals and
slug uniqueness are decided against a baseline no other call can change.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Final, Iterable, Mapping, Sequence

from . import audit, write_lock
from .cache import RegistryCache
from .conn import HOLON_IRI_PREFIX, HOLON_ROLES, Conn
from .fuseki import FusekiClient

HOLON: Final = "https://w3id.org/holon/"
RDF_TYPE: Final = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL: Final = "http://www.w3.org/2000/01/rdf-schema#label"

CATALOG_ENTRY: Final = HOLON + "CatalogEntry"
HOLON_GRAPH: Final = HOLON + "HolonGraph"
GRAPH_REFERENCE: Final = HOLON + "GraphReference"

SLUG: Final = HOLON + "slug"
GRAPH_ORDER: Final = HOLON + "graphOrder"
GRAPH_STATUS: Final = HOLON + "graphStatus"
REFERENCES: Final = HOLON + "references"
REFERENCED_GRAPH: Final = HOLON + "referencedGraph"
INHERITED_ROLE: Final = HOLON + "inheritedRole"
REFERENCE_ORDER: Final = HOLON + "referenceOrder"
READ_ACCESS: Final = HOLON + "readAccess"
READ_RESTRICTED: Final = HOLON + "Restricted"

#: The role that is in a holon's scope but not in its default reading.
EVIDENCE: Final = "evidence"

ACTIVE: Final = "active"
RETIRED: Final = "retired"

#: holon role -> the predicate that points from a holon to one of its graphs.
ROLE_PREDICATE: Final[dict[str, str]] = {
    "shape": HOLON + "hasShapeGraph",
    "scene": HOLON + "hasSceneGraph",
    "event": HOLON + "hasEventGraph",
    "fluent": HOLON + "hasFluentGraph",
    "named-query": HOLON + "hasNamedQueryGraph",
    "reactor": HOLON + "hasReactorGraph",
    "report": HOLON + "hasReportGraph",
    "evidence": HOLON + "hasEvidenceGraph",
}
PREDICATE_ROLE: Final[dict[str, str]] = {v: k for k, v in ROLE_PREDICATE.items()}

#: Roles a reference can be inherited as: the holon roles, plus the two
#: dataset-level reference graphs every holon may want to see.
REFERENCE_ROLES: Final = HOLON_ROLES + ("ontology", "taxonomy")

#: A new holon declares these unless told otherwise. Only ``scene`` is
#: required; the rest cost nothing to declare because graphs materialise lazily.
DEFAULT_ROLES: Final = ("scene", "fluent", "event", "report")

#: The dataset-wide role graph a holon role maps to when a holon is the
#: implicit root (no catalog). ``fluent`` shares the events graph (plan D8).
#: ``evidence`` is absent: there is no dataset-wide evidence graph.
LEGACY_ROLE: Final[dict[str, str]] = {
    "shape": "shacl",
    "scene": "scene",
    "event": "events",
    "fluent": "events",
    "named-query": "named-queries",
    "reactor": "named-triggers",
    "report": "validation-reports",
}

SLUG_RE: Final = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
GUID_RE: Final = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
_IRI_BAD: Final = re.compile(r'[\s<>"{}|^`\\]')

_CACHE_KIND: Final = "catalog"
_cache = RegistryCache()


# --------------------------------------------------------------------------
# Naming helpers (no I/O -- acl.py imports these)
# --------------------------------------------------------------------------


def catalog_graph(holons_graph: str) -> str:
    """``urn:example:holons`` -> ``urn:example:catalog`` (the bank-scoped form
    follows for free), derived the same way ``audit.audit_graph`` is. Equal to
    ``Conn.catalog_graph`` for the same dataset."""
    suffix = ":holons"
    if not holons_graph.endswith(suffix):
        raise ValueError(f"expected holons_graph to end with {suffix!r}, got {holons_graph!r}")
    return holons_graph[: -len(suffix)] + ":catalog"


def is_catalog_graph(target: str, holons_graph: str) -> bool:
    """Whether ``target`` is the holon catalog, which only administrators and
    the bridge may write."""
    return target == catalog_graph(holons_graph)


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


class CatalogError(ValueError):
    """A refused catalog operation. ``code`` is stable, ``status`` the HTTP
    status a route should use."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class CatalogGraph:
    """One graph a holon owns, in one role."""

    iri: str
    role: str
    order: int
    status: str = ACTIVE


@dataclass(frozen=True)
class Reference:
    """A graph a holon sees without owning it, inherited as ``role``.

    ``source`` is ``"catalog"`` for a declared edge and ``"dataset"`` for the
    implicit root's view of the dataset-wide ontology and taxonomy.
    """

    graph: str
    role: str
    order: int
    iri: str | None = None
    source: str = "catalog"


@dataclass(frozen=True)
class ScopeEntry:
    """One graph in a holon's read scope for a role, own graphs first."""

    iri: str
    role: str
    source: str  # "own" | "referenced"


@dataclass(frozen=True)
class HolonGraphs:
    holon: str
    slug: str | None
    label: str | None
    implicit: bool
    graphs: tuple[CatalogGraph, ...] = ()
    references: tuple[Reference, ...] = ()
    #: Reads of this holon's graphs need a holon-level ``holon:grantsRead`` (or
    #: administrator, or a read delegation). Off by default: read parity (plan D7).
    restricted: bool = False

    def own(self, role: str, *, include_retired: bool = False) -> tuple[str, ...]:
        """The IRIs of this holon's own graphs for ``role``, in declared order."""
        found = [
            g
            for g in self.graphs
            if g.role == role and (include_retired or g.status == ACTIVE)
        ]
        return tuple(g.iri for g in sorted(found, key=lambda g: g.order))

    def read_scope(self, role: str) -> tuple[ScopeEntry, ...]:
        """Own graphs for ``role`` first (declared order), then graphs
        referenced as ``role`` (declared order). Highest precedence first,
        matching how ``persona_scope`` orders a scope. Duplicates keep their
        first, highest-precedence position."""
        entries: list[ScopeEntry] = [ScopeEntry(iri, role, "own") for iri in self.own(role)]
        refs = sorted((r for r in self.references if r.role == role), key=lambda r: r.order)
        entries.extend(ScopeEntry(r.graph, role, "referenced") for r in refs)
        seen: set[str] = set()
        unique: list[ScopeEntry] = []
        for entry in entries:
            if entry.iri not in seen:
                seen.add(entry.iri)
                unique.append(entry)
        return tuple(unique)

    def scope_graphs(self) -> tuple[str, ...]:
        """Every graph a holon-scoped query may see: its own active graphs in every
        role, then the graphs it references, each once. This is the dataset a
        ``holon`` query runs against, so a query that names nothing reads this and
        nothing else."""
        own = [g.iri for g in sorted(self.graphs, key=lambda g: (g.role, g.order, g.iri)) if g.status == ACTIVE]
        refs = [r.graph for r in sorted(self.references, key=lambda r: (r.order, r.graph))]
        return merge_unique(own, refs)

    def default_graphs(self) -> tuple[str, ...]:
        """What a holon query reads when it names no graph: :meth:`scope_graphs`
        without the evidence graphs, own or referenced. Evidence is what somebody
        said, not what the holon holds to be true, so it is there for a query that
        asks for it (``GRAPH <...>``, or the ``graph`` argument) and never turns up
        in one that doesn't."""
        evidence = {g.iri for g in self.graphs if g.role == EVIDENCE}
        evidence |= {r.graph for r in self.references if r.role == EVIDENCE}
        return tuple(g for g in self.scope_graphs() if g not in evidence)

    def as_dict(self) -> dict[str, Any]:
        return {
            "holon": self.holon,
            "slug": self.slug,
            "label": self.label,
            "implicit": self.implicit,
            "restricted": self.restricted,
            "graphs": [
                {"iri": g.iri, "role": g.role, "order": g.order, "status": g.status}
                for g in self.graphs
            ],
            "references": [
                {
                    "iri": r.iri,
                    "graph": r.graph,
                    "role": r.role,
                    "order": r.order,
                    "source": r.source,
                }
                for r in self.references
            ],
        }


@dataclass(frozen=True)
class CatalogSnapshot:
    """The whole catalog, loaded once and cached."""

    entries: dict[str, HolonGraphs] = field(default_factory=dict)
    #: graph IRI -> owning holon IRI (retired graphs stay owned)
    owner: dict[str, str] = field(default_factory=dict)
    by_slug: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def build_snapshot(rows: Iterable[tuple[str, str, str]]) -> CatalogSnapshot:
    """Assemble a snapshot from ``(subject, predicate, object)`` rows.

    Pure, so it is tested without a store. Tolerant of a hand-edited catalog:
    a missing order or status falls back to a default rather than hiding the
    holon, and a holon with no slug is still resolvable by IRI.
    """
    props: dict[str, dict[str, list[str]]] = {}
    for s, p, o in rows:
        props.setdefault(s, {}).setdefault(p, []).append(o)

    def one(subject: str, predicate: str) -> str | None:
        values = props.get(subject, {}).get(predicate)
        return values[0] if values else None

    entries: dict[str, HolonGraphs] = {}
    owner: dict[str, str] = {}
    by_slug: dict[str, str] = {}

    for subject, preds in sorted(props.items()):
        if CATALOG_ENTRY not in preds.get(RDF_TYPE, []):
            continue

        graphs: list[CatalogGraph] = []
        for predicate, role in PREDICATE_ROLE.items():
            for position, iri in enumerate(sorted(preds.get(predicate, [])), start=1):
                graphs.append(
                    CatalogGraph(
                        iri=iri,
                        role=role,
                        order=_int(one(iri, GRAPH_ORDER) or "", position),
                        status=one(iri, GRAPH_STATUS) or ACTIVE,
                    )
                )
                owner.setdefault(iri, subject)

        references: list[Reference] = []
        for node in sorted(preds.get(REFERENCES, [])):
            graph = one(node, REFERENCED_GRAPH)
            role = one(node, INHERITED_ROLE)
            if graph is None or role is None:
                continue  # an incomplete reference node is ignored, not fatal
            references.append(
                Reference(
                    graph=graph,
                    role=role,
                    order=_int(one(node, REFERENCE_ORDER) or "", 0),
                    iri=node,
                )
            )

        slug = one(subject, SLUG)
        entries[subject] = HolonGraphs(
            holon=subject,
            slug=slug,
            label=one(subject, RDFS_LABEL),
            implicit=False,
            graphs=tuple(sorted(graphs, key=lambda g: (g.role, g.order, g.iri))),
            references=tuple(sorted(references, key=lambda r: (r.order, r.graph))),
            restricted=READ_RESTRICTED in preds.get(READ_ACCESS, []),
        )
        if slug:
            by_slug.setdefault(slug, subject)

    return CatalogSnapshot(entries=entries, owner=owner, by_slug=by_slug)


async def _load(client: FusekiClient, conn: Conn) -> CatalogSnapshot:
    result = await client.select(
        conn, f"SELECT ?s ?p ?o WHERE {{ GRAPH <{conn.catalog_graph}> {{ ?s ?p ?o }} }}"
    )
    rows = [
        (b["s"]["value"], b["p"]["value"], b["o"]["value"])
        for b in result.get("results", {}).get("bindings", [])
    ]
    return build_snapshot(rows)


async def snapshot(client: FusekiClient, conn: Conn, *, refresh: bool = False) -> CatalogSnapshot:
    """The cached catalog for this dataset (60 s TTL, invalidated by every write
    made through this module)."""
    return await _cache.get(client, conn, kind=_CACHE_KIND, loader=_load, refresh=refresh)


def invalidate(conn: Conn) -> None:
    _cache.invalidate(conn, _CACHE_KIND)


# --------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------


def implicit_root(conn: Conn) -> HolonGraphs:
    """The holon a dataset is treated as when nothing is catalogued: today's
    dataset-wide graphs, with ``fluent`` sharing the events graph, and the
    dataset ontology and taxonomy visible as references."""
    graphs = tuple(
        CatalogGraph(iri=conn.graph(legacy), role=role, order=1)
        for role, legacy in LEGACY_ROLE.items()
    )
    references = (
        Reference(graph=conn.ontology_graph, role="ontology", order=1, source="dataset"),
        Reference(graph=conn.taxonomy_graph, role="taxonomy", order=2, source="dataset"),
    )
    return HolonGraphs(
        holon=conn.implicit_root_holon,
        slug=None,
        label=None,
        implicit=True,
        graphs=graphs,
        references=references,
    )


async def list_holons(client: FusekiClient, conn: Conn) -> list[HolonGraphs]:
    snap = await snapshot(client, conn)
    return [snap.entries[iri] for iri in sorted(snap.entries)]


async def resolve(client: FusekiClient, conn: Conn, holon: str) -> HolonGraphs | None:
    """The catalogued holon named by IRI or slug, or ``None`` if there is no
    such catalog entry. Does not fall back to the implicit root; see
    :func:`resolve_or_root` for that."""
    snap = await snapshot(client, conn)
    if holon in snap.entries:
        return snap.entries[holon]
    iri = snap.by_slug.get(holon)
    return snap.entries[iri] if iri else None


async def resolve_or_root(
    client: FusekiClient, conn: Conn, holon: str | None = None
) -> HolonGraphs:
    """The graphs to use for ``holon``: its catalog entry if it has one,
    otherwise the implicit root. This is what keeps an uncatalogued holon (or a
    dataset with no catalog at all) on today's dataset-wide graphs."""
    if holon:
        found = await resolve(client, conn, holon)
        if found is not None:
            return found
    return implicit_root(conn)


async def owner_of(client: FusekiClient, conn: Conn, graph: str) -> str | None:
    """The catalogued holon that owns ``graph``, or ``None`` (a dataset-level
    graph, or one nobody has claimed)."""
    return (await snapshot(client, conn)).owner.get(graph)


def safe_graph(value: str) -> bool:
    """Whether ``value`` can be written into a query as ``<value>``. A graph the
    catalog owns always can, so one that cannot is not a catalogued graph."""
    return bool(value) and ":" in value and not _IRI_BAD.search(value)


def merge_unique(*groups: Iterable[str]) -> tuple[str, ...]:
    """The IRIs of ``groups`` concatenated, each kept at its first position."""
    seen: dict[str, None] = {}
    for group in groups:
        for iri in group:
            seen.setdefault(iri, None)
    return tuple(seen)


def pick_write_graph(
    entry: HolonGraphs, *, role: str | None = None, graph: str | None = None
) -> str:
    """The graph a write for this holon should land in.

    ``graph`` must be one the holon owns (and still active); ``role``, if also
    given, must be a role the holon declared that graph under. With only
    ``role``, the target is the holon's first active graph for it. A holon with
    several graphs for a role is written to its first by default; naming the
    graph is how to reach another. Never falls back to a dataset-wide graph: a
    write that names a holon and cannot be placed in it is refused, not
    redirected.
    """
    if role is not None and role not in HOLON_ROLES:
        raise CatalogError("bad_role", f"unknown holon role {role!r}; expected from {list(HOLON_ROLES)}")
    if graph:
        owned = [g for g in entry.graphs if g.iri == graph]
        if not owned:
            raise CatalogError("not_owned", f"{graph} is not a graph of {entry.holon}")
        if role is not None and not any(g.role == role for g in owned):
            raise CatalogError("role_mismatch", f"{graph} is not declared as a {role} graph of {entry.holon}")
        if all(g.status != ACTIVE for g in owned):
            raise CatalogError("graph_retired", f"{graph} is retired", status=409)
        return graph
    if role is None:
        raise CatalogError("graph_required", "name a role or a graph of the holon to write to")
    active = entry.own(role)
    if not active:
        raise CatalogError(
            "no_graph_for_role", f"{entry.holon} has no active {role} graph", status=409
        )
    return active[0]


# --------------------------------------------------------------------------
# Writes
# --------------------------------------------------------------------------


def _literal(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _iri(value: str) -> str:
    if not value or _IRI_BAD.search(value) or ":" not in value:
        raise CatalogError("bad_iri", f"{value!r} is not usable as a graph or holon IRI")
    return f"<{value}>"


def validate_slug(slug: str) -> str:
    if not isinstance(slug, str) or not SLUG_RE.match(slug) or len(slug) > 64:
        raise CatalogError(
            "bad_slug",
            "slug must be 1-64 characters of lowercase letters, digits and single hyphens",
        )
    return slug


def mint_holon_iri(slug: str, *, guid: str | None = None) -> str:
    """``urn:holon:{slug}-{uuid4}``. No colons in the slug or the GUID, since
    several helpers elsewhere split IRIs on ``:``."""
    validate_slug(slug)
    value = guid or str(uuid.uuid4())
    if not GUID_RE.match(value):
        raise CatalogError("bad_guid", "guid must be a lowercase hyphenated UUID")
    return f"{HOLON_IRI_PREFIX}{slug}-{value}"


def _validate_roles(roles: Sequence[str]) -> tuple[str, ...]:
    ordered = tuple(dict.fromkeys(roles))
    unknown = [r for r in ordered if r not in HOLON_ROLES]
    if unknown:
        raise CatalogError(
            "bad_role", f"unknown holon role(s) {unknown}; expected from {list(HOLON_ROLES)}"
        )
    if "scene" not in ordered:
        raise CatalogError("scene_required", "a catalogued holon needs at least one scene graph")
    return ordered


_PREFIXES: Final = f"""PREFIX holon: <{HOLON}>
PREFIX rdfs:  <http://www.w3.org/2000/01/rdf-schema#>
PREFIX rdf:   <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX xsd:   <http://www.w3.org/2001/XMLSchema#>
"""


def _checked_graph(value: str) -> str:
    _iri(value)  # raises on an unusable IRI
    return value


def _graph_triples(holon: str, role: str, iri: str, ordinal: int) -> str:
    predicate = ROLE_PREDICATE[role]
    return (
        f"  <{holon}> <{predicate}> <{iri}> .\n"
        f"  <{iri}> a <{HOLON_GRAPH}> ;\n"
        f"      <{GRAPH_ORDER}> {ordinal} ;\n"
        f'      <{GRAPH_STATUS}> "{ACTIVE}" .\n'
    )


def entry_insert(
    conn: Conn,
    *,
    holon: str,
    slug: str,
    label: str | None,
    roles: Sequence[str],
    restricted: bool = False,
    references: Sequence[Reference] = (),
    graph_iris: Mapping[str, Sequence[str]] | None = None,
) -> str:
    """The ``INSERT DATA`` that catalogues ``holon``: its entry, one graph per role
    and any ``references`` (copied with fresh nodes, numbered from 1). Pure, so a
    caller can put it in one update request with other operations -- the extract
    path does, so the entry and the data move succeed or fail together.

    ``graph_iris`` declares existing graphs instead of minting new ones through
    ``Conn.holon_graph`` (the adopt path): role -> IRIs, numbered from 1 in the order given. ``roles`` is
    ignored then."""
    body = [f"  <{holon}> a <{CATALOG_ENTRY}> ;", f"      <{SLUG}> {_literal(slug)}"]
    if label:
        body[-1] += " ;"
        body.append(f"      <{RDFS_LABEL}> {_literal(label)}")
    if restricted:
        body[-1] += " ;"
        body.append(f"      <{READ_ACCESS}> <{READ_RESTRICTED}>")
    body[-1] += " .\n"
    triples = "\n".join(body)
    if graph_iris is None:
        for role in roles:
            triples += _graph_triples(holon, role, conn.holon_graph(holon, role, 1), 1)
    else:
        for role, iris in graph_iris.items():
            for ordinal, iri in enumerate(iris, start=1):
                triples += _graph_triples(holon, role, _checked_graph(iri), ordinal)
    for number, ref in enumerate(references, start=1):
        node = f"{holon}:ref:{number}"
        triples += (
            f"  <{holon}> <{REFERENCES}> <{node}> .\n"
            f"  <{node}> a <{GRAPH_REFERENCE}> ;\n"
            f"      <{REFERENCED_GRAPH}> {_iri(ref.graph)} ;\n"
            f"      <{INHERITED_ROLE}> {_literal(ref.role)} ;\n"
            f"      <{REFERENCE_ORDER}> {ref.order} .\n"
        )
    return f"{_PREFIXES}INSERT DATA {{ GRAPH <{conn.catalog_graph}> {{\n{triples}}} }}"


async def create_entry(
    client: FusekiClient,
    conn: Conn,
    *,
    slug: str,
    label: str | None = None,
    roles: Sequence[str] = DEFAULT_ROLES,
    guid: str | None = None,
    restricted: bool = False,
) -> HolonGraphs:
    """Catalogue a new holon: mint its IRI, declare one graph per requested role
    and write the entry in a single SPARQL Update (so creation is atomic).

    No graph is written to the store; each appears with its first triple. The
    slug must be unique in this dataset's catalog. ``guid`` exists so tests and
    imports can fix the identifier; normal callers leave it out. ``restricted``
    declares the holon read-gated from the start (see :func:`set_read_access`).
    """
    validate_slug(slug)
    role_list = _validate_roles(roles)
    holon = mint_holon_iri(slug, guid=guid)

    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        if slug in snap.by_slug:
            raise CatalogError("slug_taken", f"slug {slug!r} is already catalogued", status=409)
        if holon in snap.entries:
            raise CatalogError("holon_exists", f"{holon} is already catalogued", status=409)

        await client.update(
            conn,
            entry_insert(
                conn, holon=holon, slug=slug, label=label, roles=role_list, restricted=restricted
            ),
        )
        invalidate(conn)
        snap = await snapshot(client, conn, refresh=True)
    return snap.entries[holon]


#: Dataset-wide graphs a holon may adopt by default: the implicit root's own.
_ADOPTABLE_ROLES: Final = tuple(LEGACY_ROLE)
MAX_ADOPTED_GRAPHS: Final = 50


def _system_graphs(conn: Conn) -> frozenset[str]:
    """Graphs the bridge itself depends on and so a holon may not own: every
    dataset-wide graph that is not a content graph (the registries, the catalog,
    the ontology and taxonomy -- reference those instead -- the audit log and so on)."""
    content = {conn.graph(legacy) for legacy in LEGACY_ROLE.values()}
    from .conn import GRAPH_ROLES

    return frozenset(conn.graph(role) for role in GRAPH_ROLES) - content


async def adopt_entry(
    client: FusekiClient,
    conn: Conn,
    *,
    slug: str,
    label: str | None = None,
    roles: Sequence[str] | None = None,
    graphs: Mapping[str, Sequence[str]] | None = None,
    restricted: bool = False,
    guid: str | None = None,
) -> HolonGraphs:
    """Catalogue a holon over graphs that already exist, so no data moves.

    With no ``graphs`` the holon owns the dataset's own content graphs for ``roles``
    (default: every role, so the result is the implicit root made explicit: scene,
    events for both ``event`` and ``fluent``, shapes, named queries, triggers).
    ``graphs`` (role -> IRIs) replaces the default for a role and adds a role not in
    ``roles``. A graph another holon owns is refused (409 ``graph_owned``), as is a
    bridge system graph (400 ``system_graph``). The entry is one atomic write.
    """
    validate_slug(slug)
    chosen: dict[str, list[str]] = {}
    for role in roles if roles is not None else _ADOPTABLE_ROLES:
        if role in HOLON_ROLES and role not in LEGACY_ROLE:
            raise CatalogError(
                "no_dataset_graph",
                f"the dataset has no {role} graph of its own to adopt; name one in graphs",
            )
        if role not in LEGACY_ROLE:
            raise CatalogError(
                "bad_role", f"unknown holon role {role!r}; expected from {list(HOLON_ROLES)}"
            )
        chosen[role] = [conn.graph(LEGACY_ROLE[role])]
    for role, iris in (graphs or {}).items():
        if role not in HOLON_ROLES:
            raise CatalogError(
                "bad_role", f"unknown holon role {role!r}; expected from {list(HOLON_ROLES)}"
            )
        chosen[role] = list(dict.fromkeys(iris))
    chosen = {role: iris for role, iris in chosen.items() if iris}
    _validate_roles(list(chosen))
    flat = [iri for iris in chosen.values() for iri in iris]
    if len(set(flat)) > MAX_ADOPTED_GRAPHS:
        raise CatalogError("too_many_graphs", f"adopt at most {MAX_ADOPTED_GRAPHS} graphs at once")
    system = _system_graphs(conn)
    for iri in flat:
        _iri(iri)
        if iri in system or audit.is_audit_graph(iri, conn.holons_graph) or is_catalog_graph(
            iri, conn.holons_graph
        ):
            raise CatalogError(
                "system_graph",
                f"{iri} is a bridge system graph and cannot belong to a holon "
                "(reference the ontology or taxonomy instead)",
            )
    holon = mint_holon_iri(slug, guid=guid)

    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        if slug in snap.by_slug:
            raise CatalogError("slug_taken", f"slug {slug!r} is already catalogued", status=409)
        if holon in snap.entries:
            raise CatalogError("holon_exists", f"{holon} is already catalogued", status=409)
        owned = sorted({f"{iri} (owned by {snap.owner[iri]})" for iri in flat if iri in snap.owner})
        if owned:
            raise CatalogError(
                "graph_owned", "already owned by another holon: " + "; ".join(owned), status=409
            )
        await client.update(
            conn,
            entry_insert(
                conn,
                holon=holon,
                slug=slug,
                label=label,
                roles=list(chosen),
                restricted=restricted,
                graph_iris=chosen,
            ),
        )
        invalidate(conn)
        snap = await snapshot(client, conn, refresh=True)
    return snap.entries[holon]


async def _require_entry(snap: CatalogSnapshot, holon: str) -> HolonGraphs:
    entry = snap.entries.get(holon) or snap.entries.get(snap.by_slug.get(holon, ""))
    if entry is None:
        raise CatalogError("not_catalogued", f"{holon!r} is not a catalogued holon", status=404)
    return entry


async def add_graph(client: FusekiClient, conn: Conn, holon: str, role: str) -> str:
    """Declare one more graph for ``role`` on a catalogued holon and return its
    IRI. Ordinals are never reused, even after a graph is retired."""
    if role not in HOLON_ROLES:
        raise CatalogError("bad_role", f"unknown holon role {role!r}")
    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        entry = await _require_entry(snap, holon)
        ordinal = 1 + max((g.order for g in entry.graphs if g.role == role), default=0)
        iri = conn.holon_graph(entry.holon, role, ordinal)
        if iri in snap.owner:
            raise CatalogError("graph_exists", f"{iri} is already catalogued", status=409)
        triples = _graph_triples(entry.holon, role, iri, ordinal)
        await client.update(
            conn, f"{_PREFIXES}INSERT DATA {{ GRAPH <{conn.catalog_graph}> {{\n{triples}}} }}"
        )
        invalidate(conn)
    return iri


async def retire_graph(client: FusekiClient, conn: Conn, graph: str) -> None:
    """Mark a catalogued graph retired. It stays owned (so nobody else can claim
    its IRI) but drops out of every read scope. A holon's last active scene
    graph cannot be retired."""
    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        holon = snap.owner.get(graph)
        if holon is None:
            raise CatalogError("not_catalogued", f"{graph!r} is not a catalogued graph", status=404)
        entry = snap.entries[holon]
        remaining = [g for g in entry.graphs if g.role == "scene" and g.status == ACTIVE and g.iri != graph]
        if not remaining and any(g.iri == graph and g.role == "scene" for g in entry.graphs):
            raise CatalogError(
                "scene_required", "a catalogued holon needs at least one active scene graph"
            )
        g = _iri(graph)
        await client.update(
            conn,
            f"{_PREFIXES}"
            f"DELETE {{ GRAPH <{conn.catalog_graph}> {{ {g} <{GRAPH_STATUS}> ?old }} }}\n"
            f"INSERT {{ GRAPH <{conn.catalog_graph}> {{ {g} <{GRAPH_STATUS}> \"{RETIRED}\" }} }}\n"
            f"WHERE {{ OPTIONAL {{ GRAPH <{conn.catalog_graph}> {{ {g} <{GRAPH_STATUS}> ?old }} }} }}",
        )
        invalidate(conn)


async def set_read_access(
    client: FusekiClient, conn: Conn, holon: str, *, restricted: bool
) -> HolonGraphs:
    """Make a catalogued holon read-gated (``restricted=True``) or open again.

    A restricted holon's graphs may be read only by an administrator, a holder of
    ``holon:grantsRead`` on the holon, or the holder of a read delegation naming the
    graph (see ``acl.holon_read_gate``). Idempotent."""
    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        entry = await _require_entry(snap, holon)
        h = _iri(entry.holon)
        insert = (
            f"INSERT {{ GRAPH <{conn.catalog_graph}> {{ {h} <{READ_ACCESS}> <{READ_RESTRICTED}> }} }}\n"
            if restricted
            else ""
        )
        await client.update(
            conn,
            f"{_PREFIXES}"
            f"DELETE {{ GRAPH <{conn.catalog_graph}> {{ {h} <{READ_ACCESS}> ?old }} }}\n"
            f"{insert}"
            f"WHERE {{ OPTIONAL {{ GRAPH <{conn.catalog_graph}> {{ {h} <{READ_ACCESS}> ?old }} }} }}",
        )
        invalidate(conn)
        snap = await snapshot(client, conn, refresh=True)
    return snap.entries[entry.holon]


def _reaches(snap: CatalogSnapshot, start: str, target: str) -> bool:
    """Whether ``start`` reaches ``target`` by following references to the holons
    that own the referenced graphs."""
    seen: set[str] = set()
    stack = [start]
    while stack:
        current = stack.pop()
        if current == target:
            return True
        if current in seen:
            continue
        seen.add(current)
        entry = snap.entries.get(current)
        if entry is None:
            continue
        for ref in entry.references:
            owner = snap.owner.get(ref.graph)
            if owner is not None:
                stack.append(owner)
    return False


async def add_reference(
    client: FusekiClient,
    conn: Conn,
    holon: str,
    graph: str,
    role: str,
    *,
    order: int | None = None,
) -> Reference:
    """Let ``holon`` see ``graph`` as ``role`` without owning it.

    Refused if the graph is the holon's own, if the same (graph, role) is
    already referenced, or if the reference would make the holon (transitively)
    depend on itself. Inheritance is always an explicit edge, never an implicit
    walk up ``isPartOf``.
    """
    if role not in REFERENCE_ROLES:
        raise CatalogError(
            "bad_role", f"unknown reference role {role!r}; expected from {list(REFERENCE_ROLES)}"
        )
    _iri(graph)
    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        entry = await _require_entry(snap, holon)
        owner = snap.owner.get(graph)
        if owner == entry.holon:
            raise CatalogError("own_graph", "a holon does not reference its own graph")
        if any(r.graph == graph and r.role == role for r in entry.references):
            raise CatalogError("duplicate_reference", "that reference already exists", status=409)
        if owner is not None and _reaches(snap, owner, entry.holon):
            raise CatalogError(
                "reference_cycle", f"referencing {graph} would make {entry.holon} depend on itself"
            )
        position = order if order is not None else 1 + max((r.order for r in entry.references), default=0)
        if isinstance(position, bool) or not isinstance(position, int) or position < 1:
            raise CatalogError("bad_order", "order must be a positive integer")
        suffix = 1 + max(
            (
                int(r.iri.rsplit(":", 1)[-1])
                for r in entry.references
                if r.iri and r.iri.rsplit(":", 1)[-1].isdigit()
            ),
            default=0,
        )
        node = f"{entry.holon}:ref:{suffix}"
        await client.update(
            conn,
            f"{_PREFIXES}INSERT DATA {{ GRAPH <{conn.catalog_graph}> {{\n"
            f"  <{entry.holon}> <{REFERENCES}> <{node}> .\n"
            f"  <{node}> a <{GRAPH_REFERENCE}> ;\n"
            f"      <{REFERENCED_GRAPH}> <{graph}> ;\n"
            f"      <{INHERITED_ROLE}> {_literal(role)} ;\n"
            f"      <{REFERENCE_ORDER}> {position} .\n"
            f"}} }}",
        )
        invalidate(conn)
    return Reference(graph=graph, role=role, order=position, iri=node)


async def remove_reference(client: FusekiClient, conn: Conn, holon: str, node: str) -> None:
    """Delete one reference edge from a catalogued holon."""
    async with write_lock.for_conn(conn):
        snap = await snapshot(client, conn, refresh=True)
        entry = await _require_entry(snap, holon)
        if not any(r.iri == node for r in entry.references):
            raise CatalogError("no_such_reference", f"{node!r} is not a reference of {entry.holon}", 404)
        n = _iri(node)
        await client.update(
            conn,
            f"{_PREFIXES}DELETE WHERE {{ GRAPH <{conn.catalog_graph}> {{\n"
            f"  <{entry.holon}> <{REFERENCES}> {n} .\n"
            f"  {n} ?p ?o .\n"
            f"}} }}",
        )
        invalidate(conn)
