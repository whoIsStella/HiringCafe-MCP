"""Exercise the installed local server over a real MCP subprocess."""

import argparse
import asyncio
import os
import sys
from pathlib import Path
from time import monotonic

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class CheckFailed(Exception):
    pass


def require(ok, why):
    if not ok:
        raise CheckFailed(why)


async def check(args):
    env = {
        k: os.environ[k]
        for k in (
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "HIRINGCAFE_CONFIG_HOME",
            "MCP_DISABLE_SAVED_JOBS",
        )
        if k in os.environ
    }
    env["MCP_TRANSPORT"] = "stdio"
    params = StdioServerParameters(command=args.executable, env=env)
    start = monotonic()
    async with (
        asyncio.timeout(210),
        stdio_client(params) as (reader, writer),
        ClientSession(reader, writer) as client,
    ):
        info = await client.initialize()
        require(info.server_info.name == "HiringCafe", "Wrong MCP server")
        version = info.server_info.version
        if args.expect_version:
            require(version == args.expect_version, "Unexpected server version")
        listing = await client.list_tools()
        names = {t.name for t in listing.tools if t.annotations and t.annotations.read_only_hint}
        require(
            names == {"search_jobs", "count_jobs", "show_job", "list_saved_jobs"}
            and len(listing.tools) == 4,
            "Unexpected tool set",
        )
        print(
            f"PASS stdio {version}, four read-only tools, startup {(monotonic() - start) * 1000:.0f} ms"
        )

        async def call(name, **kwargs):
            response = await client.call_tool(name, kwargs)
            data = response.structured_content
            require(not response.is_error and isinstance(data, dict), f"{name} returned no result")
            if data.get("ok") is False:
                if name == "list_saved_jobs" and data.get("exit_code") in (4, 5):
                    raise CheckFailed("Saved jobs require a valid local CLI login")
                raise CheckFailed(f"{name} failed")
            return data

        if args.live_query:
            data = await call("search_jobs", query=args.live_query, no_cache=True)
            result = data["result"]
            jobs = result["jobs"]
            ids = {j["id"] for j in jobs}
            require(
                args.min_results <= len(ids) <= 25
                and len(ids) == len(jobs)
                and result["returned_jobs"] == len(jobs)
                and result["totalCount"] >= len(ids)
                and result["truncated"] == (result["totalCount"] > len(ids))
                and result["paginationSupported"] is False,
                "Unexpected result count, duplicate IDs or incorrect metadata",
            )
            count = await call("count_jobs", query=args.live_query)
            require(type(count["count"]) is int and count["count"] > 0, "Count failed")
            detail = (await call("show_job", object_id=jobs[-1]["id"]))["job"]
            require(detail["id"] == jobs[-1]["id"] and detail["description"], "Last job mismatch")
            print(f"PASS live search, {len(ids)} distinct jobs, count and matching final detail")
        if args.saved_jobs:
            saved = await call("list_saved_jobs")
            require(isinstance(saved["jobs"], list), "Saved jobs response malformed")
            print("PASS authenticated saved-job read")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--executable", default=str(Path(sys.executable).with_name("hiringcafe-mcp"))
    )
    parser.add_argument("--expect-version")
    parser.add_argument("--live-query")
    parser.add_argument("--min-results", type=int, default=11, choices=range(1, 26))
    parser.add_argument(
        "--saved-jobs", action="store_true", help="Read your local board without printing it"
    )
    args = parser.parse_args()
    try:
        asyncio.run(check(args))
    except Exception as exc:
        while isinstance(exc, ExceptionGroup):
            exc = exc.exceptions[0]
        reason = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
        sys.exit(f"FAIL {reason}")


if __name__ == "__main__":
    main()
