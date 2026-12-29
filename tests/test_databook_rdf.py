"""DataBook <-> RDF: segment parsing, the RDF model, and the round trip."""

from __future__ import annotations

import os
import random
from pathlib import Path

import pytest
from rdflib import RDF, Graph, URIRef

from holonbridge import databook_rdf as dr

DOC = "https://example.org/databooks/sample-v1"

SAMPLE = """\
---
id: https://example.org/databooks/sample-v1
title: "Sample"
type: databook
version: 1.0.0
---

# Sample

Some prose with a [link](https://example.org) and a table:

| a | b |
|---|---|
| 1 | 2 |

<!-- databook:id: core-data -->
<!-- databook:label: The data -->
<!-- holon:layer: scene -->
<!-- mode=printed authority=urn:org:x -->
```turtle
@prefix ex: <https://example.org/> .
ex:a ex:b '''multi
line''' .
```

## Query

<!-- databook:id: find-all -->
<!-- mode=executed endpoint=urn:jena:local -->
```sparql
SELECT * WHERE { ?s ?p ?o }
```

```python
print("anonymous block")
```

Closing words.
"""


def segments_kinds(book: dr.ParsedDataBook) -> list[str]:
    return [type(s).__name__[0] for s in book.segments]


# --- parsing ---------------------------------------------------------------------


def test_parse_keeps_prose_and_blocks_in_order():
    book = dr.parse(SAMPLE)
    assert segments_kinds(book) == ["P", "B", "P", "B", "B", "P"]
    # The heading, the prose line and the table are one prose segment: nothing
    # inside prose is split, and nothing between two blocks is lost.
    first = book.segments[0]
    assert isinstance(first, dr.ProseSegment)
    assert first.text.startswith("# Sample") and "| 1 | 2 |" in first.text
    assert [b.lang for b in book.blocks] == ["turtle", "sparql", "python"]
    assert book.segments[-1].text == "Closing words."


def test_block_header_zone_is_read_into_id_meta_and_directives():
    block = dr.parse(SAMPLE).blocks[0]
    assert block.id == "core-data"
    assert block.meta == {"label": "The data", "holon:layer": "scene"}
    assert block.directives == {"mode": "printed", "authority": "urn:org:x"}
    assert block.source.startswith("@prefix ex:")


def test_frontmatter_is_kept_verbatim_and_loaded():
    book = dr.parse(SAMPLE)
    assert book.frontmatter_raw.startswith("id: https://example.org")
    assert book.frontmatter["title"] == "Sample"
    assert book.frontmatter["version"] == "1.0.0"


def test_no_frontmatter_and_empty_frontmatter():
    assert dr.parse("Just prose.\n").frontmatter_raw is None
    assert dr.parse("---\n---\nbody\n").frontmatter_raw == ""
    assert dr.parse("---\n---\nbody\n").render() == "---\n---\n\nbody\n"


def test_crlf_and_bom_are_normalised():
    book = dr.parse("﻿---\r\nid: x\r\n---\r\n\r\n```turtle\r\n<urn:a> <urn:b> <urn:c> .\r\n```\r\n")
    assert book.frontmatter == {"id": "x"}
    assert book.blocks[0].source == "<urn:a> <urn:b> <urn:c> ."


def test_longer_fences_hold_shorter_ones():
    text = "````markdown\n```turtle\n<urn:a> <urn:b> <urn:c> .\n```\n````\n"
    book = dr.parse(text)
    assert len(book.blocks) == 1
    assert book.blocks[0].source == "```turtle\n<urn:a> <urn:b> <urn:c> .\n```"
    assert book.render() == text


def test_tilde_fence_is_a_block_and_renders_as_backticks():
    book = dr.parse("~~~python\nprint(1)\n~~~\n")
    assert book.blocks[0].lang == "python"
    assert book.render() == "```python\nprint(1)\n```\n"


def test_info_string_is_kept_whole():
    book = dr.parse("```python title=x\nprint(1)\n```\n")
    assert book.blocks[0].info == "python title=x"
    assert book.blocks[0].lang == "python"
    assert book.render() == "```python title=x\nprint(1)\n```\n"


def test_empty_block_and_blank_info():
    book = dr.parse("```\n```\n\n```json\n```\n")
    assert [b.source for b in book.blocks] == ["", ""]
    assert book.render() == "```\n```\n\n```json\n```\n"


def test_indented_fence_is_prose():
    book = dr.parse("- item\n\n    ```python\n    not = 'a block'\n    ```\n")
    assert book.blocks == []
    assert len(book.segments) == 1


