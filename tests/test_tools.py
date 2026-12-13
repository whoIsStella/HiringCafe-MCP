"""Regression cases for the public MCP contract and the pinned CLI's JSON mode."""

import json
import os
import secrets
import subprocess
import unittest
from unittest.mock import call, patch

from hiringcafe_mcp import server
from hiringcafe_mcp.cache import ReadCache
from hiringcafe_mcp.cli import HiringCafeError, run_json
from hiringcafe_mcp.operations import Bucket


def page(number, ids, last=False):
    return {
        "version": 1,
        "query": {"searchState": {"searchQuery": "engineer"}, "page": number},
        "result": {
            "page": number,
            "isLastPage": last,
            "totalCount": 100,
            "pageSize": 40,
            "jobs": [
                {
                    "id": str(i),
                    "title": "Engineer",
                    "description": "x" * 10_000,
                    "url": f"https://example.org/jobs/{i}?via=search",
                }
                for i in ids
            ],
        },
    }


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("hiringcafe_mcp.server._public", Bucket(30, 1)))
        self.enterContext(patch("hiringcafe_mcp.http._requests", Bucket(60, 2)))
        self.cache = ReadCache()
        self.enterContext(patch.object(server, "_reads", self.cache))
        self.cli = self.enterContext(patch.object(server, "read"))

    def test_only_supported_page_and_exact_public_links(self):
        envelope = page(0, range(10))
        link = "https://hiringcafe.com/job/exact-id?utm_source=test&via=mcp"
        envelope["result"]["jobs"][0].update(url=None, hiringCafeUrl=link)
        self.cli.return_value = envelope
        result = server.search_jobs(" engineer ")["result"]
        self.assertEqual(result["jobs"][0]["hiringCafeUrl"], link)
        self.assertEqual(result["returned_jobs"], 10)
        self.assertEqual(result["totalCount"], 100)
        self.assertTrue(result["truncated"])
        self.assertFalse(result["paginationSupported"])
        self.assertNotIn("description", json.dumps(result))
        self.assertLess(self.cache.size, 5000)
        self.assertEqual(server.search_jobs("engineer")["result"], result)
        self.cli.assert_called_once()
        self.cli.assert_called_once_with("search", "engineer", limit=25, timeout=90)

    def test_broken_page_does_not_look_like_success(self):
        for bad in [
            page(1, [2]),
            {"result": {"jobs": None}},
            {"jobs": [None]},
            {"jobs": [{}]},
            {"version": 1, "result": {"jobs": [], "page": 1}},
            page(0, []),
            HiringCafeError("upstream failed", 3),
        ]:
            with self.subTest(bad=type(bad)), patch.object(server, "_reads", ReadCache()):
                self.cli.side_effect = [bad]
                result = server.search_jobs("test")
                self.assertFalse(result["ok"])
                self.assertNotIn("jobs", result)

    def test_duplicate_job_ids_keep_first_rank_and_link(self):
        self.cli.return_value = page(0, [1, 1, 2])
        result = server.search_jobs("query")["result"]
        self.assertEqual([j["id"] for j in result["jobs"]], ["1", "2"])
        self.assertEqual(result["returned_jobs"], 2)
        self.assertEqual(result["available_in_page"], 3)

    def test_zero_results_are_distinct_from_an_upstream_failure(self):
        response = page(0, [], last=True)
        response["result"]["totalCount"] = 0
        self.cli.return_value = response
        result = server.search_jobs("rare")["result"]
        self.assertEqual(result["jobs"], [])
        self.assertEqual(result["totalCount"], 0)
        self.assertFalse(result["truncated"])

    def test_no_cache_fetches_again_and_invalidates_retained_results(self):
        self.cli.side_effect = [page(0, [1]), page(0, [2]), page(0, [3])]
        for expected, fresh in [("1", False), ("2", True), ("3", False)]:
            r = server.search_jobs("engineer", no_cache=fresh)
            self.assertEqual(r["result"]["jobs"][0]["id"], expected)
        self.assertEqual(self.cli.call_count, 3)

    def test_private_reads_can_be_disabled_even_for_a_tunneled_stdio_session(self):
        with patch.dict(os.environ, {"MCP_DISABLE_SAVED_JOBS": "1", "MCP_ALLOW_SAVED_JOBS": "1"}):
            self.assertIn("disabled", server.list_saved_jobs()["error"])
        self.cli.assert_not_called()

    def test_saved_jobs_never_retained(self):
        self.cli.return_value = {"version": 1, "jobs": [{"id": "private"}]}
        for _ in range(2):
            self.assertEqual(server.list_saved_jobs()["jobs"][0]["id"], "private")
        self.assertEqual(self.cli.call_count, 2)
        self.assertEqual(self.cache.size, 0)

    def test_validate_before_starting_cli(self):
        for bad in ("", "  ", "x\x00y", "test\nquery", "\ud800", "a" * 1025):
            for read in (server.search_jobs, server.count_jobs, server.show_job):
                self.assertFalse(read(bad)["ok"])
        for values in ({"pages": 0}, {"pages": 2}, {"pages": 6}, {"pages": True}):
            self.assertFalse(server.search_jobs("engineer", **values)["ok"])
        self.cli.assert_not_called()

    def test_option_shaped_input_is_only_data(self):
        self.cli.side_effect = [page(0, []), {"count": 0}, {"job": {"id": "--help"}}]
        server.search_jobs("--no-cache")
        server.count_jobs("--json")
        server.show_job("--help")
        self.assertEqual(
            self.cli.call_args_list,
            [
                call("search", "--no-cache", limit=25, timeout=90),
                call("count", "--json", limit=1, timeout=60),
                call("job", "--help", limit=1, timeout=60),
            ],
        )

    def test_malformed_or_oversized_output_is_not_a_job(self):
        self.cli.side_effect = [
            {"count": -1},
            {"job": {"id": "wrong"}},
            {"jobs": "unauthenticated"},
            {"job": {"id": "big", "description": "x" * 600_000}},
        ]
        for r in (
            server.count_jobs("x"),
            server.show_job("a"),
            server.list_saved_jobs(),
            server.show_job("big"),
        ):
            self.assertFalse(r["ok"])
            self.assertLess(len(json.dumps(r)), 1024)


