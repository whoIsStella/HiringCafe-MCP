"""Check an HTTP deployment without printing bearer tokens or job data."""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check(endpoint, token, live_query=None, min_results=1):
    url = urlsplit(endpoint)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    require(
        url.hostname
        and (url.scheme == "https" or (local and url.scheme == "http"))
        and not (url.username or url.password or url.query or url.fragment)
        and url.path.rstrip("/").endswith("/mcp"),
        "Use an HTTPS /mcp endpoint or HTTP on loopback only",
    )
    require(
        token and token.isascii() and token.isprintable() and " " not in token,
        "Set MCP_ACCESS_TOKEN to a nonempty ASCII token without spaces",
    )

    def request(method="POST", payload=None, authenticated=True, path=endpoint):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if authenticated:
            headers["Authorization"] = "Bearer " + token
        req = Request(
            path,
            method=method,
            headers=headers,
            data=json.dumps(payload).encode() if payload is not None else None,
        )
        try:
            with build_opener(NoRedirect).open(req, timeout=120) as response:
                return response.status, response.read(4 * 1024 * 1024)
        except HTTPError as error:
            error.close()
            return error.code, b""

    def rpc(method, params=None):
        payload = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            payload["params"] = params
        status, body = request(payload=payload)
        require(status == 200, f"{method}: expected HTTP 200, got {status}")
        response = json.loads(body)
        require(
            response.get("jsonrpc") == "2.0"
            and response.get("id") == 1
            and "error" not in response
            and isinstance(response.get("result"), dict),
            f"{method}: invalid JSON-RPC response",
        )
        return response["result"]

    def call(name, arguments):
        result = rpc("tools/call", {"name": name, "arguments": arguments})
        data = result.get("structuredContent")
        require(
            not result.get("isError") and isinstance(data, dict),
            f"{name}: missing structured result",
        )
        return data

    require(request("GET")[0] == 405, "GET must not open an event stream")
    require(request(payload={}, authenticated=False)[0] == 401, "Unauthenticated POST must fail")
    require(request(payload={})[0] == 400, "Invalid JSON-RPC must fail")
    require(request(payload={"data": "x" * 65536})[0] == 413, "Oversized requests must fail")
    initialized = rpc(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "hiringcafe-smoke", "version": "1"},
        },
    )
    require(initialized["serverInfo"]["name"] == "HiringCafe", "Unexpected server")
    expected = {"search_jobs", "count_jobs", "show_job", "list_saved_jobs"}
    with ThreadPoolExecutor(3) as pool:
        listings = list(pool.map(lambda _: rpc("tools/list"), range(3)))
    for listing in listings:
        require({t["name"] for t in listing["tools"]} == expected, "Unexpected tools")
        require(
            all(t["annotations"]["readOnlyHint"] for t in listing["tools"]),
            "Missing read-only hint",
        )
    for name, key in [("search_jobs", "query"), ("count_jobs", "query"), ("show_job", "object_id")]:
        require(call(name, {key: ""}).get("ok") is False, f"{name}: empty input accepted")
    metrics_url = endpoint.rstrip("/").removesuffix("/mcp") + "/metrics"
    require(
        request("GET", authenticated=False, path=metrics_url)[0] == 401, "Metrics must be private"
    )
    status, body = request("GET", path=metrics_url)
    require(status == 200 and "counts" in json.loads(body), "Missing private metrics")
    print(
        "PASS: HTTP auth, private metrics, limits, initialize, concurrent discovery, validation and no SSE"
    )
    if live_query:
        search = call("search_jobs", {"query": live_query, "no_cache": True})
        require(search.get("ok") is not False, "Upstream search failed")
        jobs = search["result"]["jobs"]
        require(
            min_results <= len(jobs) <= 25 and len({j["id"] for j in jobs}) == len(jobs),
            "Not enough distinct matches or unexpected result size",
        )
        count = call("count_jobs", {"query": live_query})
        require(type(count.get("count")) is int and count["count"] > 0, "Upstream count failed")
        detail = call("show_job", {"object_id": jobs[-1]["id"]}).get("job", {})
        require(
            detail.get("id") == jobs[-1]["id"] and detail.get("description"),
            "Upstream detail lookup failed",
        )
        print(f"PASS: live search, {len(jobs)} distinct jobs, count and matching final detail")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint", help="Full /mcp URL")
    parser.add_argument("--live-query", help="Optional public search, count and detail check")
    parser.add_argument("--min-results", type=int, default=1, choices=range(1, 26))
    args = parser.parse_args()
    try:
        check(args.endpoint, os.getenv("MCP_ACCESS_TOKEN"), args.live_query, args.min_results)
    except RuntimeError as exc:
        sys.exit(f"FAIL: {exc}")
    except (URLError, OSError, ValueError, LookupError, TypeError, AttributeError) as exc:
        sys.exit(f"FAIL: unexpected response or connection error ({type(exc).__name__})")


if __name__ == "__main__":
    main()