def test_unterminated_fence_is_an_error():
    with pytest.raises(dr.DataBookParseError, match="unterminated"):
        dr.parse("```turtle\n<urn:a> <urn:b> <urn:c> .\n")


def test_duplicate_block_id_is_an_error():
    text = (
        "<!-- databook:id: x -->\n```a\n1\n```\n\n<!-- databook:id: x -->\n```b\n2\n```\n"
    )
    with pytest.raises(dr.DataBookParseError, match="duplicate"):
        dr.parse(text)


def test_bad_frontmatter_yaml_is_a_parse_error():
    with pytest.raises(dr.DataBookParseError, match="YAML"):
        dr.parse("---\nid: [unclosed\n---\n")


def test_unrecognised_comment_above_fence_stays_prose():
    text = "<!-- a plain comment -->\n<!-- databook:id: x -->\n```a\n1\n```\n"
    book = dr.parse(text)
    assert [type(s).__name__ for s in book.segments] == ["ProseSegment", "BlockSegment"]
    assert book.segments[0].text == "<!-- a plain comment -->"
    assert book.blocks[0].id == "x"
    assert book.render() == "<!-- a plain comment -->\n\n<!-- databook:id: x -->\n```a\n1\n```\n"


def test_header_comment_with_equals_in_value_is_meta_not_directive():
    block = dr.parse(
        "<!-- databook:param: siteId type=IRI default=ex:site-01 -->\n```sparql\nSELECT 1\n```\n"
    ).blocks[0]
    assert block.meta == {"param": "siteId type=IRI default=ex:site-01"}
    assert block.directives == {}


def test_blank_line_breaks_the_header_zone():
    book = dr.parse("<!-- databook:id: x -->\n\n```a\n1\n```\n")
    assert book.blocks[0].id is None
    assert book.segments[0].text == "<!-- databook:id: x -->"


# --- rendering -------------------------------------------------------------------


def test_canonical_document_round_trips_byte_for_byte():
    assert dr.parse(SAMPLE).render() == SAMPLE


def test_render_reaches_a_fixed_point_from_untidy_input():
    untidy = (
        "---\r\nid: x\r\n---\r\n\r\n\r\nIntro\r\n\r\n\r\n"
        "<!-- mode=printed -->\r\n<!-- databook:label: L -->\r\n<!-- databook:id: b -->\r\n"
        "~~~turtle\r\n<urn:a> <urn:b> <urn:c> .\r\n~~~\r\n\r\n\r\n\r\nOutro   \r\n"
    )
    once = dr.parse(untidy).render()
    assert dr.parse(once).render() == once
    block = dr.parse(once).blocks[0]
    assert (block.id, block.meta, block.directives) == (
        "b",
        {"label": "L"},
        {"mode": "printed"},
    )


def test_directive_order_is_mode_first_then_sorted():
    block = dr.BlockSegment(info="x", source="", directives={"b": "2", "mode": "m", "a": "1"})
    assert block.header_lines() == ["<!-- mode=m a=1 b=2 -->"]


def test_source_containing_backtick_fences_gets_a_longer_fence():
    block = dr.BlockSegment(info="markdown", source="```python\nx\n```")
    assert block.render().startswith("````markdown")
    assert dr.parse(block.render() + "\n").blocks[0].source == block.source


# --- to RDF ----------------------------------------------------------------------


def test_document_node_and_sequence_in_order():
    rdf = dr.to_rdf(SAMPLE)
    assert rdf.doc_iri == DOC
    doc = URIRef(DOC)
    assert (doc, RDF.type, dr.DATABOOK) in rdf.graph
    book = dr.parse(SAMPLE)
    iris = dr.segment_iris(book, DOC)
    head = rdf.graph.value(doc, dr.DBK.sequence)
    from rdflib.collection import Collection

    assert list(Collection(rdf.graph, head)) == iris
    # blocks with an id are named after it; the rest by content
    assert URIRef(f"{DOC}#core-data") in iris and URIRef(f"{DOC}#find-all") in iris
    assert any(str(i).startswith(f"{DOC}#p-") for i in iris)
    assert any(str(i).startswith(f"{DOC}#b-") for i in iris)


