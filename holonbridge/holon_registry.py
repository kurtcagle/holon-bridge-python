"""Per-holon registries: which graphs a holon's registry is read from.

A registry (named queries today; rules, triggers, portals and pipelines in
the next phases) used to live in one dataset-wide graph. A catalogued holon
can now own registry graphs of its own, so a registry read *for a holon* is
the union of several graphs, highest precedence first:

1. the holon's own active graphs for the registry's role, in declared order;
2. graphs it references as that role (explicit inheritance), in declared order;
3. the dataset-level registry graph (the implicit root's), last.

An id found in more than one graph resolves to the first, and the shadowed
definition is reported as a warning rather than dropped silently -- the same
rule the loaders already apply to a duplicate id inside one graph.

A request that names no holon never comes through here, so it reads exactly
the dataset graph it always did.

This module holds no registry-specific logic: it answers "which graphs", and
each registry's loader answers "what is in one". Reads are gated by
``acl.holon_read_gate`` over every source graph, so a restricted holon's
registry (or one it references) is not listed to a caller who may not read it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

from . import holon_catalog as hc
from .conn import Conn
from .fuseki import FusekiClient

OWN: Final = "own"
REFERENCED: Final = "referenced"
DATASET: Final = "dataset"


@dataclass(frozen=True)
class RegistrySource:
    """One graph a holon's registry is read from, and why it is in the list."""

    graph: str
    origin: str  # OWN, REFERENCED or DATASET


@dataclass(frozen=True)
class RegistryView:
    """A holon's registry sources for one role."""

    holon: hc.HolonGraphs
    role: str
    sources: tuple[RegistrySource, ...]

    @property
    def graphs(self) -> tuple[str, ...]:
        return tuple(s.graph for s in self.sources)

    @property
    def own_graphs(self) -> tuple[str, ...]:
        return tuple(s.graph for s in self.sources if s.origin == OWN)

    def fingerprint(self) -> str:
        """Stable short digest of the source list, so a cache entry is only reused
        while the holon still reads from the same graphs in the same order."""
        digest = hashlib.sha1("\n".join(self.graphs).encode("utf-8")).hexdigest()
        return digest[:10]

    def cache_kind(self, kind: str) -> str:
        return f"{kind}@{self.holon.holon}@{self.fingerprint()}"


async def registry_view(
    client: FusekiClient,
    conn: Conn,
    holon: str,
    role: str,
    *,
    dataset_graph: str | None = None,
) -> RegistryView | None:
    """The registry sources for ``holon`` (IRI or slug) and ``role``, or ``None``
    when no catalogued holon has that name (the caller answers 404).

    ``dataset_graph`` is the dataset-level registry that comes last. It defaults to
    the one the role maps to for the implicit root; rules pass ``named-rules``,
    since a holon's rules and triggers share the ``reactor`` role but the dataset
    keeps them in two graphs."""
    entry = await hc.resolve(client, conn, holon)
    if entry is None:
        return None
    sources: list[RegistrySource] = []
    for scoped in entry.read_scope(role):
        sources.append(RegistrySource(scoped.iri, OWN if scoped.source == "own" else REFERENCED))
    dataset_graph = dataset_graph or conn.graph(hc.LEGACY_ROLE[role])
    if all(s.graph != dataset_graph for s in sources):
        sources.append(RegistrySource(dataset_graph, DATASET))
    return RegistryView(holon=entry, role=role, sources=tuple(sources))
