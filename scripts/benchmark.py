"""Measure the local server using synthetic listings, without contacting HiringCafe."""

import asyncio
import json
import math
import os
import resource
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from smoke_stdio import check

from hiringcafe_mcp import server
from hiringcafe_mcp.cache import ReadCache
from hiringcafe_mcp.cli import _command
from hiringcafe_mcp.operations import metrics

LISTINGS = "## HiringCafe job results (showing 25 of 100 matches)\n" + "\n".join(
    f"### [Role {n}](https://example.org/jobs/{n})\n**Example {n}**\n- **Job ID:** job-{n}"
    for n in range(25)
)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def timed(fn):
    start = time.perf_counter()
    result = fn()
    return (time.perf_counter() - start) * 1000, result


def summarize(samples):
    return {
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 3),
    }


def exercise_pool():
    """Fill both slots, force backpressure, release and verify recovery."""
    ready = [Event(), Event()]
    release = Event()

    def wait_for_reply(_name, params):
        ready[int(params["search"])].set()
        require(release.wait(10), "fixture timeout")
        return LISTINGS

    with (
        patch("hiringcafe_mcp.reader.WebClient.call_mcp_tool", side_effect=wait_for_reply),
        ThreadPoolExecutor(max_workers=32) as pool,
    ):
        owners = [pool.submit(server.search_jobs, str(n)) for n in range(2)]
        try:
            require(all(e.wait(5) for e in ready), "two readers must start")
            busy = list(pool.map(server.search_jobs, [f"other-{n}" for n in range(100)]))
            require(all(r.get("retry_after") == 5 for r in busy), "load was not bounded")
            joined = [pool.submit(server.search_jobs, "0") for _ in range(24)]
            deadline = time.monotonic() + 5
            while metrics.snapshot()["counts"].get("coalesced", 0) < 24:
                require(time.monotonic() < deadline, "duplicate reads did not coalesce")
                time.sleep(0.005)
        finally:
            release.set()
        require(
            all(f.result()["result"]["returned_jobs"] == 25 for f in owners + joined),
            "lost results",
        )
    require(not server._reads.pending, "pending work leaked")
    return {"busy": len(busy), "coalesced": len(joined)}


def main():
    from argparse import Namespace
    from pathlib import Path

    require(sys.platform.startswith("linux"), "Memory measurements require Linux")
    params = Namespace(
        executable=str(Path(sys.executable).with_name("hiringcafe-mcp")),
        expect_version=None,
        live_query=None,
        saved_jobs=False,
    )
    # The child only initializes and lists tools. No account or search is accessed.
    asyncio.run(check(params))
    cli = [
        timed(
            lambda: subprocess.run(
                [*_command(), "--version"],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                timeout=10,
                env={"PATH": os.environ["PATH"]},
            )
        )[0]
        for _ in range(5)
    ]
    server._reads = ReadCache()
    overload = exercise_pool()
    with patch("hiringcafe_mcp.reader.WebClient.call_mcp_tool", return_value=LISTINGS) as reads:
        uncached = []
        for n in range(20):
            ms, result = timed(lambda n=n: server.search_jobs(f"fixture-{n}"))
            require(result["result"]["returned_jobs"] == 25, "failed to recover from contention")
            uncached.append(ms)

        def hit(_index):
            ms, result = timed(lambda: server.search_jobs("fixture-0"))
            require(result["result"]["returned_jobs"] == 25, "cache failure")
            return ms

        with ThreadPoolExecutor(max_workers=32) as pool:
            hits = list(pool.map(hit, range(1000)))
        require(reads.call_count == 20, "a cache hit repeated upstream work")
    require(server._reads.size <= server._reads.max_bytes, "cache over budget")
    print(
        json.dumps(
            {
                "fixture": "25 synthetic listings, no upstream network",
                "worker_threads": 32,
                "uncached": summarize(uncached),
                "cached_1000": summarize(hits),
                "cli_version_5": summarize(cli),
                "overload": overload,
                "peak_process_rss_mib": round(
                    resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2
                ),
                "cache_bytes": server._reads.size,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