def test_block_triples():
    g = dr.to_rdf(SAMPLE).graph
    block = URIRef(f"{DOC}#core-data")
    assert (block, RDF.type, dr.BLOCK) in g
    assert str(g.value(block, dr.DBK.blockId)) == "core-data"
    source = g.value(block, dr.DBK.source)
    assert source.datatype == dr.LANG.turtle
    assert "multi\nline" in str(source)
    keys = {str(g.value(s, dr.DBK.key)): str(g.value(s, dr.DBK.value)) for s in g.objects(block, dr.DBK.meta)}
    assert keys == {"label": "The data", "holon:layer": "scene"}
    directives = {str(g.value(s, dr.DBK.key)): str(g.value(s, dr.DBK.value)) for s in g.objects(block, dr.DBK.directive)}
    assert directives == {"mode": "printed", "authority": "urn:org:x"}


def test_prose_is_a_markdown_literal():
    g = dr.to_rdf(SAMPLE).graph
    prose = next(g.subjects(RDF.type, dr.PROSE))
    assert g.value(prose, dr.DBK.text).datatype == dr.LANG.markdown


def test_no_positions_are_stored():
    g = dr.to_rdf(SAMPLE).graph
    predicates = {str(p) for p in g.predicates()}
    assert not any("position" in p or "index" in p or "order" in p.lower() for p in predicates)


def test_inserting_a_paragraph_renames_nothing_else():
    before = set(dr.segment_iris(dr.parse(SAMPLE), DOC))
    edited = SAMPLE.replace("## Query\n", "## Query\n\nA new paragraph.\n\n## Query again\n", 1)
    after = set(dr.segment_iris(dr.parse(edited), DOC))
    # One prose segment changed (its text did), nothing else moved.
    assert len(before - after) == 1
    assert len(after - before) == 1
    assert URIRef(f"{DOC}#core-data") in after and URIRef(f"{DOC}#find-all") in after


def test_identical_prose_gets_distinct_iris():
    book = dr.parse("Same.\n\n```a\n1\n```\n\nSame.\n")
    iris = dr.segment_iris(book, DOC)
    assert len(set(iris)) == 3
    assert str(iris[2]).endswith("-2")


def test_doc_iri_defaults_to_frontmatter_id_then_content_hash():
    assert dr.to_rdf("---\nid: urn:x:y\n---\nHi\n").doc_iri == "urn:x:y"
    hashed = dr.to_rdf("---\nid: not an iri\n---\nHi\n").doc_iri
    assert hashed.startswith("urn:databook:")
    assert dr.to_rdf("---\nid: not an iri\n---\nHi\n").doc_iri == hashed
    assert dr.to_rdf("Hi\n", doc_iri="urn:given").doc_iri == "urn:given"


def test_empty_document_has_an_empty_sequence():
    rdf = dr.to_rdf("---\nid: urn:x:empty\n---\n")
    assert rdf.graph.value(URIRef("urn:x:empty"), dr.DBK.sequence) == RDF.nil
    assert dr.from_rdf(rdf.graph).render() == "---\nid: urn:x:empty\n---\n"


# --- from RDF: round trips -------------------------------------------------------


def roundtrip_via_turtle(text: str, **kw) -> str:
    rdf = dr.to_rdf(text, **kw)
    serialised, fmt = rdf.serialise()
    return dr.rdf_text_to_databook(serialised, fmt=fmt)


def test_round_trip_through_turtle():
    assert roundtrip_via_turtle(SAMPLE) == SAMPLE


#: SAMPLE with its Turtle as data. ``mode=printed`` marks it as something to read.
WITH_DATA = SAMPLE.replace("mode=printed", "mode=merged")


def test_round_trip_with_payload_graphs_goes_through_trig():
    rdf = dr.to_rdf(WITH_DATA, parse_payloads=True)
    text, fmt = rdf.serialise()
    assert fmt == "trig"
    assert dr.rdf_text_to_databook(text, fmt="trig") == WITH_DATA


def test_a_printed_block_gets_no_payload_graph():
    rdf = dr.to_rdf(SAMPLE, parse_payloads=True)
    assert rdf.payloads == {} and rdf.serialise()[1] == "turtle"


def test_an_rdf_1_2_payload_is_parsed_and_comes_back():
    text = (
        "<!-- databook:id: d -->\n```turtle\nVERSION \"1.2\"\n"
        "<urn:a> <urn:b> <urn:c> {| <urn:p> 1 |} .\n```\n"
    )
    rdf = dr.to_rdf(text, doc_iri="urn:x:12", parse_payloads=True)
    assert rdf.warnings == [] and list(rdf.payloads) == ["urn:x:12#d/graph"]
    trig, fmt = rdf.serialise()
    assert fmt == "trig" and dr.rdf_text_to_databook(trig, fmt="trig") == text


