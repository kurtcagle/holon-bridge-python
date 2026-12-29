"""Persistent working stores: a private, on-disk RDF store beside Fuseki.

An administrator copies graphs out of Fuseki into a store of their own, changes them freely,
and pushes the changes back. Fuseki stays the authority; a working copy is a view of it with
proposed changes, and can be thrown away at any time. This module is the local half: files,
pyoxigraph, and the arithmetic of what changed. It never talks to Fuseki and makes no access
decision. ``routes/working.py`` does both.

**One store per owner.** An owner is a verified external identity plus an instance name (which
MCP server the call came through). Not a Person IRI: the same person has a different one in
every dataset, and a working store may hold graphs from several datasets.

**Layout**, under ``WORKING_STORE_DIR``, one directory per owner::

    {login}-{digest}/store/            the pyoxigraph store
    {login}-{digest}/base/{id}.nt.gz   each copied graph exactly as it was copied
    {login}-{digest}/copies.json       where each copy came from, and usage counts

The base files and ``copies.json`` live outside the RDF store so that no query can read them
and no update can alter them.

**Why the base is kept, and not just a version number.** Fuseki has no graph version to
compare, so "has the original moved?" is answered by comparing it with the base. The base also
keeps each literal as the *source* wrote it. Oxigraph stores numbers, booleans and dates by
value, so ``"1.50"^^xsd:decimal`` comes back as ``"1.5"``. Diffing the store against the raw
source would report changes nobody made, and pushing the whole graph back would rewrite them.
:meth:`WorkingStore.changes` compares by stored form and reports a removal in the source's own
form, so an untouched triple is never sent.

**Blank nodes** keep the labels they were copied with, so they compare exactly here. They cannot
be named in ``DELETE DATA``, so a change that touches an existing one cannot be pushed;
:attr:`Changes.blocked` lists those.

**No egress.** Oxigraph runs ``SERVICE`` and ``LOAD`` itself, from inside the bridge process,
where the cloud metadata service and Fuseki's admin API are in reach. :func:`refuse_egress`
turns both away before the text gets to Oxigraph. When it cannot tell, it refuses.

**Threads.** pyoxigraph calls block, so they run in a small pool of their own: a slow query can
use up this pool but not the one the rest of the bridge uses. A query cannot be cancelled once
it has started, only abandoned, which is one reason the route admits administrators only.

**The size of a store** is needed on every update, for the limit and for the answer, and Oxigraph
finds it by scanning everything. So it is counted once after the store opens and then kept up to
date. It is always exact, never an estimate: where the effect of an operation on it cannot be
worked out beforehand (:func:`data_quads` says when it can), it is forgotten and counted again.

**Timings.** Each call logs how long it waited and how long it worked, with sizes. The line never
holds SPARQL, graph names, triples or whose store it was.
"""

from __future__ import annotations

import asyncio
import gc
import gzip
import hashlib
import json
import logging
import os
import re
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, TypeVar

if TYPE_CHECKING:  # pragma: no cover
    import pyoxigraph as ox

log = logging.getLogger(__name__)
T = TypeVar("T")

DEFAULT_INSTANCE: Final = "default"
_INSTANCE = re.compile(r"[A-Za-z0-9._-]{1,64}\Z")
_META_VERSION: Final = 1
_LOCK_WAIT: Final = 10.0  # seconds a call waits for the owner's previous one
_WORKERS: Final = 4
#: A push holds its store still for at most this long. It is normally released at once; this
#: covers a request cancelled at the one moment nothing is left to release it.
_PUSH_HOLD: Final = 900.0
_COUNTERS: Final = ("copied", "pushed", "discarded", "discardedWithChanges")


class WorkingStoreError(Exception):
    """A refusal. ``code`` is machine-readable; ``status`` is the HTTP status to answer with."""

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra

    def detail(self) -> dict[str, Any]:
        return {"error": self.code, "message": self.message, **self.extra}


def _ox():
    """pyoxigraph, imported on first use: it is an optional extra (``.[working]``)."""
    try:
        import pyoxigraph
    except ImportError as exc:
        raise WorkingStoreError(
            503,
            "working_store_unavailable",
            'the working store needs pyoxigraph: pip install -e ".[working]"',
        ) from exc
    return pyoxigraph


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- who owns a store ------------------------------------------------------------------------


@dataclass(frozen=True)
class Owner:
    """A verified external identity and the MCP instance it came through.

    The instance is chosen by the caller and that is safe: it only picks between one person's
    own stores, never someone else's."""

    external_id: str
    external_id_type: str
    instance: str = DEFAULT_INSTANCE

    def __post_init__(self) -> None:
        if not _INSTANCE.match(self.instance):
            raise WorkingStoreError(
                400,
                "bad_instance",
                "an instance name is 1-64 letters, digits, dots, hyphens or underscores",
            )

    @property
    def directory(self) -> str:
        """A readable prefix for the operator, and a digest that keeps two owners apart even
        when their readable parts collide."""
        digest = hashlib.sha256(
            json.dumps([self.external_id_type, self.external_id, self.instance]).encode()
        ).hexdigest()[:32]
        readable = re.sub(r"[^A-Za-z0-9-]", "_", self.external_id)[:40]
        return f"{readable}-{digest}"


