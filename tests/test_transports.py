"""Exercise both transports with the pinned SDK. No account or network needed."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx2
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from hiringcafe_mcp import server
from hiringcafe_mcp.cache import ReadCache
from hiringcafe_mcp.http import app
from hiringcafe_mcp.operations import Bucket


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("hiringcafe_mcp.server._public", Bucket(30, 1)))
        self.enterContext(patch("hiringcafe_mcp.http._requests", Bucket(60, 2)))

    async def check_contract(self, client):
        info = await client.initialize()
        self.assertEqual(info.server_info.name, "HiringCafe")
        listing = await client.list_tools()
        self.assertEqual(
            {t.name for t in listing.tools},
            {"search_jobs", "count_jobs", "show_job", "list_saved_jobs"},
        )
        for tool in listing.tools:
            self.assertTrue(tool.annotations.read_only_hint)
            self.assertFalse(tool.annotations.destructive_hint)
            self.assertIsNotNone(tool.output_schema)
        search = next(t for t in listing.tools if t.name == "search_jobs")
        limit = search.input_schema["properties"]["limit"]
        self.assertEqual((limit["minimum"], limit["maximum"], limit["default"]), (1, 25, 25))
        for invalid in [True, 0, 26, "25", 1.5]:
            reply = await client.call_tool("search_jobs", {"query": "test", "limit": invalid})
            self.assertTrue(reply.is_error or reply.structured_content.get("ok") is False)
        unsupported = await client.call_tool("search_jobs", {"query": "test", "pages": 2})
        self.assertFalse(unsupported.is_error)
        self.assertFalse(unsupported.structured_content["paginationSupported"])
        self.assertEqual(json.loads(unsupported.content[0].text), unsupported.structured_content)

    async def test_stdio_with_real_cli_and_empty_credential_store(self):
        with tempfile.TemporaryDirectory() as config:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "hiringcafe_mcp.server"],
                env={"HIRINGCAFE_CONFIG_HOME": config, "MCP_TRANSPORT": "stdio"},
            )
            async with (
                asyncio.timeout(20),
                stdio_client(params) as (reader, writer),
                ClientSession(reader, writer) as client,
            ):
                await self.check_contract(client)
                response = await client.call_tool("list_saved_jobs", {})
                self.assertFalse(response.is_error)
                self.assertEqual(response.structured_content["exit_code"], 4)
                self.assertEqual(os.listdir(config), [])

    async def test_streamable_http_search_to_detail(self):
        url = "https://hiringcafe.com/job/test?via=public&source=mcp"
        row = {"id": "example", "title": "Example", "hiringCafeUrl": url}
        search = {
            "version": 1,
            "result": {"jobs": [row], "totalCount": 1, "page": 0, "isLastPage": True},
        }
        with (
            patch.dict(os.environ, {"MCP_ACCESS_TOKEN": "local-test", "MCP_ALLOW_SAVED_JOBS": ""}),
            patch.object(server, "_reads", ReadCache()),
            patch.object(
                server,
                "read",
                side_effect=[search, {"job": {**row, "description": "Full text"}}, {"count": 1}],
            ) as run,
        ):
            async with (
                asyncio.timeout(10),
                httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=app),
                    headers={"Authorization": "Bearer local-test"},
                ) as http,
                streamable_http_client("http://localhost:8000/mcp", http_client=http) as (
                    reader,
                    writer,
                ),
                ClientSession(reader, writer) as client,
            ):
                await self.check_contract(client)
                for _ in range(2):
                    reply = await client.call_tool("search_jobs", {"query": "example"})
                    job = reply.structured_content["result"]["jobs"][0]
                    self.assertEqual(job["hiringCafeUrl"], url)
                details = await client.call_tool("show_job", {"object_id": job["id"]})
                self.assertEqual(details.structured_content["job"]["description"], "Full text")
                count = await client.call_tool("count_jobs", {"query": "example"})
                self.assertEqual(count.structured_content["count"], 1)
                saved = await client.call_tool("list_saved_jobs", {})
                self.assertIn("disabled", saved.structured_content["error"])
                self.assertEqual(run.call_count, 3)
