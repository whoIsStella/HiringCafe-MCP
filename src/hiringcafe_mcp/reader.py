"""Public reads use the pinned client's MCP transport, without starting a CLI."""

from __future__ import annotations

from hiringcafe_cli.http_client import HireCafeHTTPError, HireCafeTransportError, WebClient
from hiringcafe_cli.mcp import parse_job_details, parse_search_response

from .cli import HiringCafeError, run_json
from .results import Result


def read(operation: str, value: str, *, limit: int, timeout: float) -> Result:
    if operation == "saved-jobs":
        # Keep the credential store and its refresh operation out of public reads.
        return run_json(["saved-jobs", "list", "--json"], timeout=timeout)

    try:
        client = WebClient(timeout=min(30, timeout))
        if operation == "job":
            raw = client.call_mcp_tool("get_job_details", {"job_id": value})
            return {"version": 1, "job": parse_job_details(raw, value)}
        if operation not in {"search", "count"}:
            raise HiringCafeError("Unknown HiringCafe operation")

        # The CLI hardcodes 10. The public MCP tool accepts 1..25 per request.
        raw = client.call_mcp_tool("search_jobs", {"search": value, "limit": limit})
        parsed = parse_search_response(raw)
        jobs, total = parsed["jobs"], parsed["totalCount"]
        if len(jobs) > limit:
            raise HiringCafeError("HiringCafe exceeded the requested result limit")
        query = {"searchState": {"searchQuery": value}, "page": 0}
        if operation == "count":
            return {"version": 1, "query": query, "count": total}
        return {
            "version": 1,
            "query": query,
            "result": {
                "jobs": jobs,
                "totalCount": total,
                "companyCount": None,
                "page": 0,
                "pageSize": limit,
                "isLastPage": total <= len(jobs),
                "paginationSupported": False,
            },
        }
    except HireCafeHTTPError as exc:
        if exc.status == 429:
            raise HiringCafeError("HiringCafe rate limit reached", 3, "Upstream HTTP 429") from exc
        raise HiringCafeError(
            "HiringCafe request failed", 1, f"Upstream HTTP {exc.status}"
        ) from exc
    except (HireCafeTransportError, OSError) as exc:
        raise HiringCafeError("HiringCafe connection failed or timed out", 1) from exc
    except (ValueError, RecursionError, TypeError, KeyError) as exc:
        raise HiringCafeError("Invalid HiringCafe response", 1) from exc
