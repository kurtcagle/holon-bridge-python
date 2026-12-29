"""``holonbridge.sparql_text``: which graphs a text reaches, as Jena reads it.

The table of texts was compared with Jena 6.2.0's own parser, as were several hundred thousand
random ones; ``test_graph_permissions.py`` runs the ones that got past the old check for real.
"""

from __future__ import annotations

import time

import pytest

from holonbridge.acl import analyse_graph_refs, why_unreadable
from holonbridge.sparql_text import Unreadable, fits_iri, graph_use, plain_iri, tokens
from holonbridge.touched import turtle_subjects, update_unreadable

G = "<urn:g>"
P = "PREFIX ex: <urn:ex:> "


@pytest.mark.parametrize("text, refs", [
    (f"SELECT*FROM{G}{{?s?p?o}}", {"urn:g"}),
    (P + "SELECT * { GRAPH ex:a.b { ?s ?p 1.0 } . ?s ?p ex:c. }", {"urn:ex:a.b"}),
    (P + r"SELECT * { GRAPH ex:a\-b {} GRAPH ex:%41 {} GRAPH ex: {} }", {"urn:ex:a-b", "urn:ex:%41", "urn:ex:"}),
    ("PREFIX : <urn:a:> SELECT * { GRAPH :x {} }", {"urn:a:x"}),
    ("PREFIX e: <urn:1:> PREFIX e: <urn:2:> SELECT * { GRAPH e:x {} }", {"urn:2:x"}),
    ("BASE <http://h.example/a/b> SELECT * { GRAPH <c> {} GRAPH <#d> {} GRAPH <> {} }",
     {"http://h.example/a/c", "http://h.example/a/b#d", "http://h.example/a/b"}),
    ("BASE <urn:a:b> SELECT * { GRAPH <urn:g> {} }", {"urn:g"}),
    ("BASE <x/> SELECT * { GRAPH <http://h.example/g> {} }", {"http://h.example/g"}),
    (f"SELECT * {{ ?s ?p 1GRAPH {G} {{}} }}", {"urn:g"}),
    (f"SELECT * {{ ?s ?p '#'GRAPH {G} {{}} }}", {"urn:g"}),
    (f"SELECT * {{ ?s ?p '''it's # '''GRAPH {G} {{}} }}", {"urn:g"}),
    (f"SELECT * {{ # <\nGRAPH {G} {{}} }}", {"urn:g"}),
    (f"SELECT * {{ # x\r\nGRAPH {G} {{}} }}", {"urn:g"}),
    (f"SELECT * {{ FILTER (?a < 3 && ?b > 2) GRAPH {G} {{}} }}", {"urn:g"}),
    ("SELECT * { ?s <urn:p#GRAPH> 'GRAPH <urn:x> {}' ; ?GRAPH ?FROM . # GRAPH <urn:x> {}\n }", set()),
    (f"SELECT * {{ << ?s ?p ?o >> ?q 'x'@en--ltr {{| ?a ?b |}} GRAPH {G} {{}} }}", {"urn:g"}),
    (f"WITH {G} DELETE {{ ?s ?p ?o }} USING NAMED <urn:u> WHERE {{ ?s ?p ?o }}", {"urn:g", "urn:u"}),
])
def test_every_graph_named_is_seen(text, refs):
    assert graph_use(text).refs == refs


@pytest.mark.parametrize("text", [
    f"SELECT * {{ # x\rGRAPH {G} {{}}\n }}",
    f"SELECT * {{ ?s ?p trueGRAPH {G} {{}} }}",
    f"DROPSILENTGRAPH{G}",
    "SELECT * { GRAPH <g> {} }",
    "SELECT * { GRAPH <_:b> {} }",
    "SELECT * { GRAPH ex:a {} }",
    "SELECT * { GRAPH <http:/a> {} }",
    "SELECT * { GRAPH <http://h.example/a/../b> {} }",
    "SELECT * { GRAPH <urn:a//> {} }",
    r"SELECT * { GRAPH <urn:\u0061> {} }",
    "PREFIX e: <http://h.example/a/../> SELECT * { GRAPH e:b {} }",
    "BASE <urn:a/b> SELECT * { GRAPH <urn:g> {} }",
    "BASE <x/> SELECT * { GRAPH <urn:g> {} }",
    "BASE <urn:a:b> SELECT * { GRAPH <urn:> {} }",
    "BASE <http://h.example/a?b/c> SELECT * { GRAPH <d> {} }",
    f"SELECT * {{ FILTER (?a <?b\"x>\") GRAPH {G} {{}} }}",
    f"SELECT * {{ ?s ?p 'a\\q' GRAPH {G} {{}} }}",
    f"SELECT * {{ ?s ?p '''a' GRAPH {G} {{}} }}",
    f"SELECT * {{ ?s ?p 'x'@en--up GRAPH {G} {{}} }}",
    f"\ufeffSELECT * {{ GRAPH {G} {{}} }}",
    f"SELECT * {{\x0bGRAPH {G} {{}} }}",
])
def test_what_two_readers_could_read_differently_is_refused(text):
    with pytest.raises(Unreadable):
        graph_use(text)
    assert analyse_graph_refs(text) is None
    assert why_unreadable(text).startswith(": ")