def test_rdf_that_only_rdflib_reads_still_loads():
    turtle = dr.to_rdf("a\n", doc_iri="urn:x:1").serialise()[0] + "\n<relative> <urn:p> 1 .\n"
    assert dr.rdf_text_to_databook(turtle, doc_iri="urn:x:1") == "a\n"


def test_payload_graph_holds_the_parsed_triples_and_is_linked():
    rdf = dr.to_rdf(WITH_DATA, parse_payloads=True)
    block = URIRef(f"{DOC}#core-data")
    graph_iri = rdf.graph.value(block, dr.DBK.graph)
    assert graph_iri == URIRef(f"{DOC}#core-data/graph")
    payload = rdf.payloads[str(graph_iri)]
    assert len(payload) == 1
    # the sparql and python blocks are not RDF and get no graph
    assert rdf.graph.value(URIRef(f"{DOC}#find-all"), dr.DBK.graph) is None


def test_bad_turtle_payload_is_a_warning_not_a_failure():
    text = "```turtle\nthis is not turtle\n```\n"
    rdf = dr.to_rdf(text, doc_iri="urn:x:bad", parse_payloads=True)
    assert rdf.payloads == {}
    assert len(rdf.warnings) == 1
    assert dr.from_rdf(rdf.graph).render() == text


def test_derived_triples_are_ignored_on_the_way_back():
    rdf = dr.to_rdf(SAMPLE)
    rdf.graph.set((URIRef(DOC), dr.DCTERMS.title, dr.Literal("Edited, and different")))
    assert dr.from_rdf(rdf.graph).render() == SAMPLE


def test_nasty_literal_content_survives():
    nasty = (
        'He said "hi" \\ and """triple""" quotes\n'
        "tab\there, unicode é 😀   and a trailing quote\"\n"
        "\\n is literal backslash-n\n"
    )
    source = (
        "---\nid: urn:x:n\n---\n\n"
        + nasty.strip("\n")
        + "\n\n```text\n"
        + nasty
        + "```\n"
    )
    assert roundtrip_via_turtle(source) == dr.parse(source).render()
    block = dr.parse(roundtrip_via_turtle(source)).blocks[0]
    assert block.source == nasty.rstrip("\n")


def test_non_rdf_blocks_round_trip_as_text():
    text = (
        "```python\ndef f(x):\n    return {'a': x}  # \"quoted\"\n```\n\n"
        "```json\n{\"a\": [1, 2, {\"b\": null}]}\n```\n\n"
        "```sparql\nSELECT * WHERE { ?s ?p \"\"\"x\"\"\" }\n```\n\n"
        "```c++\nint main() {}\n```\n"
    )
    assert roundtrip_via_turtle(text) == dr.parse(text).render()


def test_language_datatype_is_the_info_word():
    g = dr.to_rdf("```c++\nint x;\n```\n\n```\nplain\n```\n", doc_iri="urn:x:l").graph
    datatypes = sorted(str(o.datatype) for o in g.objects(None, dr.DBK.source))
    assert datatypes == [str(dr.LANG["c%2B%2B"]), str(dr.LANG.text)]


def test_fuzz_round_trip_is_stable():
    rng = random.Random(7)
    pieces = [
        "plain words", "# Heading", "```", "~~~", "<!-- note -->", "---", "\\", '"', '"""',
        "  indented", "| t | t |", "<urn:a> <urn:b> <urn:c> .", "- item", "é😀", "\t", "",
    ]
    infos = ["", "turtle", "sparql", "python", "json", "c++", "markdown"]
    for case in range(60):
        parts: list[str] = []
        if rng.random() < 0.7:
            parts.append(f"---\nid: urn:fuzz:{case}\ntitle: t{case}\n---")
        for n in range(rng.randint(0, 6)):
            if rng.random() < 0.5:
                parts.append("\n".join(rng.choice(pieces) for _ in range(rng.randint(1, 4))))
            else:
                header = []
                if rng.random() < 0.6:
                    header.append(f"<!-- databook:id: b{case}-{n} -->")
                if rng.random() < 0.3:
                    header.append("<!-- databook:label: lab -->")
                if rng.random() < 0.3:
                    header.append("<!-- mode=hidden cache=true -->")
                body_pieces = [x for x in pieces if x not in ("```", "~~~")]
                body = "\n".join(rng.choice(body_pieces) for _ in range(rng.randint(0, 3)))
                parts.append("\n".join([*header, f"````{rng.choice(infos)}", body, "````"]))
        text = "\n\n".join(parts) + "\n"
        try:
            book = dr.parse(text)
        except dr.DataBookParseError:
            continue
        canonical = book.render()
        assert dr.parse(canonical).render() == canonical, text
        assert roundtrip_via_turtle(text) == canonical, text


