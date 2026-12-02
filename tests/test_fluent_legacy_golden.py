"""Contract test: with no holon named, the fluent write path sends the queries it always did.

``tests/data/legacy_fluent_queries.json`` was captured before the fluent path learnt about
catalogued holons (Phase 4): every select, update, construct and graph read of a Set, a prior-value
read and a two-fluent transaction, ungated, gated and with the holder gate scope. Queries are
compared whitespace-collapsed, with timestamps and scratch tokens masked, which is identical for
SPARQL.
"""

from __future__ import annotations

import json
from pathlib import Path

from ._fluent_golden import capture

DATA = Path(__file__).parent / "data" / "legacy_fluent_queries.json"


async def test_the_legacy_fluent_path_is_unchanged():
    golden = json.loads(DATA.read_text())
    got = await capture()
    assert set(got) == set(golden)
    for name in golden:
        assert [k for k, _ in got[name]] == [k for k, _ in golden[name]], name
        for i, ((_, new), (_, old)) in enumerate(zip(got[name], golden[name])):
            assert new == old, f"{name} step {i}"