# --- refusing network access -----------------------------------------------------------------

# Tokens that can hold any text. The order is the grammar's: a long string before a short one.
_TOKEN = re.compile(
    r"""(?P<comment>\#[^\r\n]*)
      | (?P<string>\"{3}[^"\\]*(?:(?:\\.|"(?!""))[^"\\]*)*\"{3}
                 | '{3}[^'\\]*(?:(?:\\.|'(?!''))[^'\\]*)*'{3}
                 | "[^"\\\r\n]*(?:\\.[^"\\\r\n]*)*"
                 | '[^'\\\r\n]*(?:\\.[^'\\\r\n]*)*')
      | (?P<escape>\\.)                          # in a local name: ex:it\\'s
      | (?P<triple><<\()
      | (?P<iri><[^\x00-\x20<>"{}|^`]*>)
      | (?P<open>[(\[{])
      | (?P<close>[)\]}])""",
    re.VERBOSE | re.DOTALL,
)
# What stands in for a token in an outline. Outside strings and IRIs, none is legal SPARQL.
_IRI, _STRING, _NAME, _BLOCK = "\x01", "\x02", "\x03", "\x04"
_BLANK: Final = {"comment": " ", "string": _STRING, "escape": _NAME, "iri": _IRI}
_NAMES = re.compile(rf"[?$]\w+|[\w-]*:[\w%:{_NAME}-]*")
#: ``<`` in brackets may be less-than. What follows is then an expression, and it matters where
#: that ends if it could close the brackets, open a string or start a comment. Never true of
#: ``<scheme://``, which no expression can start with.
_MAYBE_LESS_THAN = re.compile(r"<(?![A-Za-z][A-Za-z0-9+.-]*://)[^)'#]*[)'#]")
#: Where a word cannot be a keyword. Not the part of a name before its colon: Oxigraph reads
#: ``SERVICE:a`` and ``SERVICEex:a`` as the keyword and an address.
_NOT_KEYWORD = re.compile(rf"[?$]\w+|:[\w%:{_NAME}-]*")


def _outline(sparql: str) -> tuple[str, bool]:
    """The text with IRIs, strings, comments and escapes blanked out, and whether that is certain.

    What is left is keywords, names, numbers and punctuation, each where it was in the original.
    It is not certain when ``<...>`` could be an IRI or a less-than sign (``1<2)...>``): telling
    which would take a full parser, and Oxigraph's is not exposed."""
    kept: list[str] = []
    brackets: list[str] = []
    certain = True
    at = 0
    for token in _TOKEN.finditer(sparql):
        kind, text = token.lastgroup, token[0]
        kept.append(sparql[at : token.start()])
        at = token.end()
        kept.append(_BLANK[kind] * len(text) if kind in _BLANK else text)
        if kind in ("open", "triple"):
            brackets.append(text)
        elif kind == "close" and brackets:
            brackets.pop()
        elif kind == "iri" and brackets[-1:] == ["("] and _MAYBE_LESS_THAN.match(text):
            certain = False
    kept.append(sparql[at:])
    return "".join(kept), certain


def refuse_egress(sparql: str, *, update: bool = True) -> str:
    """Refuse SPARQL that would make Oxigraph fetch something (``SERVICE``, and ``LOAD`` in an
    update). Returns the outline, for :func:`data_quads`.

    Oxigraph has no switch for this, and it does not need a space after a keyword, so the words
    are looked for wherever one could begin, whatever they are glued to. In strings, IRIs,
    comments, variables and the local part of names they are harmless. A *prefix* that contains
    one is refused, because it cannot be told from the keyword. When the outline is not certain,
    the word is refused anywhere in the text."""
    words = re.compile(r"SERVICE|LOAD" if update else r"SERVICE", re.IGNORECASE)
    outline, certain = _outline(sparql)
    found = words.search(_NOT_KEYWORD.sub(" ", outline) if certain else sparql)
    if found:
        word = found[0].upper()
        raise WorkingStoreError(
            400,
            "no_network_access",
            f"{word} is not allowed in a working store: it would make the bridge fetch an "
            "address. Copy the graph in instead. "
            + (
                f"If {found[0]!r} is part of a prefix here, rename the prefix"
                if certain
                else f"If {found[0]!r} is only text here, put a space after each less-than sign, "
                "or move IRIs that hold a bracket, quote or # out of the brackets"
            ),
        )
    return outline


# --- what an update will do to the size of a store -------------------------------------------

_VERB = re.compile(r"INSERT|DELETE", re.IGNORECASE)
_DATA_ONLY = re.compile(
    rf"\s*(?:(?:PREFIX\s*{_NAME}+\s*{_IRI}+\s*|BASE\s*{_IRI}+\s*|VERSION\s*{_STRING}+\s*)*"
    rf"(?:INSERT|DELETE)\s+DATA\s*{_BLOCK}+\s*(?:;\s*|\Z))+",
    re.IGNORECASE,
)
_NESTING: Final = 8