# --- from RDF: malformed input ---------------------------------------------------


def test_from_rdf_needs_exactly_one_document():
    with pytest.raises(dr.DataBookRdfError, match="exactly one"):
        dr.from_rdf(Graph())
    g = dr.to_rdf("a\n", doc_iri="urn:x:1").graph + dr.to_rdf("b\n", doc_iri="urn:x:2").graph
    with pytest.raises(dr.DataBookRdfError, match="found 2"):
        dr.from_rdf(g)
    assert dr.from_rdf(g, "urn:x:2").render() == "b\n"


def test_from_rdf_unknown_document():
    with pytest.raises(dr.DataBookRdfError, match="not a dbk:DataBook"):
        dr.from_rdf(Graph(), "urn:x:nope")


def test_from_rdf_refuses_a_looping_sequence():
    g = dr.to_rdf("a\n\n```x\n1\n```\n", doc_iri="urn:x:loop").graph
    head = g.value(URIRef("urn:x:loop"), dr.DBK.sequence)
    tail = g.value(head, RDF.rest)
    g.set((tail, RDF.rest, head))
    with pytest.raises(dr.DataBookRdfError, match="loops"):
        dr.from_rdf(g)


def test_from_rdf_refuses_two_sequences():
    g = dr.to_rdf("a\n", doc_iri="urn:x:two").graph
    g.add((URIRef("urn:x:two"), dr.DBK.sequence, RDF.nil))
    with pytest.raises(dr.DataBookRdfError, match="dbk:sequence"):
        dr.from_rdf(g)


def test_from_rdf_refuses_an_untyped_segment():
    g = dr.to_rdf("a\n", doc_iri="urn:x:t").graph
    for seg in list(g.subjects(RDF.type, dr.PROSE)):
        g.remove((seg, RDF.type, dr.PROSE))
    with pytest.raises(dr.DataBookRdfError, match="neither"):
        dr.from_rdf(g)


def test_from_rdf_refuses_a_segment_of_another_document():
    g = dr.to_rdf("a\n", doc_iri="urn:x:t").graph
    for seg in list(g.subjects(RDF.type, dr.PROSE)):
        g.remove((seg, dr.DBK.inDocument, None))
    with pytest.raises(dr.DataBookRdfError, match="inDocument"):
        dr.from_rdf(g)


# --- reading order out of a store ------------------------------------------------


def test_sequence_query_derives_the_index_from_the_list():
    rdf = dr.to_rdf(SAMPLE)
    rows = list(rdf.graph.query(dr.SEQUENCE_QUERY.replace("{doc}", DOC)))
    book = dr.parse(SAMPLE)
    expected = dr.segment_iris(book, DOC)
    assert [int(r["index"]) for r in rows] == list(range(len(expected)))
    assert [r["segment"] for r in rows] == expected


def test_describe_query_selects_exactly_what_from_rdf_reads():
    rdf = dr.to_rdf(SAMPLE, parse_payloads=True)
    store = Graph()
    for t in rdf.graph:
        store.add(t)
    other = dr.to_rdf("Other doc.\n\n```a\n1\n```\n", doc_iri="urn:x:other").graph
    for t in other:
        store.add(t)
    selected = store.query(dr.describe_query(DOC)).graph
    assert dr.from_rdf(selected, DOC).render() == SAMPLE
    assert not any("urn:x:other" in str(s) for s in selected.subjects())


# --- the project's own wizard DataBook (large, optional) -------------------------

WIZARD = Path(os.environ.get("DATABOOK_RDF_FIXTURE", "/home/claude/wizard-pack/intake-wizard-sketch.databook.md"))


@pytest.mark.skipif(not WIZARD.exists(), reason="large fixture not present")
def test_large_real_databook_round_trips():
    text = WIZARD.read_text(encoding="utf-8")
    book = dr.parse(text)
    canonical = book.render()
    assert dr.parse(canonical).render() == canonical
    assert roundtrip_via_turtle(text) == canonical
    assert [b.source for b in dr.parse(roundtrip_via_turtle(text)).blocks] == [
        b.source for b in book.blocks
    ]
