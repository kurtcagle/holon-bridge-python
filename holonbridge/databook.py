"""The DataBooks the bridge lands and the ones it hands out.

Reading and writing are the ``databook`` library's (https://github.com/kurtcagle/databook,
``python/``), the same reader the DataBook CLIs use. This module adds what ingestion
needs: which block holds the data, and which graph the header names for it.
``holonbridge.databook_rdf`` is the whole document as RDF.

CHANGED 2026-12-29: moved to the library, in place of a parser of its own.

- Older forms are read in full: ids inside the fence, a header in a ``<script>`` element.
- A block marked ``printed``, ``hidden`` or ``reference`` is there to be read, and never lands.
- A document that the library refuses for a fence that is never closed, or for two blocks
  with one id, still loads here, as it did, with a warning. Such a fence holds no data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml
from databook import blocks as _lines
from databook.document import BlockSegment, DataBookParseError, ProseSegment
from databook.document import DataBook as Document
from databook.document import parse as _parse
from databook.header import ProfileCopy, document_copies

#: The languages ingestion can land.
DATA_LANGUAGES = ("turtle", "turtle12", "json-ld")

#: The languages that hold RDF, whether ingestion can land them or not.
RDF_LANGUAGES = (*DATA_LANGUAGES, "trig", "shacl")


@dataclass
class Block:
    """One fenced block inside a DataBook."""

    lang: str
    body: str
    id: str | None = None
    label: str | None = None
    #: Marked as something to read: ``mode=printed``, ``hidden`` or ``reference``.
    is_sample: bool = False


@dataclass
class DataBook:
    """Frontmatter, prose, and typed blocks."""

    frontmatter: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    blocks: list[Block] = field(default_factory=list)
    #: What was unusual about the text, for the caller to pass on.
    warnings: list[str] = field(default_factory=list)
    #: The frontmatter with a date as the text that was written, which is how the library's
    #: header fields take it.
    header: dict[str, Any] = field(default_factory=dict)
    #: The text of its own ``shacl`` blocks, which can name header fields of its own.
    own_shapes: list[str] = field(default_factory=list)
    #: The copies it holds of profiles' shapes.
    profile_copies: list[ProfileCopy] = field(default_factory=list)

    def render(self) -> str:
        """The document as text, with the prose first and the blocks after it."""
        prose = self.body.strip()
        return Document(
            yaml.safe_dump(self.frontmatter, sort_keys=False, allow_unicode=True).rstrip(),
            [
                *([ProseSegment(prose)] if prose else []),
                *(
                    BlockSegment(b.lang, b.body.rstrip(), b.id, {"label": b.label} if b.label else {})
                    for b in self.blocks
                ),
            ],
        ).render()

    # --- extraction ------------------------------------------------------------

    def block(self, block_id: str) -> Block:
        """The block with this id, to land it. A sample or an empty block is refused."""
        for block in self.blocks:
            if block.id == block_id:
                if not block.body.strip():
                    raise ValueError(f"block {block_id!r} is empty")
                if block.is_sample:
                    raise ValueError(
                        f"block {block_id!r} is marked printed, hidden or reference, so it is "
                        "not data to land"
                    )
                return block
        raise KeyError(f"no block with id {block_id!r}")

    def blocks_of(self, lang: str) -> list[Block]:
        return [b for b in self.blocks if b.lang == lang]

    def primary_graph_block(self) -> Block:
        """The block ingestion lands: the first ``turtle``, ``turtle12``, or
        ``json-ld`` fence that has content and is not a sample. Raised rather
        than silently skipping to a non-RDF block or picking one that happens to
        come first for the wrong reason — a DataBook with no RDF payload is not
        something ingestion can act on.

        CHANGED 2026-08-28: added ``json-ld`` alongside ``turtle``/
        ``turtle12`` — create_holon and create_message both accept either
        serialisation. A matched ``json-ld`` block is converted to Turtle
        by the caller (see ``holonbridge.turtle.from_json_ld``) before it
        reaches the single GSP write path, which stays ``text/turtle``
        unconditionally either way.
        """
        data = [b for b in self.blocks if b.lang in DATA_LANGUAGES and b.body.strip()]
        for block in data:
            if not block.is_sample:
                return block
        raise ValueError(
            "DataBook has no turtle, turtle12, or json-ld block to ingest"
            + (": those it has are marked printed, hidden or reference" if data else "")
        )

    def left_out(self, landed: Block) -> str | None:
        """A warning that names the RDF blocks beside ``landed``, if there are any.

        Samples and empty blocks are not in it: nobody expects those to land."""
        others = [
            f"{b.id or 'a block with no id'} ({b.lang})"
            for b in self.blocks
            if b is not landed and b.lang in RDF_LANGUAGES and b.body.strip() and not b.is_sample
        ]
        if not others:
            return None
        return (
            f"W_BLOCKS_NOT_LANDED: only {landed.id or 'the first block'} ({landed.lang}) was landed, "
            f"not {', '.join(others)}"
        )

    @property
    def named_graph(self) -> str | None:
        graph = self.frontmatter.get("graph")
        if isinstance(graph, dict):
            value = graph.get("named_graph")
            return str(value) if value else None
        return None

    @classmethod
    def parse(cls, text: str) -> "DataBook":
        try:
            document = _parse(text)
        except DataBookParseError as exc:
            if exc.code == "bad-frontmatter":
                raise
            return _parse_leniently(text, exc)
        return cls(
            frontmatter=document.frontmatter,
            body="\n\n".join(s.text for s in document.segments if isinstance(s, ProseSegment)),
            blocks=[
                Block(b.lang, b.source, b.id, b.meta.get("label"), b.is_sample)
                for b in document.blocks
            ],
            warnings=(
                [_lines.older_form_warning("the document", document.older_forms)]
                if document.older_forms
                else []
            ),
            header=document.header,
            own_shapes=document.live_shapes,
            profile_copies=document_copies(document.blocks),
        )


def _parse_leniently(text: str, problem: DataBookParseError) -> DataBook:
    """What can be read of a document with a fence that is never closed or an id used twice."""
    lines = _lines.normalise_text(text).split("\n")
    document = _lines.read_blocks(text)
    blocks = document.blocks if document else _lines.scan(lines)
    return DataBook(
        frontmatter=document.frontmatter if document else {},
        blocks=[
            Block(b.label, b.payload, b.id, b.all_meta.get("label"), _is_sample(b))
            for b in blocks
            if b.close < len(lines)
        ],
        warnings=[f"W_{problem.code.replace('-', '_').upper()}: {problem}"],
    )


def _is_sample(block: _lines.Block) -> bool:
    return (
        block.quoted
        or block.mode in _lines.DISPLAY_ONLY_MODES
        or block.all_meta.get("display-only") == "true"
    )