def data_quads(sparql: str, outline: str) -> tuple[bool, ox.Store] | None:
    """The quads an update names, and whether it inserts them, if naming them is all it does.

    That is any number of ``INSERT DATA``, or any number of ``DELETE DATA``. Such an update
    changes the size of a store by how many of its quads are new, or present, which takes a
    lookup for each. ``None`` for anything else (a ``WHERE``, ``CLEAR``, ``MOVE``, the two verbs
    mixed) and for anything in doubt. The text has to match as a whole, so an operation that is
    not recognised cannot go unnoticed.

    Oxigraph reads the quads itself, by running the text on an empty store, so they are in the
    form it stores and two spellings of one number count once."""
    outline = _NAMES.sub(lambda m: _NAME * len(m[0]), outline)
    for _ in range(_NESTING):
        outline, more = re.subn(r"\{[^{}]*\}", lambda m: _BLOCK * len(m[0]), outline)
        if not more:
            break
    if not _DATA_ONLY.fullmatch(outline):
        return None
    verbs = list(_VERB.finditer(outline))
    inserts = verbs[0][0].upper() == "INSERT"
    if any((v[0].upper() == "INSERT") != inserts for v in verbs):
        return None
    if not inserts:
        for v in verbs:  # the outline keeps every position
            sparql = f"{sparql[: v.start()]}INSERT{sparql[v.end() :]}"
    named = _ox().Store()
    try:
        named.update(sparql)
    except (SyntaxError, ValueError, OSError, RuntimeError):
        return None  # the real run says what is wrong with it
    return inserts, named


# --- triples ---------------------------------------------------------------------------------


def parse_ntriples(data: str | bytes) -> dict[str, ox.Triple]:
    """N-Triples as ``{canonical text: triple}``, blank-node labels and lexical forms kept."""
    ox = _ox()
    raw = data.encode() if isinstance(data, str) else data
    try:
        parsed = [q.triple for q in ox.parse(raw, format=ox.RdfFormat.N_TRIPLES)]
    except SyntaxError as exc:
        raise WorkingStoreError(
            502, "unreadable_graph", f"the graph could not be read as N-Triples: {exc}"
        ) from exc
    return {str(t): t for t in parsed}


def to_ntriples(lines: Iterable[str]) -> str:
    return "".join(f"{line} .\n" for line in lines)


def blank_nodes(triple: ox.Triple) -> set[str]:
    """Labels of every blank node in a triple, including inside triple terms."""
    ox = _ox()
    out: set[str] = set()
    for term in (triple.subject, triple.object):
        if isinstance(term, ox.BlankNode):
            out.add(term.value)
        elif isinstance(term, ox.Triple):
            out |= blank_nodes(term)
    return out


def _literals(triple: ox.Triple) -> Iterable[ox.Literal]:
    ox = _ox()
    if isinstance(triple.object, ox.Literal):
        yield triple.object
    elif isinstance(triple.object, ox.Triple):
        yield from _literals(triple.object)


def _stored_forms(triples: Iterable[ox.Triple]) -> dict[ox.Literal, ox.Literal]:
    """How Oxigraph will write back each literal that it does not keep verbatim.

    Asked of Oxigraph itself, through an in-memory store, so this never drifts from what
    the installed version does."""
    ox = _ox()
    literals = list({lit for t in triples for lit in _literals(t)})
    probe = ox.Store()
    predicate = ox.NamedNode("urn:p")
    probe.bulk_extend(
        ox.Quad(ox.NamedNode(f"urn:n:{i}"), predicate, lit) for i, lit in enumerate(literals)
    )
    out = {}
    for quad in probe:
        original = literals[int(quad.subject.value.rsplit(":", 1)[1])]
        if quad.object != original:
            out[original] = quad.object
    return out


def _as_stored(triple: ox.Triple, forms: dict) -> ox.Triple:
    ox = _ox()
    obj = triple.object
    if isinstance(obj, ox.Triple):
        new = _as_stored(obj, forms)
    else:
        new = forms.get(obj, obj)
    return triple if new is obj else ox.Triple(triple.subject, triple.predicate, new)


def as_stored(triples: dict[str, ox.Triple]) -> dict[str, ox.Triple]:
    """The same graph with each literal in the form Oxigraph gives back, for comparing what a
    push meant to write with what Fuseki, which has normal forms of its own, now holds."""
    forms = _stored_forms(triples.values())
    return {str(t): t for t in (_as_stored(t, forms) for t in triples.values())}


def same_graph(left: dict[str, ox.Triple], right: dict[str, ox.Triple]) -> bool:
    """Whether two graphs are equal up to blank-node labels.

    Labels usually match (Jena writes stable ones), so the canonical form is worked out only
    when the graphs differ in nothing but triples that hold blank nodes."""
    if left.keys() == right.keys():
        return True
    if len(left) != len(right):
        return False
    only_left = [left[k] for k in left.keys() - right.keys()]
    only_right = [right[k] for k in right.keys() - left.keys()]
    if not all(blank_nodes(t) for t in (*only_left, *only_right)):
        return False
    ox = _ox()

    def canonical(triples: dict[str, ox.Triple]) -> set[str]:
        ds = ox.Dataset(
            ox.Quad(t.subject, t.predicate, t.object) for t in triples.values() if blank_nodes(t)
        )
        ds.canonicalize(ox.CanonicalizationAlgorithm.UNSTABLE)
        return {str(q) for q in ds}

    return canonical(left) == canonical(right)


