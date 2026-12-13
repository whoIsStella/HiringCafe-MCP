"""Use captured-format fixtures. No user credentials or network needed."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from unittest.mock import call, patch

from hiringcafe_cli.http_client import HireCafeHTTPError

from hiringcafe_mcp import server
from hiringcafe_mcp.cache import ReadCache
from hiringcafe_mcp.operations import Bucket, Metrics


def listings(size, total=90):
    return f"## HiringCafe job results (showing {size} of {total} matches)\n" + "\n".join(
        f"### [Engineer {i}](https://example.com/job/{i}?ref=fixture&lang=en)\n"
        f"**Company {i}**\n- **Job ID:** job-{i}\n- **Location:** San Francisco"
        for i in range(size)
    )


class PublicReads(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.enterContext(patch.object(server, "_reads", ReadCache()))
        self.enterContext(patch.object(server, "_public", Bucket(30, 1, lambda: self.now)))
        self.enterContext(patch.object(server, "metrics", Metrics()))
        self.request = self.enterContext(patch("hiringcafe_mcp.reader.WebClient.call_mcp_tool"))

    def test_25_unique_listings_one_read_then_detail_at_rank_25(self):
        self.request.side_effect = [
            listings(25),
            "# [Engineer 24](https://example.com/job/24)\n- **Job ID:** job-24\n"
            "## Full description\nAn example.",
        ]
        with patch("hiringcafe_mcp.cli.subprocess.run") as process:
            result = server.search_jobs("--help")["result"]
            self.request.assert_called_once_with("search_jobs", {"search": "--help", "limit": 25})
            self.assertEqual([j["id"] for j in result["jobs"]], [f"job-{i}" for i in range(25)])
            self.assertEqual(
                result["jobs"][-1]["hiringCafeUrl"],
                "https://example.com/job/24?ref=fixture&lang=en",
            )
            self.assertEqual(result["returned_jobs"], 25)
            self.assertTrue(result["truncated"])
            self.assertEqual(result["totalCount"], 90)
            self.assertFalse(result["paginationSupported"])
            self.assertEqual(server.show_job("job-24")["job"]["description"], "An example.")
            self.request.assert_called_with("get_job_details", {"job_id": "job-24"})
            process.assert_not_called()

    def test_smaller_limits_are_separate_cache_entries(self):
        self.request.side_effect = [listings(1), listings(25), listings(1)]
        for n in (1, 25, 1, 25):
            self.assertEqual(server.search_jobs("test", limit=n)["result"]["returned_jobs"], n)
        self.assertEqual(server.count_jobs("test")["count"], 90)
        self.assertEqual(
            self.request.call_args_list,
            [call("search_jobs", {"search": "test", "limit": n}) for n in (1, 25, 1)],
        )

    def test_rejects_scope_expansion_and_inconsistent_envelopes(self):
        for limit in (0, -1, 26, True, 1.5, "25", None):
            self.assertFalse(server.search_jobs("test", limit=limit)["ok"])
        self.request.assert_not_called()
        self.request.side_effect = [listings(5), listings(1).replace("showing 1", "showing 3")]
        for n in (2, 10):
            self.assertFalse(server.search_jobs("test", limit=n)["ok"])

    def test_rate_limit_pauses_uncached_requests_and_recovers(self):
        self.request.side_effect = [listings(1), HireCafeHTTPError("public", 429), listings(2)]
        server.search_jobs("cached")
        self.assertEqual(server.search_jobs("new")["retry_after"], 30)
        self.now = 12
        self.assertEqual(server.count_jobs("other")["retry_after"], 18)
        self.assertEqual(server.search_jobs("cached")["result"]["returned_jobs"], 1)
        self.assertEqual(self.request.call_count, 2)
        self.now = 30
        self.assertEqual(server.search_jobs("new")["result"]["returned_jobs"], 2)

    def test_diagnostics_and_alert_do_not_echo_user_data(self):
        self.request.side_effect = [ValueError("sensitive")] * 4 + [listings(1)]
        with self.assertLogs("hiringcafe_mcp.operations", level="WARNING") as logs:
            for n in range(4):
                self.assertNotIn("sensitive", json.dumps(server.search_jobs(f"sensitive {n}")))
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("sensitive", str(logs.output))
        server.search_jobs("recovered")
        summary = server.metrics.snapshot()
        self.assertNotIn("sensitive", json.dumps(summary))
        self.assertEqual(summary["counts"]["upstream_failures"], 4)
        self.assertEqual(summary["consecutive_upstream_failures"], 0)

    def test_zero_and_exact_match_counts(self):
        self.request.side_effect = ["No jobs matched that search on HiringCafe.", listings(11, 11)]
        for n in (0, 11):
            result = server.search_jobs(f"test{n}")["result"]
            self.assertEqual(result["returned_jobs"], n)
            self.assertFalse(result["truncated"])


class OperationTests(unittest.TestCase):
    def test_shared_limit_under_contention_and_refill(self):
        now = [0.0]
        limit = Bucket(10, 2, lambda: now[0])
        with ThreadPoolExecutor(max_workers=16) as pool:
            delays = list(pool.map(lambda _: limit.delay(), range(100)))
        self.assertEqual(delays.count(0), 10)
        self.assertEqual(delays.count(1), 90)
        now[0] = 0.5
        self.assertEqual([limit.delay(), limit.delay()], [0, 1])

    def test_metrics_stay_bounded(self):
        m = Metrics()
        for _ in range(300):
            m.elapsed(monotonic(), False)
        for event in ["cache_hits", "cache_hits", "cache_misses"]:
            m.add(event)
        snapshot = m.snapshot()
        self.assertEqual(snapshot["latency_samples"], 256)
        self.assertEqual(snapshot["counts"]["reads"], 300)
        self.assertAlmostEqual(snapshot["cache_hit_ratio"], 2 / 3, places=4)
