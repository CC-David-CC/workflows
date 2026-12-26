"""Run the branch harness with the local workflow-turn peer. No model access."""

import argparse
import asyncio
import json
import resource
import sys
import tempfile
import time
from pathlib import Path

from peer import peer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workflows import live  # noqa: E402
from workflows.branches import Branches, Capacity, Job  # noqa: E402
from workflows.runtime import open_run  # noqa: E402


def stress(root, count, depth, workers, cache):
    start = time.monotonic()
    active = high = 0

    async def dispatch(*args, **kw):
        nonlocal high, active
        active += 1
        high = max(high, active)
        try:
            return await live.exchange(*args, **kw)
        finally:
            active -= 1

    limits = Capacity(branches=count, outputs=count * 32, requests=count, parallel=workers)
    with peer(root) as trace, open_run(root / "state") as run:
        run.prepare("One immutable text anchor")
        base = run.parent("base")
        tree = Branches(run, limits, cache=cache, exchange=dispatch)
        tree.submit(
            Job(
                name=f"job{i}",
                prompt="One bounded answer",
                max_tokens=32,
                parent=f"job{i - 1}" if i % depth else "base",
            )
            for i in range(count)
        )
        summary = asyncio.run(tree.execute())
        finish = time.monotonic()
        assert summary["states"] == {"complete": count} and 0 < high <= workers
        assert summary["held_outputs"] == count * 32 and not summary["pending_receipts"]
        assert run.parent("base") == base
        before = tree._load.cache_info()
        tree.evict()
        ids = [tree.result(f"job{i}")["head"] for i in range(count)]
        assert len({h["thread"] for h in ids}) == len({h["turn"] for h in ids}) == count
        receipts = {row["thread"]: row for row in trace.rows}
        assert len(receipts) == count + 1
        for i, head in enumerate(ids):
            expected = ids[i - 1] if i % depth else base
            assert receipts[head["thread"]]["parent"] == expected
    with open_run(root / "state") as run:
        tree = Branches(run, limits, cache=0, exchange=dispatch)
        assert asyncio.run(tree.execute()) == summary
        assert tree.result(f"job{count - 1}")["head"] == ids[-1]
    return dict(
        transport="local stdio peer",
        jobs=count,
        depth=depth,
        parallel_limit=workers,
        peak_concurrent_helpers=high,
        execution_seconds=round(finish - start, 3),
        eviction_and_reopen_seconds=round(time.monotonic() - finish, 3),
        cached_records=before.currsize,
        max_records=cache,
        distinct_turns=len(ids),
        parent_links_checked=count,
        provider_calls=0,
        peak_driver_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--depth", type=int, default=1)
    parser.add_argument("--parallel", type=int, default=8)
    parser.add_argument("--cache", type=int, default=4)
    args = parser.parse_args()
    if not __debug__ or not 1 <= args.depth <= args.count <= 1000:
        parser.error("Use enabled assertions and 1 <= depth <= count <= 1000")
    with tempfile.TemporaryDirectory() as path:
        print(json.dumps(stress(Path(path), args.count, args.depth, args.parallel, args.cache)))