def term_json(term: Any) -> dict[str, Any]:
    """One term in the SPARQL 1.2 JSON results format."""
    ox = _ox()
    if isinstance(term, ox.NamedNode):
        return {"type": "uri", "value": term.value}
    if isinstance(term, ox.BlankNode):
        return {"type": "bnode", "value": term.value}
    if isinstance(term, ox.Triple):
        return {
            "type": "triple",
            "value": {
                "subject": term_json(term.subject),
                "predicate": term_json(term.predicate),
                "object": term_json(term.object),
            },
        }
    out: dict[str, Any] = {"type": "literal", "value": term.value}
    if term.language:
        out["xml:lang"] = term.language
        direction = getattr(term, "direction", None)
        if direction is not None:
            out["its:dir"] = getattr(direction, "value", str(direction))
    elif term.datatype.value != "http://www.w3.org/2001/XMLSchema#string":
        out["datatype"] = term.datatype.value
    return out


@dataclass(frozen=True)
class Changes:
    """What a working copy proposes, in the form each side needs.

    ``added`` are triples in the store and not in the base. ``removed`` are base triples no
    longer in the store, as the *source* wrote them, so a ``DELETE DATA`` finds them. ``result``
    is the graph a push would leave behind."""

    graph: str
    added: dict[str, ox.Triple]
    removed: dict[str, ox.Triple]
    base: dict[str, ox.Triple]

    def __bool__(self) -> bool:
        return bool(self.added or self.removed)

    @property
    def result(self) -> dict[str, ox.Triple]:
        kept = {k: v for k, v in self.base.items() if k not in self.removed}
        return {**kept, **self.added}

    @property
    def blocked(self) -> list[str]:
        """Changes that touch a blank node the original already has. SPARQL has no way to name
        one, so they cannot be pushed as changes. New blank-node structures are fine."""
        existing = set().union(*(blank_nodes(t) for t in self.base.values()), set())
        out = [k for k, t in self.removed.items() if blank_nodes(t)]
        out += [k for k, t in self.added.items() if blank_nodes(t) & existing]
        return sorted(out)

    def summary(self, limit: int = 100) -> dict[str, Any]:
        blocked = self.blocked
        return {
            "graph": self.graph,
            "changed": bool(self),
            "added": len(self.added),
            "removed": len(self.removed),
            "addedTriples": sorted(self.added)[:limit],
            "removedTriples": sorted(self.removed)[:limit],
            "truncated": len(self.added) > limit or len(self.removed) > limit,
            "blockedByBlankNodes": blocked[:limit],
        }

    def update(self) -> str:
        """One SPARQL request, which Jena runs as one transaction."""
        parts = [
            f"{verb} DATA {{ GRAPH <{self.graph}> {{\n{to_ntriples(sorted(lines))}}} }}"
            for verb, lines in (("DELETE", self.removed), ("INSERT", self.added))
            if lines
        ]
        return " ;\n".join(parts)


# --- one owner's store -----------------------------------------------------------------------


@dataclass
class _Meta:
    copies: dict[str, dict[str, Any]] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_COUNTERS, 0))


