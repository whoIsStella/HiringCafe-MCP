import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from hiringcafe_cli.session import SessionStore

from hiringcafe_mcp.cache import ReadCache
from hiringcafe_mcp.http import app
from hiringcafe_mcp.operations import Bucket
from hiringcafe_mcp.server import _http_request


class CacheTests(unittest.TestCase):
    def test_hit_expiry_bypass_and_error_backoff(self):
        now = [0]
        cache = ReadCache(clock=lambda: now[0])
        calls = []

        def load():
            calls.append(1)
            return {"jobs": []}

        cache.run(("a",), load)
        cache.run(("a",), load)
        self.assertEqual(len(calls), 1)
        cache.run(("a",), load, bypass=True)
        self.assertEqual(len(calls), 2)
        now[0] = 61
        cache.run(("a",), load)
        self.assertEqual(len(calls), 3)
        cache.run(("error",), lambda: {"ok": False})
        self.assertEqual(cache.run(("error",), load), {"ok": False})
        now[0] += 16
        self.assertEqual(cache.run(("error",), load), {"jobs": []})

    def test_bounds_and_independent_results(self):
        cache = ReadCache(max_bytes=50)
        for i in range(10):
            cache.run((i,), lambda: {"value": "1234567890"})
        self.assertLessEqual(cache.size, 50)
        result = cache.run((9,), lambda: None)
        result["value"] = "changed"
        self.assertEqual(cache.run((9,), lambda: None)["value"], "1234567890")
        cache.run(("large",), lambda: "x" * 100)
        self.assertNotIn(("large",), cache.entries)

    def test_single_flight_and_worker_limit(self):
        cache = ReadCache()
        entered, release = threading.Event(), threading.Event()
        calls = []

        def load():
            calls.append(1)
            entered.set()
            self.assertTrue(release.wait(3))
            return {"ok": True}

        with ThreadPoolExecutor(4) as pool:
            first = pool.submit(cache.run, ("a",), load)
            self.assertTrue(entered.wait(2))
            duplicate = pool.submit(cache.run, ("a",), load)
            # Occupy the other slot to verify new unique work is rejected.
            self.assertTrue(cache.workers.acquire(blocking=False))
            self.assertEqual(cache.run(("b",), load)["retry_after"], 5)
            cache.workers.release()
            release.set()
            self.assertEqual(first.result(), duplicate.result())
        self.assertEqual(len(calls), 1)

    def test_old_read_cannot_restore_entry_after_refresh(self):
        cache = ReadCache()
        entered, release = threading.Event(), threading.Event()

        def load():
            entered.set()
            self.assertTrue(release.wait(3))
            return "old"

        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(cache.run, ("a",), load)
            self.assertTrue(entered.wait(2))
            try:
                timed_out = cache.run(("a",), load, wait=0.01)
                self.assertFalse(timed_out["ok"])
                self.assertEqual(cache.run(("a",), lambda: "new", bypass=True), "new")
                self.assertEqual(cache.run(("a",), lambda: "latest", wait=0.1), "latest")
            finally:
                release.set()
            self.assertEqual(first.result(), "old")
        self.assertEqual(cache.run(("a",), lambda: "unexpected"), "latest")
        self.assertFalse(cache.pending)

    def test_load_failure_releases_slot(self):
        cache = ReadCache()
        with self.assertRaisesRegex(RuntimeError, "broken"):
            cache.run(("job",), lambda: self.fail_load())
        self.assertEqual(cache.run(("job",), lambda: "recovered"), "recovered")
        self.assertEqual(cache.pending, {})

    @staticmethod
    def fail_load():
        raise RuntimeError("broken")


async def request(
    method="POST", path="/mcp", body=None, token=None, extra_headers=(), with_headers=False
):
    payload = json.dumps(body).encode() if body is not None else b""
    sent = []
    headers = [
        (b"host", b"localhost:8000"),
        (b"content-type", b"application/json"),
        (b"accept", b"application/json, text/event-stream"),
    ]
    if token:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    headers.extend(extra_headers)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "method": method,
        "headers": headers,
        "client": ("127.0.0.1", 1234),
        "server": ("localhost", 8000),
    }

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}

    async def send(message):
        sent.append(message)

    await asyncio.wait_for(app(scope, receive, send), timeout=3)
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    response = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    if with_headers:
        return status, response, dict(sent[0]["headers"])
    return status, response


class HttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("hiringcafe_mcp.server._public", Bucket(30, 1)))
        self.enterContext(patch("hiringcafe_mcp.http._requests", Bucket(60, 2)))

    async def test_metrics_are_private_and_rate_limit_reports_retry(self):
        with (
            patch.dict(os.environ, {"MCP_ACCESS_TOKEN": "local-token"}),
            patch("hiringcafe_mcp.http._requests", Bucket(1, 1, lambda: 0.0)),
        ):
            self.assertEqual((await request("GET", path="/metrics"))[0], 401)
            status, body, headers = await request(
                "GET", path="/metrics", token="local-token", with_headers=True
            )
            self.assertEqual(status, 200)
            self.assertIn("counts", json.loads(body))
            self.assertNotIn(b"local-token", body)
            self.assertIn(b"no-store", headers[b"cache-control"])
            status, body, headers = await request(token="local-token", with_headers=True)
            self.assertEqual(status, 429)
            self.assertEqual(headers[b"retry-after"], b"1")
            self.assertEqual(json.loads(body)["retry_after"], 1)
            self.assertEqual((await request("GET", path="/health"))[0], 200)

    async def test_get_never_opens_sse(self):
        self.assertEqual((await request("GET"))[0], 405)

    async def test_health_does_not_execute_cli(self):
        with patch("hiringcafe_mcp.server.read") as cli:
            self.assertEqual((await request("GET", "/health"))[0], 200)
            cli.assert_not_called()

    async def test_cloud_auth_fails_closed(self):
        with patch.dict(os.environ, {"VERCEL": "1", "MCP_ACCESS_TOKEN": ""}):
            self.assertEqual((await request())[0], 503)
        with patch.dict(os.environ, {"VERCEL": "1", "MCP_ACCESS_TOKEN": "secret"}):
            self.assertEqual((await request())[0], 401)
            self.assertEqual((await request(token="wrong"))[0], 401)

    async def test_invalid_and_oversized_requests(self):
        with patch.dict(os.environ, {"VERCEL": "1", "MCP_ACCESS_TOKEN": "secret"}):
            self.assertEqual((await request(body={"invalid": True}, token="secret"))[0], 400)
            self.assertEqual((await request(body={"data": "x" * 65536}, token="secret"))[0], 413)

    async def test_rewrite_target_uses_same_handler(self):
        with patch.dict(os.environ, {"VERCEL": "1", "MCP_ACCESS_TOKEN": "secret"}):
            status, body = await request(
                path="/api/index.py",
                token="secret",
                body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            self.assertEqual(status, 200, body)
            self.assertEqual(len(json.loads(body)["result"]["tools"]), 4)

    async def test_mcp_flows_repeated_and_concurrent(self):
        with patch.dict(
            os.environ, {"VERCEL": "1", "MCP_ACCESS_TOKEN": "secret", "MCP_ALLOW_SAVED_JOBS": "1"}
        ):
            initialize = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            }
            status, body = await request(body=initialize, token="secret")
            self.assertEqual(status, 200, body)
            self.assertIn("serverInfo", json.loads(body)["result"])
            listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
            for status, body in await asyncio.gather(
                *(request(body=listing, token="secret") for _ in range(3))
            ):
                self.assertEqual(status, 200, body)
                self.assertEqual(len(json.loads(body)["result"]["tools"]), 4)
            for name, args in [
                ("search_jobs", {"query": "test"}),
                ("count_jobs", {"query": "test"}),
                ("show_job", {"object_id": "123"}),
                ("list_saved_jobs", {}),
            ]:
                with patch("hiringcafe_mcp.server.read", return_value={"ok": True}) as cli:
                    status, body = await request(
                        body={
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {"name": name, "arguments": args},
                        },
                        token="secret",
                    )
                    self.assertEqual(status, 200, body)
                    self.assertNotIn("error", json.loads(body))
                    cli.assert_called_once()

    async def test_all_http_binds_require_token(self):
        for token in ("", "  ", "a b"):
            with patch.dict(
                os.environ, {"VERCEL": "", "MCP_HOST": "0.0.0.0", "MCP_ACCESS_TOKEN": token}
            ):
                self.assertEqual((await request(body={}, token=token))[0], 503)

    async def test_origin_and_duplicate_bearer_headers(self):
        with patch.dict(os.environ, {"VERCEL": "1", "MCP_ACCESS_TOKEN": "secret"}):
            for extra, code in [
                ((b"origin", b"https://untrusted.example"), 403),
                ((b"origin", b"null"), 403),
                ((b"authorization", b"Bearer secret"), 401),
            ]:
                status, _, headers = await request(
                    body={}, token="secret", extra_headers=[extra], with_headers=True
                )
                self.assertEqual(status, code)
                self.assertIn(b"no-store", headers[b"cache-control"])

    async def test_opted_in_saved_read_refresh_and_revocation_with_offline_cli(self):
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_saved_jobs", "arguments": {}},
        }
        fixture = Path(__file__).with_name("saved_cli_fixture.py")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {
                    "MCP_ACCESS_TOKEN": "secret",
                    "MCP_ALLOW_SAVED_JOBS": "1",
                    "MCP_DISABLE_SAVED_JOBS": "",
                    "HIRINGCAFE_CONFIG_HOME": directory,
                },
            ),
            patch("hiringcafe_mcp.cli._command", return_value=[sys.executable, str(fixture)]),
        ):
            store = SessionStore(Path(directory) / "session.json")
            store.save("synthetic")
            status, raw = await request(body=body, token="secret")
            self.assertEqual(status, 200)
            result = json.loads(raw)["result"]["structuredContent"]
            self.assertEqual(result["jobs"][0]["id"], "job-1")
            self.assertEqual(result["jobs"][0]["stage"], "interviewing")
            self.assertNotIn(b"synthetic", raw)
            store.save("expired")
            status, raw = await request(body=body, token="secret")
            result = json.loads(raw)["result"]["structuredContent"]
            self.assertEqual(result["exit_code"], 5)
            self.assertNotIn(b"job-1", raw)

    async def test_saved_jobs_require_explicit_http_opt_in(self):
        params = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_saved_jobs", "arguments": {}},
        }
        with (
            patch.dict(
                os.environ,
                {"VERCEL": "1", "MCP_ACCESS_TOKEN": "secret", "MCP_ALLOW_SAVED_JOBS": ""},
            ),
            patch("hiringcafe_mcp.server.read") as cli,
        ):
            status, raw, headers = await request(body=params, token="secret", with_headers=True)
            self.assertEqual(status, 200)
            self.assertIn(b"no-store", headers[b"cache-control"])
            result = json.loads(raw)["result"]["structuredContent"]
            self.assertFalse(result["ok"])
            self.assertIn("disabled", result["error"])
            cli.assert_not_called()
            self.assertFalse(_http_request.get())
