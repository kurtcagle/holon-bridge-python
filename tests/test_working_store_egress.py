"""Nothing that ``refuse_egress`` lets through makes Oxigraph fetch an address.

Each text here is also run on Oxigraph without the check, against a server on this machine that
counts requests. So a case that stopped fetching, because Oxigraph changed, shows up as a failure
and not as a test that proves nothing.
"""

from __future__ import annotations

import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

ox = pytest.importorskip("pyoxigraph")

from holonbridge.working_store import WorkingStoreError, refuse_egress  # noqa: E402

PREFIXES = "PREFIX : <{url}> PREFIX ex: <{url}> "
CALL = "SERVICE <{url}x> {{ ?a ?b ?c }}"


@pytest.fixture(scope="module")
def outside():
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(500)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/", hits
    server.shutdown()
    server.server_close()


def fetches(text, hits, *, update):
    store = ox.Store()
    store.update("INSERT DATA { <urn:s> <urn:p> 1, 'a>b' . <urn:s> <urn:it's> 2 }")
    hits.clear()
    try:
        store.update(text) if update else list(store.query(text))
    except (SyntaxError, ValueError, OSError, RuntimeError):
        pass
    return bool(hits)


def passes(text, *, update):
    try:
        refuse_egress(text, update=update)
    except WorkingStoreError as exc:
        assert exc.code == "no_network_access"
        return False
    return True


@pytest.mark.parametrize(
    "text",
    [
        "SELECT * {{ " + CALL + " }}",
        # a comment ends at a carriage return too
        "# c\rSELECT * {{ " + CALL + " }}",
        "SELECT * {{ # c\r" + CALL + "\n }}",
        # no space is needed after a keyword, so a prefix can hide one
        PREFIXES + "SELECT * {{ SERVICE:a {{ ?a ?b ?c }} }}",
        PREFIXES + "SELECT * {{ SERVICEex:a {{ ?a ?b ?c }} }}",
        PREFIXES + "SELECT * {{ serviceSilentex:a {{ ?a ?b ?c }} }}",
        PREFIXES + "PREFIX SERVICE: <urn:x> SELECT * {{ SERVICE:a {{ ?a ?b ?c }} }}",
        # a less-than sign is not the start of an IRI
        "SELECT * {{ FILTER(1<2)SERVICE#>\n<{url}x> {{ ?a ?b ?c }} }}",
        "SELECT * {{ FILTER(1<2)?s?p'a>b' " + CALL + " }}",
        # an escaped quote or hash in a name starts neither a string nor a comment
        PREFIXES + "SELECT * {{ OPTIONAL {{ ?s ex:it\\'s ?o }} " + CALL + " }}",
        PREFIXES + "SELECT * {{ OPTIONAL {{ ?s ex:a\\#b ?o }} " + CALL + " }}",
        # quotes inside longer quotes
        "SELECT * {{ OPTIONAL {{ ?s ?p '''a'b''' }} " + CALL + " }}",
        'SELECT * {{ OPTIONAL {{ ?s ?p """a""b""" }} ' + CALL + " }}",
        "SELECT * {{ OPTIONAL {{ ?s ?p '\\'' }} " + CALL + " }}",
        "SELECT * {{ OPTIONAL {{ ?s <urn:it's> ?o }} " + CALL + " }}",
    ],
)
def test_a_query_that_would_fetch_is_refused(outside, text):
    url, hits = outside
    text = text.format(url=url)
    assert fetches(text, hits, update=False), "this text no longer proves anything"
    assert not passes(text, update=False)


@pytest.mark.parametrize(
    "text",
    [
        "LOAD <{url}x>",
        "# c\rLOAD <{url}x>",
        PREFIXES + "LOAD:a",
        PREFIXES + "LOADex:a INTO GRAPH:b",
        PREFIXES + "LOADSILENTex:a",
        PREFIXES + "DELETE WHERE {{ ?s <urn:it's> ?o }} ;LOAD:a",
        "INSERT {{ ?a ?b ?c }} WHERE {{ # c\r" + CALL + " }}",
        PREFIXES + "INSERT {{ ?a ?b ?c }} WHERE {{ SERVICE:a {{ ?a ?b ?c }} }}",
    ],
)
def test_an_update_that_would_fetch_is_refused(outside, text):
    url, hits = outside
    text = text.format(url=url)
    assert fetches(text, hits, update=True), "this text no longer proves anything"
    assert not passes(text, update=True)


def test_random_queries_that_would_fetch_are_refused(outside):
    url, hits = outside
    rng = random.Random(7)
    gaps = ["", "", " ", "\n", "\r", "# c\n", "# c\r", "#'\r", "#>\n", '# "\n', "# )\n"]
    terms = ["1", "?o", "'>'", "'a'", "'''c'd'''", '"""e"f"""', "'\\''", "<urn:x>", "<urn:a'b>",
             "ex:it\\'s", "ex:a\\#b", ":", "true"]

    def pick(*options):
        return rng.choice(options)

    def expression(depth=0):
        if depth > 2 or rng.random() < 0.4:
            return rng.choice(terms)
        if rng.random() < 0.3:
            return f"({expression(depth + 1)})"
        return expression(depth + 1) + pick("<", " < ", "<=", ">", "=", "&&") + expression(depth + 1)

    def around():
        return pick(
            ["FILTER(", "COALESCE(", expression(), ",true)", "||true)"],
            ["BIND(", expression(), " AS ", f"?b{rng.randrange(10**9)}", ")"],
            ["OPTIONAL", "{", "?s", pick("<urn:p>", "<urn:it's>", "ex:it\\'s"), pick("?q", "'a>b'"), "}"],
            ["?s", "?p", "?o", pick(".", "")],
        )

    fetched = 0
    for _ in range(1500):
        body = [*around(), *around(), "SERVICE", pick(f"<{url}x>", ":a", "ex:a"), "{", "?a ?b ?c", "}", *around()]
        text = PREFIXES.format(url=url) + "SELECT * {" + "".join(
            part + (rng.choice(gaps) if rng.random() < 0.7 else " ") for part in body
        ) + "}"
        if fetches(text, hits, update=False):
            fetched += 1
            assert not passes(text, update=False), text
    assert fetched > 500


@pytest.mark.parametrize(
    "text",
    [
        "PREFIX load: <urn:LOAD#> SELECT * { load:a load:LOAD $load ; ?p 'LOAD' }",
        "SELECT * { FILTER(?service < 2) ?s ex:service 'a service' } # SERVICE",
        "SELECT * { VALUES (?a ?b) { (<http://x/a#service> <http://x/(b)>) } }",
        "SELECT * { ?r ?p <<( <urn:a#b> <urn:p> 'a service (x)' )>> }",
        "SELECT * { ?s ?p <urn:service#(x)> , 'it\\'s a service' }",
        "SELECT * { VALUES (?a ?b) { (<urn:a> 'in service') } }",
    ],
)
def test_ordinary_queries_that_mention_the_words_pass(text):
    assert passes(text, update=False)


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("PREFIX service: <urn:s#> SELECT * { ?s service:name ?n }", "rename the prefix"),
        ("SELECT * { VALUES (?a ?b) { (1 <urn:a#b>) } ?s ?p 'service' }", "less-than sign"),
        ("SELECT * { ?s ?p ?o FILTER((?o<3)&&(?o>1)) ?s ?q 'service' }", "less-than sign"),
    ],
)
def test_what_cannot_be_told_apart_is_refused_with_a_way_out(text, hint):
    with pytest.raises(WorkingStoreError) as exc:
        refuse_egress(text, update=False)
    assert hint in exc.value.message