class WorkingStore:
    """One owner's store. Every public method blocks, takes the store's lock, and is meant to be
    run through :meth:`WorkingStores.run`."""

    def __init__(self, directory: Path, owner: Owner, *, max_copy: int, max_total: int) -> None:
        self.directory = directory
        self.owner = owner
        self.max_copy, self.max_total = max_copy, max_total
        self.lock = threading.RLock()
        self.last_used = 0.0
        self._db: ox.Store | None = None
        self._meta: _Meta | None = None
        self._pushing: tuple[str, float] | None = None  # graph, and when the hold lapses
        self._size: int | None = None  # triples in the store; None until counted
        self.rows: int | None = None  # rows the last query returned, for the log

    # -- files --

    @property
    def is_open(self) -> bool:
        return self._db is not None

    def close(self) -> None:
        """Drop the handle; pyoxigraph releases the directory lock with the last reference."""
        self._db = self._size = None

    def exists(self) -> bool:
        return self.directory.is_dir()

    def _store(self) -> ox.Store:
        if self._db is None:
            ox = _ox()
            try:
                self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                (self.directory / "base").mkdir(exist_ok=True)
                try:
                    self._db = ox.Store(str(self.directory / "store"))
                except OSError:
                    gc.collect()  # a closed handle caught in a reference cycle still holds the lock
                    self._db = ox.Store(str(self.directory / "store"))
            except OSError as exc:
                raise WorkingStoreError(
                    503,
                    "working_store_unavailable",
                    "the working store could not be opened. It allows one process at a time, so "
                    f"another bridge may be using it ({exc})",
                ) from exc
        return self._db

    @property
    def known_size(self) -> int | None:
        """Triples in the store if that is known already. Never counts."""
        return self._size

    def _total(self) -> int:
        """Triples in the store. Exact; scans it only if the size is not known.

        Whatever changes the store sets ``_size`` to ``None`` first and to the new size once the
        change is in, so a failure in between leads to a fresh count and not a wrong one."""
        if self._size is None:
            self._size = len(self._store())
        return self._size

    def _graph_size(self, target: ox.NamedNode) -> int:
        found = self._store().query(f"SELECT (COUNT(*) AS ?n) {{ GRAPH {target} {{ ?s ?p ?o }} }}")
        return int(next(found)["n"].value)

    @property
    def _meta_path(self) -> Path:
        return self.directory / "copies.json"

    def _load_meta(self) -> _Meta:
        if self._meta is None:
            try:
                raw = json.loads(self._meta_path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raw = {}
            except (OSError, ValueError) as exc:
                # Guessing "no copies" would turn every copy into a private graph and lose
                # what it was copied from.
                raise WorkingStoreError(
                    503,
                    "working_store_damaged",
                    f"{self._meta_path.name} for this working store cannot be read ({exc})",
                ) from exc
            meta = _Meta(copies=dict(raw.get("copies", {})))
            meta.counts.update({k: int(v) for k, v in raw.get("counts", {}).items()})
            self._meta = meta
        return self._meta

    def _save_meta(self) -> None:
        meta = self._load_meta()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "version": _META_VERSION,
            "owner": {
                "externalId": self.owner.external_id,
                "externalIdType": self.owner.external_id_type,
                "instance": self.owner.instance,
            },
            "copies": meta.copies,
            "counts": meta.counts,
        }
        tmp = self._meta_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self._meta_path)

    def _base_path(self, name: str) -> Path:
        return self.directory / "base" / name

    # -- records --

    def _copy(self, graph: str) -> dict[str, Any]:
        record = self._load_meta().copies.get(graph)
        if record is None:
            raise WorkingStoreError(
                404, "not_checked_out", f"<{graph}> is not a working copy in this store"
            )
        if record["state"] != "ready":
            # The process stopped part-way through copying. Comparing now would report the
            # missing part as deletions, and a push would then make them real.
            raise WorkingStoreError(
                409,
                "copy_incomplete",
                f"copying <{graph}> was interrupted; check it out again",
            )
        return record

    def _not_pushing(self) -> None:
        if self._pushing is not None and time.monotonic() < self._pushing[1]:
            raise WorkingStoreError(
                409, "push_in_progress", f"a push of <{self._pushing[0]}> is in progress; try again"
            )

    def sources(self) -> dict[str, dict[str, str]]:
        """Where each copy came from: ``{graph: {"bank":…, "dataset":…}}``."""
        with self.lock:
            return {
                g: {"bank": r["bank"], "dataset": r["dataset"]}
                for g, r in self._load_meta().copies.items()
            }

    # -- operations --

    def check_out(
        self,
        graph: str,
        ntriples: str,
        *,
        bank: str,
        dataset: str,
        person: str,
        discard_changes: bool = False,
    ) -> dict[str, Any]:
        """Copy a graph in, or refresh an existing copy. An empty ``ntriples`` starts a new
        graph. Refuses to overwrite unpushed changes unless told to."""
        with self.lock:
            self._not_pushing()
            db, copies = self._store(), self._load_meta().copies
            existing = copies.get(graph)
            if existing and (existing["bank"], existing["dataset"]) != (bank, dataset):
                raise WorkingStoreError(
                    409,
                    "graph_name_taken",
                    f"this store already holds <{graph}> from dataset {existing['dataset']!r}; "
                    "discard that copy first",
                )
            if existing is None and db.contains_named_graph(_node(graph)):
                raise WorkingStoreError(
                    409,
                    "graph_name_taken",
                    f"this store already holds a private graph called <{graph}>; discard it first",
                )
            if existing and existing["state"] == "ready" and not discard_changes:
                changes = self._changes(graph)
                if changes:
                    raise WorkingStoreError(
                        409,
                        "unpushed_changes",
                        f"the copy of <{graph}> has changes that were never pushed "
                        f"({len(changes.added)} added, {len(changes.removed)} removed). Push them, "
                        "or pass discard_changes=true to replace the copy",
                    )
            record = self._load(graph, parse_ntriples(ntriples), bank, dataset, person)
            self._load_meta().counts["copied"] += 1
            self._save_meta()
            return {"graph": graph, **_public(record), "refreshed": existing is not None}

    def _load(
        self, graph: str, triples: dict[str, ox.Triple], bank: str, dataset: str, person: str
    ) -> dict[str, Any]:
        """Make ``triples`` both the working copy and its base."""
        ox, db, meta = _ox(), self._store(), self._load_meta()
        if len(triples) > self.max_copy:
            raise WorkingStoreError(
                413,
                "graph_too_large",
                f"<{graph}> has {len(triples)} triples; a working copy may hold {self.max_copy}",
            )
        old = meta.copies.get(graph)
        size = self._total()
        if size + len(triples) - (old or {}).get("triples", 0) > self.max_total:
            raise self._full()
        name = f"{uuid.uuid4().hex}.nt.gz"
        with gzip.open(self._base_path(name), "wt", encoding="utf-8", compresslevel=3) as fh:
            fh.write(to_ntriples(triples))
        record = {
            "bank": bank,
            "dataset": dataset,
            "base": name,
            "triples": len(triples),
            "copiedAt": _now(),
            "copiedBy": person,
            "state": "loading",
        }
        # "loading" is on disk before the store changes, so a crash in between is noticed.
        meta.copies[graph] = record
        self._save_meta()
        target = _node(graph)
        others = size - self._graph_size(target)
        self._size = None
        if old:
            db.clear_graph(target)
        db.add_graph(target)
        db.bulk_extend(
            ox.Quad(t.subject, t.predicate, t.object, target) for t in triples.values()
        )
        # Counted, not len(triples): two of them can share one stored form ("1" and "01").
        self._size = others + self._graph_size(target)
        record["state"] = "ready"
        self._save_meta()
        if old:
            self._base_path(old["base"]).unlink(missing_ok=True)
        return record

    def _full(self) -> WorkingStoreError:
        return WorkingStoreError(
            413,
            "working_store_full",
            f"a working store may hold {self.max_total} triples; discard what you no longer need",
        )

    def _changes(self, graph: str) -> Changes:
        ox = _ox()
        record = self._copy(graph)
        try:
            with gzip.open(self._base_path(record["base"]), "rb") as fh:
                base = parse_ntriples(fh.read())
        except OSError as exc:
            raise WorkingStoreError(
                503, "working_store_damaged", f"the record of <{graph}> cannot be read ({exc})"
            ) from exc
        forms = _stored_forms(base.values())
        # Two source triples can share one stored form ("1" and "01"), hence the list.
        stored: dict[str, list[str]] = {}
        for text, triple in base.items():
            stored.setdefault(str(_as_stored(triple, forms)), []).append(text)
        now = {
            str(q.triple): q.triple
            for q in self._store().quads_for_pattern(None, None, None, ox.NamedNode(graph))
        }
        return Changes(
            graph=graph,
            added={k: t for k, t in now.items() if k not in stored},
            removed={t: base[t] for k, texts in stored.items() if k not in now for t in texts},
            base=base,
        )

    def changes(self, graph: str) -> Changes:
        with self.lock:
            return self._changes(graph)

    def begin_push(self, graph: str) -> tuple[Changes, dict[str, Any]]:
        """The changes, and a hold on the store so they cannot move while they are pushed.
        Always pair with :meth:`end_push`."""
        with self.lock:
            self._not_pushing()
            record = self._copy(graph)
            changes = self._changes(graph)
            self._pushing = (graph, time.monotonic() + _PUSH_HOLD)
            return changes, dict(record)

    def finish_push(self, graph: str, ntriples: str, *, person: str) -> dict[str, Any]:
        """The push landed: the source as it stands now becomes the copy and its base."""
        with self.lock:
            if self._pushing is None or time.monotonic() >= self._pushing[1]:
                raise WorkingStoreError(409, "push_hold_lapsed", "the store may have changed since")
            record = self._copy(graph)
            fresh = self._load(
                graph, parse_ntriples(ntriples), record["bank"], record["dataset"], person
            )
            fresh["pushedAt"] = _now()
            self._load_meta().counts["pushed"] += 1
            self._save_meta()
            return _public(fresh)

    def end_push(self) -> None:
        with self.lock:
            self._pushing = None

    def discard(self, graph: str | None) -> dict[str, Any]:
        """Drop one graph (a copy or a private graph), or the whole store."""
        with self.lock:
            self._not_pushing()
            if graph is None:
                copies = len(self._load_meta().copies)
                if self.exists():
                    # The counts stay: they are how you see whether copies are mostly
                    # thrown away, which is the case for a separate scratch store.
                    # Records go last: a crash before that leaves records of missing graphs,
                    # which "loading" marks as unusable.
                    meta = self._load_meta()
                    for record in meta.copies.values():
                        record["state"] = "loading"
                    self._save_meta()
                    self._size = None
                    self._store().clear()
                    self._size = 0
                    meta.copies.clear()
                    meta.counts["discarded"] += copies
                    self._save_meta()
                    for base in (self.directory / "base").iterdir():
                        base.unlink()
                return {"discarded": "everything", "copies": copies}
            db, meta = self._store(), self._load_meta()
            record = meta.copies.get(graph)
            target = _node(graph)
            if record is None:
                if not db.contains_named_graph(target):
                    raise WorkingStoreError(404, "no_such_graph", f"no <{graph}> in this store")
                self._remove_graph(target)
                return {"discarded": graph, "private": True}
            lost = self._changes(graph) if record["state"] == "ready" else None
            # Graph first: a crash now leaves a record of a missing graph, and "loading"
            # stops that from ever being read as "delete everything".
            record["state"] = "loading"
            self._save_meta()
            self._remove_graph(target)
            del meta.copies[graph]
            meta.counts["discarded"] += 1
            meta.counts["discardedWithChanges"] += bool(lost)
            self._save_meta()
            self._base_path(record["base"]).unlink(missing_ok=True)
            return {
                "discarded": graph,
                "private": False,
                "changesLost": {
                    "added": len(lost.added) if lost else 0,
                    "removed": len(lost.removed) if lost else 0,
                },
            }

    def _remove_graph(self, target: ox.NamedNode) -> None:
        left = None if self._size is None else self._size - self._graph_size(target)
        self._size = None
        self._store().remove_graph(target)
        self._size = left

    def _visible(self, hidden: frozenset[str]) -> list[Any]:
        """Graphs a query may see. An incomplete copy is left out: half a graph gives
        wrong answers."""
        ready = {g for g, r in self._load_meta().copies.items() if r["state"] == "ready"}
        copies = self._load_meta().copies.keys()
        return [
            n
            for n in self._store().named_graphs()
            if n.value not in hidden and (n.value in ready or n.value not in copies)
        ]

    def query(self, sparql: str, *, hidden: frozenset[str], limit: int) -> dict[str, Any]:
        """Run a read query. With no ``GRAPH`` clause it reads every visible graph merged, so a
        query can join copies from different datasets. The dataset is always given explicitly,
        which overrides ``FROM`` in the text."""
        refuse_egress(sparql, update=False)
        ox = _ox()
        with self.lock:
            graphs = self._visible(hidden)
            try:
                result = self._store().query(
                    sparql, default_graph=[ox.DefaultGraph(), *graphs], named_graphs=graphs
                )
                if isinstance(result, ox.QueryBoolean):
                    return {"head": {}, "boolean": bool(result)}
                rows = list(islice(result, limit + 1))
            except (SyntaxError, ValueError, OSError, RuntimeError) as exc:
                raise WorkingStoreError(400, "query_failed", str(exc)) from exc
            truncated = len(rows) > limit
            rows = rows[:limit]
            self.rows = len(rows)
            if isinstance(result, ox.QueryTriples):
                turtle = ox.serialize(rows, format=ox.RdfFormat.TURTLE).decode()
                return {"turtle": turtle, "triples": len(rows), "truncated": truncated}
            names = [v.value for v in result.variables]
            bindings = [
                {n: term_json(row[n]) for n in names if row[n] is not None} for row in rows
            ]
            return {
                "head": {"vars": names},
                "results": {"bindings": bindings},
                "truncated": truncated,
            }

    def update(self, sparql: str, *, hidden: frozenset[str]) -> dict[str, Any]:
        """Run an update. Transactional: it applies whole or not at all.

        The limit is checked against the size before it runs, so one update can go past it."""
        outline = refuse_egress(sparql)
        with self.lock:
            self._not_pushing()
            if hidden:
                # A query can be confined to the visible graphs; an update cannot, and could
                # copy a graph you may no longer read into one you may.
                raise WorkingStoreError(
                    403,
                    "hidden_copies",
                    "this store holds copies from a dataset you no longer administer: "
                    f"{', '.join(sorted(hidden))}. Discard them before changing anything",
                )
            db = self._store()
            before = self._total()
            if before >= self.max_total:
                raise self._full()
            after = None
            data = data_quads(sparql, outline)
            if data:
                inserts, named = data
                present = sum(1 for quad in named if quad in db)
                after = before + len(named) - present if inserts else before - present
            self._size = None
            try:
                db.update(sparql)
            except (SyntaxError, ValueError, OSError, RuntimeError) as exc:
                if isinstance(exc, SyntaxError):
                    self._size = before  # it never started
                raise WorkingStoreError(400, "update_failed", str(exc)) from exc
            self._size = after
            return {"ok": True, "triples": self._total()}

    def describe(self, *, hidden: frozenset[str]) -> dict[str, Any]:
        """What is in the store. Does not create one."""
        with self.lock:
            meta = self._load_meta()
            out: dict[str, Any] = {
                "instance": self.owner.instance,
                "exists": self.exists(),
                "copies": [],
                "privateGraphs": [],
                "hidden": sorted(hidden),
                "counts": dict(meta.counts),
                "limits": {"copyTriples": self.max_copy, "storeTriples": self.max_total},
            }
            if not self.exists():
                return out
            ox, db = _ox(), self._store()
            sizes = {
                n.value: sum(1 for _ in db.quads_for_pattern(None, None, None, n))
                for n in db.named_graphs()
                if n.value not in hidden
            }
            for graph, record in sorted(meta.copies.items()):
                if graph not in hidden:
                    out["copies"].append(
                        {"graph": graph, **_public(record), "triplesNow": sizes.get(graph, 0)}
                    )
            out["privateGraphs"] = [
                {"graph": g, "triples": n} for g, n in sorted(sizes.items()) if g not in meta.copies
            ]
            loose = sum(1 for _ in db.quads_for_pattern(None, None, None, ox.DefaultGraph()))
            if loose:
                out["defaultGraphTriples"] = loose
            return out