class ProcessTests(unittest.TestCase):
    @patch("hiringcafe_mcp.cli.subprocess.run")
    def test_private_values_do_not_reach_child_or_diagnostics(self, run):
        marker = secrets.token_hex(12)
        self.enterContext(
            patch.dict(os.environ, {"MCP_ACCESS_TOKEN": marker, "HIRINGCAFE_PASSWORD": marker})
        )
        run.return_value = subprocess.CompletedProcess([], 1, stdout="", stderr=f"account {marker}")
        with self.assertRaises(HiringCafeError) as error:
            run_json(["count", "--json", "--", "test"])
        self.assertNotIn(marker, str(error.exception))
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("MCP_ACCESS_TOKEN", kwargs["env"])
        self.assertNotIn("HIRINGCAFE_PASSWORD", kwargs["env"])
        self.assertEqual(kwargs["env"]["HIRINGCAFE_NO_CACHE"], "1")

    @patch("hiringcafe_mcp.cli.subprocess.run")
    def test_faults_and_invalid_json_are_safe(self, run):
        for failure in (
            OSError("private"),
            subprocess.TimeoutExpired(["private"], 1),
            *[
                subprocess.CompletedProcess([], 0, stdout=raw, stderr="private")
                for raw in (
                    b"\xff",
                    b'{"count": NaN}',
                    b'{"value":"\\ud800"}',
                    b"[]",
                    b"[" * 1500 + b"]" * 1500,
                )
            ],
        ):
            run.side_effect = [failure]
            with self.assertRaises(HiringCafeError) as error:
                run_json(["count", "--json", "--", "test"])
            self.assertNotIn("private", str(error.exception))
