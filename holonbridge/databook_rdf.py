"""DataBook <-> RDF: parse a DataBook into ordered segments, store them as RDF,
and serialise them back.

``holonbridge.databook.DataBook`` reads a DataBook for ingestion: it lifts the
fenced blocks out, joins the prose into one string and forgets where anything
was. That is right for "find the Turtle and write it", and wrong for anything
that wants the document back. This module keeps the whole document, in order.

The model
---------
A DataBook is a frontmatter header followed by a sequence of **segments**, each
either prose (Markdown) or a fenced block (any language: Turtle, SPARQL, Python,
JSON, ...). The sequence is the document, so it is the one thing that must stay
ordered, and RDF has an ordered structure for exactly that: ``rdf:List``.

    <doc> a dbk:DataBook ;
        dbk:frontmatter "..."^^lang:yaml ;
        dbk:sequence ( <doc#p-3f9a...> <doc#intro-query> <doc#p-77c1...> ) .

    <doc#p-3f9a...> a dbk:Prose ; dbk:inDocument <doc> ;
        dbk:text "## Overview\\n..."^^lang:markdown .

    <doc#intro-query> a dbk:Block ; dbk:inDocument <doc> ;
        dbk:blockId "intro-query" ; dbk:info "sparql" ;
        dbk:directive <doc#intro-query/directive/mode> ;
        dbk:source "SELECT ..."^^lang:sparql .

What is deliberately *not* stored
---------------------------------
- **Positions.** An integer ``position`` is a second source of truth that has
  to be renumbered on every insert. Order is the list; ask for an index with
  ``SEQUENCE_QUERY`` (a property path), not a stored number.
- **Section nesting.** It follows from heading levels in the prose and is
  derived when wanted.
- **A second live copy of Turtle.** A Turtle block's ``dbk:source`` literal is
  the truth. ``parse_payloads=True`` additionally yields the parsed triples in
  a named graph per block, linked by ``dbk:graph``; that graph is derived,
  rebuildable, and ignored when serialising back.

Identity
--------
A block with a ``databook:id`` gets the IRI ``<doc>#<id>`` and keeps it across
edits. Anything else is named by its content: ``<doc>#p-<hash>`` for prose,
``<doc>#b-<hash>`` for an anonymous block, with ``-2``, ``-3`` for exact repeats.
Never by position, so inserting a paragraph does not rename the rest.

Round trip
----------
**Canonical, not byte-exact.** ``render(parse(x))`` is a normal form, and
``render(parse(render(parse(x)))) == render(parse(x))`` holds always. The
normal form is:

- line endings are LF and a leading BOM is dropped;
- one blank line between segments, none at the start or end of a prose segment;
- a block's header comments are ``databook:id`` first, then the other
  ``databook:`` keys in key order, then other ``prefix:key`` comments in key
  order, then one directive line (``mode`` first, then key order);
- fences are backticks, long enough to hold the source (tilde fences are kept
  only when the info string itself contains a backtick);
- comments in the header zone that are neither ``prefix:key: value`` nor
  ``key=value`` stay in the prose before the block.

A document already in this form comes back byte for byte. Everything a processor
acts on (every block's source, id, info string, meta and directives, and every
prose paragraph) comes back unchanged regardless of form.

The vocabulary namespaces below are provisional; they are constants in one
place so aligning them with the DataBook specification is a one-line change.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Iterable
from urllib.parse import quote

import yaml
from rdflib import RDF, BNode, Dataset, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import DCTERMS, OWL, XSD

DBK_NS = "https://w3id.org/databook/doc#"
LANG_NS = "https://w3id.org/databook/lang#"

DBK = Namespace(DBK_NS)
LANG = Namespace(LANG_NS)

DATABOOK = DBK.DataBook
PROSE = DBK.Prose
BLOCK = DBK.Block
META = DBK.Meta
DIRECTIVE = DBK.Directive

#: Fence languages that ``parse_payloads`` turns into a derived graph. Turtle 1.2
#: payloads that rdflib cannot read are skipped with a warning, not an error.
PAYLOAD_LANGS = ("turtle", "turtle12", "ttl")


class DataBookParseError(ValueError):
    """The text is not a DataBook this module can read."""


class DataBookRdfError(ValueError):
    """The RDF does not describe a well-formed DataBook."""


# --- the parsed document ---------------------------------------------------------


@dataclass
class ProseSegment:
    text: str

    def render(self) -> str:
        return self.text


@dataclass
class BlockSegment:
    info: str
    source: str
    id: str | None = None
    #: ``databook:`` keys are bare (``label``); any other prefix keeps ``prefix:key``.
    meta: dict[str, str] = field(default_factory=dict)
    directives: dict[str, str] = field(default_factory=dict)

    @property
    def lang(self) -> str:
        """The first word of the info string: the language the block is in."""
        return self.info.split(None, 1)[0] if self.info.strip() else ""

    def header_lines(self) -> list[str]:
        lines: list[str] = []
        if self.id:
            lines.append(f"<!-- databook:id: {self.id} -->")
        for key in sorted(self.meta, key=lambda k: (":" in k, k)):
            name = key if ":" in key else f"databook:{key}"
            lines.append(f"<!-- {name}: {self.meta[key]} -->")
        if self.directives:
            keys = sorted(self.directives, key=lambda k: (k != "mode", k))
            lines.append("<!-- " + " ".join(f"{k}={self.directives[k]}" for k in keys) + " -->")
        return lines

    def render(self) -> str:
        char = "~" if "`" in self.info else "`"
        longest = max((len(m) for m in re.findall(re.escape(char) + "+", self.source)), default=0)
        fence = char * max(3, longest + 1)
        body = self.source.split("\n") if self.source != "" else []
        return "\n".join([*self.header_lines(), f"{fence}{self.info}", *body, fence])


Segment = ProseSegment | BlockSegment


@dataclass
class ParsedDataBook:
    #: The YAML between the ``---`` lines, verbatim. ``None`` when there is none.
    frontmatter_raw: str | None = None
    segments: list[Segment] = field(default_factory=list)

    @property
    def frontmatter(self) -> dict:
        if not self.frontmatter_raw or not self.frontmatter_raw.strip():
            return {}
        try:
            loaded = yaml.safe_load(self.frontmatter_raw)
        except yaml.YAMLError as exc:
            raise DataBookParseError(f"frontmatter is not valid YAML: {exc}") from exc
        return loaded if isinstance(loaded, dict) else {}

    @property
    def blocks(self) -> list[BlockSegment]:
        return [s for s in self.segments if isinstance(s, BlockSegment)]

    def render(self) -> str:
        parts: list[str] = []
        if self.frontmatter_raw is not None:
            raw = self.frontmatter_raw
            parts.append(f"---\n{raw}\n---" if raw != "" else "---\n---")
        parts.extend(segment.render() for segment in self.segments)
        return "\n\n".join(parts) + "\n"


# --- parsing ---------------------------------------------------------------------

_FRONTMATTER = re.compile(r"\A---[ \t]*\n(?:(.*?)\n)?---[ \t]*(?:\n|\Z)", re.DOTALL)
_FENCE_OPEN = re.compile(r"^(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_META = re.compile(r"^<!--\s*(?P<prefix>[\w-]+):(?P<key>[\w.-]+):\s*(?P<value>.+?)\s*-->\s*$")
_DIRECTIVE = re.compile(r"^<!--\s*(?P<pairs>(?:[\w-]+=\S+\s*)+)-->\s*$")


def _header_line(line: str) -> tuple[str, str, str] | tuple[str, dict[str, str]] | None:
    stripped = line.strip()
    meta = _META.match(stripped)
    if meta:
        prefix, key = meta["prefix"], meta["key"]
        return ("meta", key if prefix == "databook" else f"{prefix}:{key}", meta["value"])
    directive = _DIRECTIVE.match(stripped)
    if directive:
        pairs = dict(tok.split("=", 1) for tok in directive["pairs"].split() if "=" in tok)
        return ("directive", pairs)
    return None


def _flush_prose(lines: list[str], out: list[Segment]) -> None:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    if start < end:
        out.append(ProseSegment("\n".join(lines[start:end])))
    lines.clear()


def parse(text: str) -> ParsedDataBook:
    """Read a DataBook into frontmatter plus an ordered list of segments.

    Only a fence that starts in column 0 opens a block; an indented one is
    prose. A fence that is never closed is an error, because swallowing the rest
    of the document into one block would hide the mistake.
    """
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")

    frontmatter: str | None = None
    match = _FRONTMATTER.match(text)
    if match:
        frontmatter = match.group(1) or ""
        text = text[match.end() :]

    lines = text.split("\n")
    segments: list[Segment] = []
    prose: list[str] = []
    seen_ids: set[str] = set()
    i = 0
    while i < len(lines):
        opening = _FENCE_OPEN.match(lines[i])
        if not opening or (opening["fence"][0] == "`" and "`" in opening["info"]):
            prose.append(lines[i])
            i += 1
            continue

        # The header zone: comment lines directly above the fence that mean
        # something. Walk up until one does not; what is left stays prose.
        meta: dict[str, str] = {}
        directives: dict[str, str] = {}
        block_id: str | None = None
        header: list[tuple] = []
        while prose:
            parsed = _header_line(prose[-1])
            if parsed is None:
                break
            header.append(parsed)
            prose.pop()
        for entry in reversed(header):
            if entry[0] == "meta":
                _, key, value = entry
                if key == "id":
                    block_id = value
                else:
                    meta[key] = value
            else:
                directives.update(entry[1])
        _flush_prose(prose, segments)

        fence = opening["fence"]
        closing = re.compile(rf"^{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$")
        start = i + 1
        end = start
        while end < len(lines) and not closing.match(lines[end]):
            end += 1
        if end >= len(lines):
            raise DataBookParseError(f"unterminated code fence opened on line {start}")
        if block_id is not None:
            if block_id in seen_ids:
                raise DataBookParseError(f"duplicate databook:id {block_id!r}")
            seen_ids.add(block_id)
        segments.append(
            BlockSegment(
                info=opening["info"].strip(),
                source="\n".join(lines[start:end]),
                id=block_id,
                meta=meta,
                directives=directives,
            )
        )
        i = end + 1

    _flush_prose(prose, segments)
    book = ParsedDataBook(frontmatter_raw=frontmatter, segments=segments)
    book.frontmatter  # surface bad YAML at parse time, not at first use
    return book


# --- to RDF ----------------------------------------------------------------------


def _short_hash(*parts: str) -> str:
    digest = hashlib.sha1("\x00".join(parts).encode("utf-8")).hexdigest()
    return digest[:10]


def _frag(value: str) -> str:
    return quote(value, safe="-._~:")


def _lang_datatype(lang: str) -> URIRef:
    return LANG[_frag(lang.lower()) if lang else "text"]


def default_doc_iri(book: ParsedDataBook, text: str | None = None) -> str:
    """The frontmatter ``id`` when it is an absolute IRI, else a content hash."""
    value = book.frontmatter.get("id")
    if isinstance(value, str) and re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:\S+$", value):
        return value.split("#", 1)[0]
    return f"urn:databook:{_short_hash(text if text is not None else book.render())}"


@dataclass
class DataBookRdf:
    doc_iri: str
    graph: Graph
    #: block IRI -> the graph parsed from its source (only with ``parse_payloads``).
    payloads: dict[str, Graph] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def serialise(self) -> tuple[str, str]:
        """``(text, format)``: Turtle, or TriG when payload graphs are present."""
        if not self.payloads:
            return self.graph.serialize(format="turtle"), "turtle"
        dataset = Dataset()
        for prefix, ns in self.graph.namespaces():
            dataset.bind(prefix, ns)
        for triple in self.graph:
            dataset.add(triple)
        for iri, payload in self.payloads.items():
            target = dataset.graph(URIRef(iri))
            for triple in payload:
                target.add(triple)
        return dataset.serialize(format="trig"), "trig"


def segment_iris(book: ParsedDataBook, doc_iri: str) -> list[URIRef]:
    """The IRI of every segment, in order. See the module docstring for the rules."""
    base = doc_iri.split("#", 1)[0]
    seen: dict[str, int] = {}
    iris: list[URIRef] = []
    for segment in book.segments:
        if isinstance(segment, BlockSegment) and segment.id:
            frag = _frag(segment.id)
        elif isinstance(segment, BlockSegment):
            frag = f"b-{_short_hash(segment.info, segment.source)}"
        else:
            frag = f"p-{_short_hash(segment.text)}"
        count = seen.get(frag, 0) + 1
        seen[frag] = count
        iris.append(URIRef(f"{base}#{frag}" if count == 1 else f"{base}#{frag}-{count}"))
    return iris


def to_rdf(
    source: str | ParsedDataBook,
    *,
    doc_iri: str | None = None,
    parse_payloads: bool = False,
) -> DataBookRdf:
    """Describe a DataBook as RDF. ``source`` is DataBook text or an already parsed one."""
    text = source if isinstance(source, str) else None
    book = parse(source) if isinstance(source, str) else source
    iri = doc_iri or default_doc_iri(book, text)
    doc = URIRef(iri)

    graph = Graph()
    graph.bind("dbk", DBK)
    graph.bind("lang", LANG)
    graph.bind("dcterms", DCTERMS)
    graph.bind("owl", OWL)

    graph.add((doc, RDF.type, DATABOOK))
    if book.frontmatter_raw is not None:
        graph.add((doc, DBK.frontmatter, Literal(book.frontmatter_raw, datatype=LANG.yaml)))
        # A few convenience triples read off the frontmatter. Derived: the YAML
        # literal above wins whenever the two disagree, and from_rdf ignores them.
        fm = book.frontmatter
        for key, pred in (("title", DCTERMS.title), ("id", DCTERMS.identifier)):
            if isinstance(fm.get(key), str):
                graph.add((doc, pred, Literal(fm[key])))
        if isinstance(fm.get("version"), (str, int, float)):
            graph.add((doc, OWL.versionInfo, Literal(str(fm["version"]))))
        if isinstance(fm.get("type"), str):
            graph.add((doc, DBK.type, Literal(fm["type"])))

    iris = segment_iris(book, iri)
    payloads: dict[str, Graph] = {}
    warnings: list[str] = []
    for segment, node in zip(book.segments, iris):
        graph.add((node, DBK.inDocument, doc))
        if isinstance(segment, ProseSegment):
            graph.add((node, RDF.type, PROSE))
            graph.add((node, DBK.text, Literal(segment.text, datatype=LANG.markdown)))
            continue
        graph.add((node, RDF.type, BLOCK))
        if segment.id:
            graph.add((node, DBK.blockId, Literal(segment.id)))
        graph.add((node, DBK.info, Literal(segment.info)))
        graph.add(
            (node, DBK.source, Literal(segment.source, datatype=_lang_datatype(segment.lang)))
        )
        for pred, kind, items in (
            (DBK.meta, META, segment.meta),
            (DBK.directive, DIRECTIVE, segment.directives),
        ):
            for key, value in items.items():
                slot = URIRef(f"{node}/{kind.split('#')[-1].lower()}/{_frag(key)}")
                graph.add((node, pred, slot))
                graph.add((slot, RDF.type, kind))
                graph.add((slot, DBK.key, Literal(key)))
                graph.add((slot, DBK.value, Literal(value)))
        if parse_payloads and segment.lang.lower() in PAYLOAD_LANGS:
            payload = Graph()
            try:
                payload.parse(data=segment.source, format="turtle")
            except Exception as exc:  # rdflib raises a range of parser errors
                warnings.append(f"{node}: not parsed ({type(exc).__name__}); source kept as text")
                continue
            graph_iri = URIRef(f"{node}/graph")
            graph.add((node, DBK.graph, graph_iri))
            payloads[str(graph_iri)] = payload

    if iris:
        Collection(graph, head := BNode(), iris)
        graph.add((doc, DBK.sequence, head))
    else:
        graph.add((doc, DBK.sequence, RDF.nil))
    return DataBookRdf(doc_iri=iri, graph=graph, payloads=payloads, warnings=warnings)


# --- from RDF --------------------------------------------------------------------


def documents(graph: Graph) -> list[URIRef]:
    return sorted(s for s in graph.subjects(RDF.type, DATABOOK) if isinstance(s, URIRef))


def _one(graph: Graph, subject, predicate, what: str):
    values = list(graph.objects(subject, predicate))
    if len(values) != 1:
        raise DataBookRdfError(f"{subject} has {len(values)} {what}; expected exactly one")
    return values[0]


def _walk_sequence(graph: Graph, doc: URIRef) -> list:
    """The segments in list order. Refuses a cycle, a broken cell, or two sequences."""
    cell = _one(graph, doc, DBK.sequence, "dbk:sequence values")
    out: list = []
    seen: set = set()
    while cell != RDF.nil:
        if cell in seen:
            raise DataBookRdfError(f"dbk:sequence of {doc} loops back on itself")
        seen.add(cell)
        out.append(_one(graph, cell, RDF.first, "rdf:first values"))
        cell = _one(graph, cell, RDF.rest, "rdf:rest values")
    return out


def _pairs(graph: Graph, node, predicate) -> dict[str, str]:
    out: dict[str, str] = {}
    for slot in graph.objects(node, predicate):
        key = _one(graph, slot, DBK.key, "dbk:key values")
        value = _one(graph, slot, DBK.value, "dbk:value values")
        out[str(key)] = str(value)
    return out


def from_rdf(graph: Graph, doc_iri: str | None = None) -> ParsedDataBook:
    """Rebuild a DataBook from its RDF description.

    Reads only the source-of-truth triples: the frontmatter literal, the
    sequence, and each segment's text or source, info, id, meta and directives.
    Derived triples (``dcterms:title``, ``dbk:graph`` and the parsed payload
    graphs) are ignored, so editing them changes nothing.
    """
    if doc_iri is None:
        found = documents(graph)
        if len(found) != 1:
            raise DataBookRdfError(
                f"expected exactly one dbk:DataBook in the graph, found {len(found)}; "
                "name one with doc_iri"
            )
        doc = found[0]
    else:
        doc = URIRef(doc_iri)
        if (doc, RDF.type, DATABOOK) not in graph:
            raise DataBookRdfError(f"{doc_iri} is not a dbk:DataBook in this graph")

    frontmatter = next(iter(graph.objects(doc, DBK.frontmatter)), None)
    segments: list[Segment] = []
    for node in _walk_sequence(graph, doc):
        types = set(graph.objects(node, RDF.type))
        if (node, DBK.inDocument, doc) not in graph:
            raise DataBookRdfError(f"{node} is in the sequence of {doc} but not dbk:inDocument it")
        if PROSE in types:
            segments.append(ProseSegment(str(_one(graph, node, DBK.text, "dbk:text values"))))
        elif BLOCK in types:
            block_id = next(iter(graph.objects(node, DBK.blockId)), None)
            segments.append(
                BlockSegment(
                    info=str(_one(graph, node, DBK.info, "dbk:info values")),
                    source=str(_one(graph, node, DBK.source, "dbk:source values")),
                    id=str(block_id) if block_id is not None else None,
                    meta=_pairs(graph, node, DBK.meta),
                    directives=_pairs(graph, node, DBK.directive),
                )
            )
        else:
            raise DataBookRdfError(f"{node} is neither a dbk:Prose nor a dbk:Block")
    return ParsedDataBook(
        frontmatter_raw=str(frontmatter) if frontmatter is not None else None,
        segments=segments,
    )


def rdf_text_to_databook(text: str, *, fmt: str = "turtle", doc_iri: str | None = None) -> str:
    """Parse RDF text and render the DataBook it describes."""
    graph = Graph()
    try:
        graph.parse(data=text, format=fmt)
    except Exception as exc:  # rdflib raises a range of parser errors
        raise DataBookRdfError(f"could not parse the RDF as {fmt}: {exc}") from exc
    return from_rdf(graph, doc_iri).render()


# --- reading it back from a store ------------------------------------------------

#: One row per segment, in document order, with a zero-based index worked out from
#: the list at query time (never stored). Pass the document IRI as ``{doc}``.
SEQUENCE_QUERY = """\
PREFIX dbk: <{dbk}>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?segment ?type (COUNT(?before) - 1 AS ?index) WHERE {{
  <{{doc}}> dbk:sequence ?head .
  ?head rdf:rest* ?cell .
  ?cell rdf:first ?segment .
  ?segment a ?type .
  ?head rdf:rest* ?before .
  ?before rdf:rest* ?cell .
}} GROUP BY ?segment ?type ORDER BY ?index
""".format(dbk=DBK_NS)


def foreign_subjects(graph: Graph, doc_iri: str) -> list[str]:
    """Subjects in ``graph`` that are not part of the document ``doc_iri``.

    A document's own triples have the document IRI, an IRI under its ``#`` base
    (segments and their meta and directive nodes), or a blank node (list cells)
    as subject. Anything else, or another ``dbk:DataBook``, is not its own.
    Used to decide whether a graph is dedicated to one document and therefore
    safe to replace whole.
    """
    base = doc_iri.split("#", 1)[0]
    foreign = {
        str(s)
        for s in graph.subjects()
        if isinstance(s, URIRef) and str(s) != base and not str(s).startswith(base + "#")
    }
    foreign |= {str(d) for d in documents(graph) if str(d) != doc_iri}
    return sorted(foreign)


def describe_query(doc_iri: str) -> str:
    """CONSTRUCT everything ``from_rdf`` reads for one document, including list cells."""
    return f"""\
PREFIX dbk: <{DBK_NS}>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
CONSTRUCT {{ ?s ?p ?o }} WHERE {{
  {{ BIND(<{doc_iri}> AS ?s) ?s ?p ?o }}
  UNION {{ <{doc_iri}> dbk:sequence/rdf:rest* ?s . ?s ?p ?o }}
  UNION {{ ?s dbk:inDocument <{doc_iri}> . ?s ?p ?o }}
  UNION {{ ?seg dbk:inDocument <{doc_iri}> . ?seg (dbk:meta|dbk:directive) ?s . ?s ?p ?o }}
}}
"""


def iter_blocks(book: ParsedDataBook, lang: str | None = None) -> Iterable[BlockSegment]:
    """The blocks of ``book`` in order, optionally only those in one language."""
    for block in book.blocks:
        if lang is None or block.lang.lower() == lang.lower():
            yield block