def test_a_refusal_never_quotes_the_text():
    """Refusals are written to the audit log, which holds no query text."""
    for text in ("SELECT * { ?s ?p SECRETWORD }", "SELECT * { GRAPH <SECRETWORD> {} }",
                 "SELECT * { GRAPH SECRETWORD:x {} }", "SELECT * { ?s ?p 'x'@en--SECRETWORD }"):
        assert "SECRETWORD" not in why_unreadable(text) != ""


@pytest.mark.parametrize("text, field", [
    ("DROP ALL", "dynamic"), ("CLEAR SILENT NAMED", "dynamic"), ("MOVE ALL TO <urn:g>", "dynamic"),
    ("SELECT * { GRAPH$g {} }", "dynamic"), ("COPY <urn:g> TO DEFAULT", "default_write"),
    ("INSERT DATA { GRAPH <urn:g> { } . <urn:a> <urn:b> 1 }", "default_write"),
    ("DELETE { ?s ?p ?o } WHERE {}", "default_write"), ("LOAD <urn:x>", "default_write"),
    ("WITH <urn:g> DELETE {?s ?p ?o} WHERE {} ; INSERT {?s ?p ?o} WHERE {}", "default_write"),
    ("LOAD SILENT <urn:x> INTO GRAPH <urn:g>", "load"), ("ASK { SERVICE SILENT ?x {} }", "service"),
    ("DESCRIBE <urn:x>", "describe"), ("VERSION '1.2' ASK {}", "rdf12"),
])
def test_what_no_graph_name_covers_is_flagged(text, field):
    assert getattr(graph_use(text), field) is True


@pytest.mark.parametrize("text, field", [
    ("INSERT DATA { GRAPH <urn:g> { <urn:a> <urn:b> 1 } . }", "default_write"),
    ("WITH <urn:g> DELETE {?s ?p ?o} INSERT {?s ?p ?o} WHERE {}", "default_write"),
    ("DESCRIBE <urn:x> FROM NAMED <urn:g>", "describe"),
    ("SELECT * { ?s <urn:SERVICE> 'SERVICE' }", "service"),
])
def test_and_nothing_else_is(text, field):
    assert getattr(graph_use(text), field) is False


def test_wholesale_operations_are_seen_in_rdf_12_text():
    """rdflib cannot read RDF 1.2, so for such a text this reader stands alone."""
    text = ("INSERT DATA { GRAPH <urn:g> { <urn:a> <urn:b> <<( <urn:a> <urn:b> <urn:c> )>> } } ;"
            " MOVE <urn:x> TO GRAPH <urn:y> ; DROP GRAPH <urn:z>")
    found = analyse_graph_refs(text)
    assert found.refs == {"urn:g"} and found.replace_refs == {"urn:x", "urn:y", "urn:z"}


@pytest.mark.parametrize("iri, plain", [
    ("urn:a:b", True), ("http://h.example", True), ("http://h.example/a//b/", True), ("urn:x:https://h/a", True),
    ("http://h.example/a?b/../c", True), ("https://h.example/a.b/..c#../d", True), ("file:///a", True),
    ("a", False), ("", False), ("//h/a", False), ("_:b", False), ("http:a", False), ("http:/a", False),
    ("http://h.example/./a", False), ("http://h.example/a/..", False), ("urn:a/../b", False),
    ("http://h.example/a//", False), ("urn:a b", False), ("urn:a>", False), ("urn:a\\u0062", False),
])
def test_plain_iri(iri, plain):
    assert plain_iri(iri) is plain


def test_fits_iri():
    assert fits_iri("FI") and fits_iri("") and not any(map(fits_iri, ("a b", "a>", "a\n", 'a"')))


@pytest.mark.parametrize("text", ["a." * 100_000, "a" * 200_000, "<a" * 100_000, "a:." * 70_000, "'" * 200_000,
                                  '"""' + '\\"' * 100_000, "1." * 100_000, "@a-" * 70_000])
def test_a_long_odd_text_takes_no_longer_than_an_ordinary_one(text):
    started = time.perf_counter()
    try:
        list(tokens(text))
    except Unreadable:
        pass
    assert time.perf_counter() - started < 5


# --- the structural freeze reads the same way ------------------------------------------------


def test_turtle_that_rdflib_and_jena_read_differently_has_unknown_subjects():
    assert turtle_subjects("<urn:a> <urn:p> 1 . # x\r\n<urn:b> <urn:p> 1 .") == {"urn:a", "urn:b"}
    assert turtle_subjects("<urn:a> <urn:p> 1 . # x\r<urn:b> <urn:p> 1 .") is None
    assert turtle_subjects("<https://h.example/x/../b> <urn:p> 1 .") is None


def test_an_update_whose_subjects_cannot_be_told_says_so():
    assert not update_unreadable("INSERT DATA { GRAPH <urn:g> { <urn:a> <urn:p> 1 } }")
    assert not update_unreadable("CLEAR GRAPH <urn:g>")
    assert update_unreadable("INSERT DATA { GRAPH <urn:g> { <https://h.example/x/../b> <urn:p> 1 } }")
    assert update_unreadable("INSERT DATA { GRAPH <urn:g> { <urn:a> <urn:p> <<( <urn:a> <urn:b> 1 )>> } }")