def _release_frames(exc: BaseException | None) -> None:
    """Drop the local variables an exception's traceback keeps alive.

    pyoxigraph has no ``close()``: the directory is unlocked when the last reference goes. A
    refusal raised from a method with the store in a local variable would hold it for as long
    as the exception lives, and the store could not be reopened after being closed."""
    while exc is not None:
        traceback.clear_frames(exc.__traceback__)
        exc = exc.__cause__ or exc.__context__


def _node(graph: str) -> ox.NamedNode:
    try:
        return _ox().NamedNode(graph)
    except ValueError as exc:
        raise WorkingStoreError(400, "bad_iri", f"{graph!r} is not an IRI ({exc})") from exc


def _public(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k != "base"}


# --- all of them -----------------------------------------------------------------------------


def _log_call(
    op: str,
    result: str,
    submitted: float,
    started: float,
    locked: float,
    done: float | None = None,
    size: int | None = None,
    rows: int | None = None,
) -> None:
    """One line per call. ``pool_ms`` is the wait for a free worker, ``lock_ms`` the wait for an
    earlier call on the same store, ``work_ms`` the work itself. ``-`` is not known or not
    applicable; a store's size is unknown until something needs it."""

    def shown(value: Any) -> Any:
        return "-" if value is None else value

    log.info(
        "working-store op=%s result=%s pool_ms=%.1f lock_ms=%.1f work_ms=%.1f triples=%s rows=%s",
        op,
        result,
        (started - submitted) * 1000,
        (locked - started) * 1000,
        ((done or locked) - locked) * 1000,
        shown(size),
        shown(rows),
    )


