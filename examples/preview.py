"""Produce an offline example with illustrative answers. This makes no model calls."""

import sys
from pathlib import Path

from workflows.viewer import export

nodes = [
    dict(
        name="base",
        status="ready",
        depth=0,
        context="An all-day event has an inclusive start date and an exclusive end date. July 18 through July 20 shows up on three days.",
    ),
    dict(
        name="diagnosis",
        status="complete",
        depth=1,
        prompt="Which boundary is wrong?",
        text="The renderer may be treating the end date as inclusive. Check the loop that builds calendar cells.",
    ),
    dict(
        name="test-cases",
        status="complete",
        depth=1,
        prompt="Find a case where duration arithmetic fails.",
        text="An event lasting one calendar day can be only 23 hours when clocks move forward. Test with a local midnight boundary.",
    ),
    dict(
        name="deep-dive",
        status="complete",
        depth=2,
        prompt="What should we preserve during the conversion?",
        text="The import library can represent timestamps in UTC. Keep all-day values as local dates. Increment one calendar day at a time. Stop before the exclusive end date.",
    ),
    dict(
        name="revised",
        status="complete",
        depth=3,
        prompt="Use the two findings to revise the original diagnosis.",
        text="Compare calendar dates directly. For July 18 to July 20 the renderer must create exactly two cells, July 18 and July 19. Add a test across a clock change.",
    ),
]
edges = [
    {"from": "base", "to": "diagnosis", "kind": "fork"},
    {"from": "base", "to": "test-cases", "kind": "fork"},
    {"from": "test-cases", "to": "deep-dive", "kind": "fork"},
    {"from": "diagnosis", "to": "revised", "kind": "fork"},
    {
        "from": "deep-dive",
        "to": "revised",
        "kind": "evidence",
        "quote_count": 2,
        "quotes": ["Keep all-day values as local dates.", "Stop before the exclusive end date."],
    },
]
data = dict(
    demo=True,
    nodes=nodes,
    edges=edges,
    focus="deep-dive",
    limits={"tokens": 16384},
    reserved_tokens=4096,
)
if __name__ == "__main__":
    print(export(data, Path(sys.argv[1])))
