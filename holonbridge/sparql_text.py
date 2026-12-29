"""Read which graphs a SPARQL text reaches, the way Jena reads it.

``acl.analyse_graph_refs`` decides whether a person may run a query, so it has to see the same
query Jena will run. It used rdflib alone, and the two do not read every text alike. rdflib ends a
comment only at a line feed; Jena also ends one at a carriage return. Jena needs no space between
two keywords. Jena resolves ``..`` inside an IRI, and a relative IRI against its own address. RDF 1.2
syntax rdflib cannot read at all. In each case a graph could be reached that the check never saw.

This module splits a text into tokens by the rules of Jena's own scanner (longest match first, as
in its ``ARQParser`` grammar) and finds each place a graph can be named. That needs no parse tree:
``GRAPH``, ``FROM``, ``USING``, ``DROP`` and the rest are only ever keywords when they stand alone,
because every other name in SPARQL has a colon, a ``?``, a ``$`` or an ``@``.

It answers only when sure. :class:`Unreadable` is raised for any text that two readers could split
differently, and callers must treat that as a refusal, never as "names no graph". Its message gives
a position and never quotes the text, because refusals are logged.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final, NamedTuple

__all__ = ["GraphUse", "Token", "Unreadable", "fits_iri", "graph_use", "plain_iri", "tokens"]


class Unreadable(ValueError):
    """The text cannot be read with certainty. The message says what to change."""


class Token(NamedTuple):
    kind: str
    text: str
    at: int


# The character classes of the SPARQL grammar, PN_CHARS_BASE and up.
_BASE = (
    "A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u02ff\u0370-\u037d\u037f-\u1fff\u200c-\u200d"
    "\u2070-\u218f\u2c00-\u2fef\u3001-\ud7ff\uf900-\ufdcf\ufdf0-\ufffd\U00010000-\U000effff"
)
_U = _BASE + "_"
_CHARS = _U + "0-9\u00b7\u0300-\u036f\u203f-\u2040\\-"
_VAR = _U + "0-9\u00b7\u0300-\u036f\u203f-\u2040"
_PLX = r"(?:%[0-9A-Fa-f]{2}|\\[_~.\-!$&'()*+,;=/?#@%])"
_UCHAR = r"\\u[0-9A-Fa-f]{4}|\\U[0-9A-Fa-f]{8}"
_ECHAR = rf"(?:\\[tbnrf\\\"']|{_UCHAR})"
_EXP = r"[eE][+-]?[0-9]+"
# The length is capped so that a text of ``a.a.a.a`` does not take time by its square.
_PREFIX = rf"(?:[{_BASE}](?:[{_CHARS}.]{{0,99}}[{_CHARS}])?)?:"

_TOKEN = re.compile(
    rf"""(?P<space>[ \t\r\n\f]+)
      | (?P<comment>\#[^\r\n]*(?:\r\n|[\r\n]|\Z))
      | (?P<string>\"{{3}}(?:\"{{0,2}}(?:[^\"\\]|{_ECHAR}))*\"{{3}}
                 | '{{3}}(?:'{{0,2}}(?:[^'\\]|{_ECHAR}))*'{{3}}
                 | \"(?!\"\")(?:[^\"\\\r\n]|{_ECHAR})*\"
                 | '(?!'')(?:[^'\\\r\n]|{_ECHAR})*')
      | (?P<iri><(?:[^\x00-\x20<>\"{{}}|^`\\]|{_UCHAR})*>)
      | (?P<blank>_:[{_U}0-9](?:[{_CHARS}.]*[{_CHARS}])?)
      | (?P<name>{_PREFIX}[{_U}:0-9%\\](?:(?:[{_CHARS}.:]|{_PLX})*(?:[{_CHARS}:]|{_PLX}))?)
      | (?P<prefix>{_PREFIX})
      | (?P<var>[?$][{_U}0-9][{_VAR}]*)
      | (?P<lang>@[A-Za-z]+(?:-[A-Za-z0-9]+)*(?:--[A-Za-z]+)?)
      | (?P<number>[0-9]+\.[0-9]*{_EXP}|\.?[0-9]+{_EXP}|[0-9]*\.[0-9]+|[0-9]+)
      | (?P<word>[A-Za-z][A-Za-z0-9_]*)
      | (?P<punct><<\(|\)>>|<<|>>|\{{\||\|\}}|\^\^|\|\||&&|<=|>=|!=|:=
                 |[(){{}}\[\];,.=<>!+\-*/|^?~])""",
    re.VERBOSE,
)

#: After ``<``: Jena may take this for an IRI even where the grammar allows none.
_TO_GREATER = re.compile(r"[^\s<>]*>")

#: Every word that can stand alone in SPARQL 1.2, or in Jena's extension of it. Jena splits
#: ``trueGRAPH`` into two keywords, so a word that is not here may hide one.
WORDS: Final = frozenset(
    """A BASE PREFIX VERSION SELECT DISTINCT REDUCED DESCRIBE CONSTRUCT ASK LIMIT OFFSET ORDER BY
    VALUES UNDEF ASC DESC NAMED FROM WHERE AND GRAPH OPTIONAL UNION MINUS BIND SERVICE LET LATERAL
    SEMIJOIN ANTIJOIN UNFOLD TRIPLE ISTRIPLE SUBJECT PREDICATE OBJECT EXISTS NOT AS GROUP HAVING
    SEPARATOR AGG COUNT MIN MAX SUM AVG MEDIAN MODE STDEV STDEV_SAMP STDEV_POP VARIANCE VAR_SAMP
    VAR_POP FOLD SAMPLE GROUP_CONCAT FILTER BOUND COALESCE IN IF BNODE IRI URI EBV CAST CALL MULTI
    SHORTEST STR STRLANG STRLANGDIR STRDT DATATYPE LANG LANGMATCHES LANGDIR ISURI ISIRI ISBLANK
    ISLITERAL ISNUMERIC HASLANG HASLANGDIR REGEX SAMETERM SAMEVALUE RAND ABS CEIL FLOOR ROUND MOD
    IDIV CONCAT SUBSTR STRLEN REPLACE UCASE LCASE ENCODE_FOR_URI CONTAINS STRSTARTS STRENDS
    STRBEFORE STRAFTER YEAR MONTH DAY HOURS MINUTES SECONDS TIMEZONE TZ ADJUST NOW UUID STRUUID MD5
    SHA1 SHA224 SHA256 SHA384 SHA512 TRUE FALSE DATA INSERT DELETE LOAD CLEAR CREATE ADD MOVE COPY
    SILENT DROP INTO TO DEFAULT ALL WITH USING""".split()
)
_RDF12_WORDS: Final = frozenset(
    "VERSION TRIPLE ISTRIPLE SUBJECT PREDICATE OBJECT LANGDIR HASLANG HASLANGDIR STRLANGDIR".split()
)
_RDF12_PUNCT: Final = frozenset(["<<(", ")>>", "<<", ">>", "{|", "|}", "~"])


def tokens(text: str) -> Iterator[Token]:
    """The tokens of ``text`` without spaces and comments, as Jena's scanner would split them."""
    at, end = 0, len(text)
    while at < end:
        found = _TOKEN.match(text, at)
        if found is None:
            raise Unreadable(f"it holds something at character {at + 1} that is not SPARQL")
        kind, piece = found.lastgroup, found[0]
        after = found.end()
        if kind == "comment":
            if piece.endswith("\r"):
                raise Unreadable(
                    "a comment ends in a carriage return with no line feed, which some readers "
                    "take as the end of the comment and others do not; use ordinary line endings"
                )
        elif kind != "space":
            if kind == "word" and piece.upper() not in WORDS:
                raise Unreadable(
                    f"the word at character {at + 1} is not a SPARQL keyword; put spaces between "
                    "words"
                )
            if kind == "lang" and (
                ("--" in piece and piece.rsplit("--", 1)[1] not in ("ltr", "rtl"))
                or text[after : after + 1] == "-"
            ):
                raise Unreadable(f"character {at + 1} does not start a language tag")
            if piece == "<" and _TO_GREATER.match(text, after):
                raise Unreadable(
                    "a less-than sign could also start an IRI; put a space after it"
                )
            yield Token(kind, piece, at)
        at = after


# --- IRIs ------------------------------------------------------------------------------------

_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
#: Schemes whose IRIs have a path that a reader may resolve or tidy.
_HIERARCHICAL: Final = frozenset(["http", "https", "ftp", "ftps", "file", "ws", "wss"])
#: What Jena tidies in a path: a step of ``.`` or ``..`` anywhere, and an empty step at the end.
_TIDIED = re.compile(r"(?:^|/)\.{1,2}(?:/|\Z)|//\Z")
#: A base, and a relative IRI, that every reader puts together the same way.
_SIMPLE_BASE = re.compile(r"(https?://[A-Za-z0-9.-]+(?::[0-9]+)?/(?:[\w.~%/-]*/)?)([\w.~%-]*)(?:#.*)?\Z", re.A)
#: The base after a BASE that readers can resolve differently.
_UNKNOWN_BASE: Final = "?/"
_SIMPLE_RELATIVE = re.compile(r"[\w.~%-]+(?:/[\w.~%-]+)*/?(?:#[\w.~%-]*)?\Z", re.A)
_FRAGMENT = re.compile(r"(?:#[\w.~%-]*)?\Z", re.A)


_BREAKS_IRI = re.compile(r"[\x00-\x20<>\"{}|^`\\]")


def fits_iri(text: str) -> bool:
    """Whether ``text`` can be put between ``<`` and ``>`` without ending the brackets early.

    For a name or an id that a request supplies and a query is built from."""
    return not _BREAKS_IRI.search(text)


def plain_iri(iri: str) -> bool:
    """Whether every reader takes ``iri`` as it is written.

    False for a relative one, for ``http:x`` without its slashes, for one with a ``.`` or ``..``
    step in its path (Jena resolves ``http://h/a/../b`` to ``http://h/b``), for one whose path ends
    in ``//`` (Jena drops a slash) and for one with an escape or a character no IRI may hold."""
    scheme = _SCHEME.match(iri)
    if scheme is None or not fits_iri(iri):
        return False
    rest = iri[scheme.end() :]
    if scheme[1].lower() in _HIERARCHICAL and not rest.startswith("//"):
        return False
    path = re.split(r"[?#]", rest, maxsplit=1)[0]
    if path.startswith("//"):
        host, slash, path = path[2:].partition("/")
        if not host and not slash:
            return False
        path = slash + path
    return not _TIDIED.search(path)


def _resolve(iri: str, base: str | None) -> str | None:
    """``iri`` in full, or ``None`` if readers could differ on what it is."""
    if plain_iri(iri):
        scheme, rest = iri.split(":", 1)
        if base is None or rest.startswith("//"):
            return iri
        # With a base of the same scheme, Jena may take ``urn:x`` for a relative IRI.
        same = base == _UNKNOWN_BASE or base.split(":", 1)[0].lower() == scheme.lower()
        return None if same and ("/" in base or re.match(r"[?#]|\Z", rest)) else iri
    whole = _SIMPLE_BASE.match(base or "")
    if whole is None or _TIDIED.search(whole[0].split("#", 1)[0].split("//", 1)[1]):
        return None
    if _FRAGMENT.match(iri):
        full = whole[1] + whole[2] + iri
    elif _SIMPLE_RELATIVE.match(iri):
        full = whole[1] + iri
    else:
        return None
    return full if plain_iri(full) else None


# --- graphs ----------------------------------------------------------------------------------


@dataclass
class GraphUse:
    """What a text reaches. The fields mean what they do in ``acl.GraphAnalysis``.

    ``service`` and ``load`` say it makes the store call an address. ``describe`` says it is a
    DESCRIBE with no FROM, which Jena answers from every graph in the dataset. ``rdf12`` says it
    uses syntax that a SPARQL 1.1 parser cannot read."""

    refs: set[str] = field(default_factory=set)
    replace_refs: set[str] = field(default_factory=set)
    dynamic: bool = False
    default_write: bool = False
    service: bool = False
    load: bool = False
    describe: bool = False
    rdf12: bool = False


class _Reader:
    def __init__(self, text: str) -> None:
        self.tokens = list(tokens(text))
        self.at = 0
        self.base: str | None = None
        self.prefixes: dict[str, str | None] = {}
        self.use = GraphUse()
        self.depth = 0
        self.with_graph = False

    # -- moving --

    def word(self, ahead: int = 0) -> str:
        """The keyword at the cursor, in capitals, or ``""``."""
        at = self.at + ahead
        if at < len(self.tokens) and self.tokens[at].kind == "word":
            return self.tokens[at].text.upper()
        return ""

    def punct(self, ahead: int = 0) -> str:
        at = self.at + ahead
        if at < len(self.tokens) and self.tokens[at].kind == "punct":
            return self.tokens[at].text
        return ""

    def skip(self, *words: str) -> bool:
        if self.word() in words:
            self.at += 1
            return True
        return False

    def next(self, *kinds: str) -> Token:
        if self.at >= len(self.tokens) or self.tokens[self.at].kind not in kinds:
            raise Unreadable("a graph, a prefix or an address is missing where one is expected")
        self.at += 1
        return self.tokens[self.at - 1]

    # -- names --

    def full(self, token: Token) -> str | None:
        if token.kind == "iri":
            return _resolve(token.text[1:-1], self.base)
        prefix, local = token.text.split(":", 1)
        if prefix not in self.prefixes:
            raise Unreadable(f"the prefix at character {token.at + 1} is not declared")
        stem = self.prefixes[prefix]
        if stem is None:
            return None
        iri = stem + re.sub(r"\\(.)", r"\1", local)
        return iri if plain_iri(iri) else None

    def graph(self, *, wholesale: bool = False) -> None:
        token = self.next("iri", "name", "prefix", "var")
        if token.kind == "var":
            self.use.dynamic = True
            return
        iri = self.full(token)
        if iri is None:
            raise Unreadable(
                f"the graph named at character {token.at + 1} is in a form that readers can "
                "resolve differently; write its IRI in full"
            )
        (self.use.replace_refs if wholesale else self.use.refs).add(iri)

    def target(self) -> None:
        """A graph that CLEAR, DROP, CREATE, ADD, MOVE or COPY works on as a whole."""
        if self.skip("DEFAULT"):
            self.use.default_write = True
        elif self.skip("NAMED", "ALL"):
            self.use.dynamic = True
        else:
            self.skip("GRAPH")
            self.graph(wholesale=True)

    def writes_default(self) -> bool:
        """Whether the block of quads that starts at the cursor holds triples outside GRAPH."""
        at, depth = self.at + 1, 1
        while at < len(self.tokens) and depth:
            kind, text, _ = self.tokens[at]
            if kind == "punct" and text == "}":
                depth -= 1
            elif depth == 1 and kind == "word" and text.upper() == "GRAPH":
                at += 2
                if at < len(self.tokens) and self.tokens[at].text == "{":
                    depth += 1
            elif kind == "punct" and text == "{":
                depth += 1
            elif depth == 1 and text != ".":
                return True
            at += 1
        return False

    # -- the text --

    def read(self) -> GraphUse:
        use, described, dataset = self.use, False, False
        while self.at < len(self.tokens):
            kind, text, _ = self.tokens[self.at]
            self.at += 1
            if kind == "lang" and "--" in text:
                use.rdf12 = True
            if kind == "punct":
                use.rdf12 = use.rdf12 or text in _RDF12_PUNCT
                if text == "{":
                    self.depth += 1
                elif text == "}":
                    self.depth -= 1
                elif text == ";" and self.depth <= 0:
                    self.with_graph = False
            if kind != "word":
                continue
            word = text.upper()
            use.rdf12 = use.rdf12 or word in _RDF12_WORDS
            if word == "BASE":
                token = self.next("iri")
                self.base = _resolve(token.text[1:-1], self.base) or _UNKNOWN_BASE
            elif word == "PREFIX":
                name = self.next("prefix").text[:-1]
                self.prefixes[name] = _resolve(self.next("iri").text[1:-1], self.base)
            elif word == "GRAPH":
                self.graph()
            elif word in ("FROM", "USING"):
                dataset = True
                self.skip("NAMED")
                self.graph()
            elif word == "WITH":
                self.with_graph = True
                self.graph()
            elif word == "SERVICE":
                use.service = True
                self.skip("SILENT")
                self.address()
            elif word == "LOAD":
                use.load = True
                self.skip("SILENT")
                self.next("iri", "name", "prefix")
                if self.skip("INTO"):
                    self.skip("GRAPH")
                    self.graph()
                else:
                    use.default_write = True
            elif word in ("CLEAR", "DROP", "CREATE"):
                self.skip("SILENT")
                self.target()
            elif word in ("ADD", "MOVE", "COPY"):
                self.skip("SILENT")
                self.target()
                if not self.skip("TO"):
                    raise Unreadable(f"{word} does not say TO which graph")
                self.target()
            elif word in ("INSERT", "DELETE"):
                self.skip("DATA", "WHERE")
                if self.punct() != "{":
                    raise Unreadable(f"{word} is not followed by a block in braces")
                if not self.with_graph and self.writes_default():
                    use.default_write = True
            elif word == "DESCRIBE":
                described = True
        use.describe = described and not dataset
        return use

    def address(self) -> None:
        """The target of SERVICE. Noted as a graph, as it always was, when it is a full IRI."""
        token = self.next("iri", "name", "prefix", "var")
        if token.kind == "var":
            self.use.dynamic = True
            return
        iri = self.full(token)
        if iri is not None:
            self.use.refs.add(iri)


def graph_use(text: str) -> GraphUse:
    """Every way ``text``, a query or an update, reaches a graph. Raises :class:`Unreadable`."""
    return _Reader(text).read()
