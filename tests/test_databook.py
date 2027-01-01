from __future__ import annotations

import pytest

from holonbridge.databook import Block, DataBook


def test_primary_graph_block_prefers_turtle():
    db = DataBook.parse("---\nid: x\n---\n\n```turtle\n<urn:a> <urn:b> <urn:c> .\n```\n")
    assert db.primary_graph_block().body.strip() == "<urn:a> <urn:b> <urn:c> ."


def test_primary_graph_block_accepts_turtle12():
    db = DataBook.parse("---\nid: x\n---\n\n```turtle12\n<urn:a> <urn:b> <urn:c> .\n```\n")
    assert db.primary_graph_block().lang == "turtle12"


def test_primary_graph_block_skips_non_rdf_blocks():
    db = DataBook.parse(
        "---\nid: x\n---\n\n```sparql\nSELECT * WHERE { ?s ?p ?o }\n```\n\n"
        "```turtle\n<urn:a> <urn:b> <urn:c> .\n```\n"
    )
    assert db.primary_graph_block().lang == "turtle"


def test_primary_graph_block_raises_when_none_found():
    db = DataBook.parse("---\nid: x\n---\nJust prose.\n")
    with pytest.raises(ValueError, match="no turtle"):
        db.primary_graph_block()


def test_named_graph_from_frontmatter():
    db = DataBook.parse("---\nid: x\ngraph:\n  named_graph: urn:ds:sensor-grid\n---\n")
    assert db.named_graph == "urn:ds:sensor-grid"


def test_named_graph_absent_is_none():
    db = DataBook.parse("---\nid: x\n---\n")
    assert db.named_graph is None


# --- older forms, samples, and documents with a fault ------------------------------

OLDER = """\
<script language="application/yaml">
---
id: urn:x:older
graph:
  named_graph: urn:ds:older
---
</script>

```turtle
<!-- databook:id: data -->
<!-- databook:label: The data -->
<urn:a> <urn:b> <urn:c> .
```
"""


def test_an_older_document_is_read_in_full():
    db = DataBook.parse(OLDER)
    block = db.primary_graph_block()
    assert (block.id, block.label, block.body) == ("data", "The data", "<urn:a> <urn:b> <urn:c> .")
    assert db.block("data") is block
    assert db.named_graph == "urn:ds:older"
    assert db.warnings and db.warnings[0].startswith("W_OLDER_FORM")


def test_a_current_document_has_no_warnings():
    assert DataBook.parse("---\nid: x\n---\n\n```turtle\n<urn:a> <urn:b> 1 .\n```\n").warnings == []


@pytest.mark.parametrize("mode", ["printed", "hidden", "reference"])
def test_a_sample_is_never_the_block_to_land(mode):
    text = (
        f"---\nid: x\n---\n\n<!-- databook:id: s -->\n<!-- mode={mode} -->\n"
        "```turtle\n<urn:sample> <urn:b> 1 .\n```\n"
    )
    db = DataBook.parse(text)
    with pytest.raises(ValueError, match="marked printed, hidden or reference"):
        db.primary_graph_block()
    with pytest.raises(ValueError, match="marked printed, hidden or reference"):
        db.block("s")
    after = DataBook.parse(text + "\n```turtle\n<urn:data> <urn:b> 1 .\n```\n")
    assert "urn:data" in after.primary_graph_block().body


def test_an_empty_block_is_never_landed():
    db = DataBook.parse("---\nid: x\n---\n\n<!-- databook:id: e -->\n```turtle\n\n```\n")
    with pytest.raises(ValueError, match="no turtle"):
        db.primary_graph_block()
    with pytest.raises(ValueError, match="empty"):
        db.block("e")


def test_an_unclosed_fence_at_the_end_does_not_stop_the_blocks_before_it():
    db = DataBook.parse(
        "---\nid: x\ngraph:\n  named_graph: urn:ds:g\n---\n\n```turtle\n<urn:a> <urn:b> 1 .\n```\n\n"
        "```turtle\n<urn:half> <urn:b>\n"
    )
    assert [b.body for b in db.blocks] == ["<urn:a> <urn:b> 1 ."]
    assert db.named_graph == "urn:ds:g"
    assert db.warnings[0].startswith("W_UNTERMINATED_FENCE")


def test_with_one_id_on_two_blocks_the_first_wins():
    fence = "<!-- databook:id: d -->\n```turtle\n<urn:%s> <urn:b> 1 .\n```\n"
    db = DataBook.parse("---\nid: x\n---\n\n" + fence % "one" + "\n" + fence % "two")
    assert "urn:one" in db.block("d").body
    assert db.warnings[0].startswith("W_DUPLICATE_ID")


def test_a_header_that_is_not_yaml_is_refused():
    with pytest.raises(ValueError, match="YAML"):
        DataBook.parse("---\na: b: c\n---\n\n```turtle\n<urn:a> <urn:b> 1 .\n```\n")


def test_render_makes_a_fence_longer_than_the_ones_inside():
    body = "```turtle\n<urn:a> <urn:b> 1 .\n```"
    text = DataBook({"id": "x"}, "Words.", [Block("markdown", body, "inner", "Example")]).render()
    assert text == (
        "---\nid: x\n---\n\nWords.\n\n<!-- databook:id: inner -->\n<!-- databook:label: Example -->\n"
        f"````markdown\n{body}\n````\n"
    )
    assert DataBook.parse(text).block("inner").body == body


def _blocks(*blocks: str) -> DataBook:
    return DataBook.parse("---\nid: x\n---\n\n" + "\n\n".join(blocks) + "\n")


def test_the_rdf_blocks_that_are_not_landed_are_named():
    t = "<urn:a> <urn:b> <urn:c> ."
    db = _blocks(
        f"<!-- databook:id: nodes -->\n```turtle\n{t}\n```",
        f"<!-- databook:id: effects -->\n```turtle12\n{t}\n```",
        f"```trig\n{t}\n```",
        f"<!-- databook:id: shapes -->\n```shacl\n{t}\n```",
        "```sparql\nASK {}\n```",
        "```turtle\n```",
        f"<!-- mode=printed -->\n```turtle\n{t}\n```",
    )
    assert db.left_out(db.primary_graph_block()) == (
        "W_BLOCKS_NOT_LANDED: only nodes (turtle) was landed, "
        "not effects (turtle12), a block with no id (trig), shapes (shacl)"
    )


def test_nothing_is_said_when_the_only_rdf_block_is_landed():
    db = _blocks("```turtle\n<urn:a> <urn:b> <urn:c> .\n```", "```sparql\nASK {}\n```")
    assert db.left_out(db.primary_graph_block()) is None