class WorkingStores:
    """Every owner's store in this process. One instance, on ``app.state.working``.

    An open store costs a few megabytes and about 18 file descriptors, so only ``max_open``
    are kept open; the least recently used is closed and reopens on its next call."""

    def __init__(
        self,
        root: Path | None,
        *,
        max_open: int = 16,
        max_copy: int = 200_000,
        max_total: int = 1_000_000,
    ) -> None:
        self._root = root
        self._limits = {"max_copy": max_copy, "max_total": max_total}
        self._max_open = max(1, max_open)
        self._stores: dict[str, WorkingStore] = {}
        self._guard = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None

    def _get(self, owner: Owner) -> WorkingStore:
        if self._root is None:
            raise WorkingStoreError(
                503,
                "working_store_off",
                "working stores are off: set WORKING_STORE_DIR to a directory on the bridge's host",
            )
        _ox()  # say "not installed" before touching the disk
        with self._guard:
            store = self._stores.get(owner.directory)
            if store is None:
                store = WorkingStore(self._root / owner.directory, owner, **self._limits)
                self._stores[owner.directory] = store
            return store

    def _call(
        self, store: WorkingStore, fn: Callable[[WorkingStore], T], op: str, submitted: float
    ) -> T:
        started = time.monotonic()
        if not store.lock.acquire(timeout=_LOCK_WAIT):
            _log_call(op, "working_store_busy", submitted, started, locked=time.monotonic())
            raise WorkingStoreError(
                409, "working_store_busy", "an earlier call on this working store is still running"
            )
        locked, result, store.rows = time.monotonic(), "ok", None
        try:
            store.last_used = locked
            return fn(store)
        except BaseException as exc:
            result = exc.code if isinstance(exc, WorkingStoreError) else type(exc).__name__
            _release_frames(exc)
            raise
        finally:
            done, size, rows = time.monotonic(), store.known_size, store.rows
            store.lock.release()
            _log_call(op, result, submitted, started, locked, done, size, rows)
            self._close_idle(keep=store)

    def _close_idle(self, *, keep: WorkingStore) -> None:
        with self._guard:
            is_open = sorted((s for s in self._stores.values() if s.is_open), key=lambda s: s.last_used)
        for store in is_open[: max(0, len(is_open) - self._max_open)]:
            if store is not keep and store.lock.acquire(blocking=False):
                try:
                    store.close()
                finally:
                    store.lock.release()

    async def run(
        self,
        owner: Owner,
        fn: Callable[[WorkingStore], T],
        *,
        op: str = "call",
        timeout: float | None = None,
    ) -> T:
        """Run ``fn`` on the owner's store in the pool. ``op`` names it in the log.

        The work is shielded: a caller who gives up, or a ``timeout``, stops the waiting and not
        the work, which holds the store's lock until it is done."""
        store = self._get(owner)
        if self._pool is None:
            self._pool = ThreadPoolExecutor(_WORKERS, thread_name_prefix="working-store")
        future = asyncio.get_running_loop().run_in_executor(
            self._pool, self._call, store, fn, op, time.monotonic()
        )
        future.add_done_callback(lambda f: f.cancelled() or f.exception())
        try:
            return await asyncio.wait_for(asyncio.shield(future), timeout)
        except asyncio.TimeoutError as exc:
            raise WorkingStoreError(
                504,
                "query_timeout",
                f"no answer after {timeout:g}s. The query cannot be cancelled, so this store "
                "stays busy until it finishes",
            ) from exc

    async def aclose(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None
        for store in self._stores.values():
            if store.lock.acquire(blocking=False):
                try:
                    store.close()
                finally:
                    store.lock.release()
