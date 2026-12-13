"""Validate read results before caching or sending them to an MCP client."""

from __future__ import annotations

import json
from typing import Any

from .cli import HiringCafeError

Result = dict[str, Any]
MAX_RESULT_BYTES = 512 * 1024
MAX_JOBS = 25
_JOB_FIELDS = (
    "objectID",
    "id",
    "title",
    "jobTitle",
    "company",
    "companyName",
    "location",
    "locations",
    "remote",
    "workplaceType",
    "salary",
    "salaryRange",
    "seniority",
    "experienceLevel",
    "datePosted",
    "postedAt",
    "publishedAt",
    "expired",
    "commitment",
    "source",
    "url",
    "jobUrl",
    "applyUrl",
    "hiringCafeUrl",
)


def bounded(result: Result) -> Result:
    try:
        size = len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode())
    except (RecursionError, ValueError) as exc:
        raise HiringCafeError("Invalid HiringCafe result") from exc
    if size > MAX_RESULT_BYTES:
        raise HiringCafeError("HiringCafe result exceeds 512 KiB")
    return result


def job_id(job: Any) -> str:
    if isinstance(job, dict):
        value = job.get("id") or job.get("objectID")
        if isinstance(value, str) and value.strip():
            return value
    raise HiringCafeError("HiringCafe returned a job without an ID")


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _compact_search(result: Result, max_jobs: int = MAX_JOBS) -> Result:
    """Keep only summary fields, preserving versioned and legacy envelopes."""
    data = result.get("result", result)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or data.get("ok") is False:
        raise HiringCafeError("HiringCafe returned an invalid job list")
    compact = []
    seen = set()
    for job in jobs:
        identity = job_id(job)
        if identity in seen:
            continue
        seen.add(identity)
        compact.append({key: job[key] for key in _JOB_FIELDS if key in job})
        if len(compact) == max_jobs:
            break
    summary = {
        **data,
        "ok": True,
        "jobs": compact,
        "returned_jobs": len(compact),
        "available_in_page": len(jobs),
        "truncated": len(compact) < len(jobs),
    }
    return {**result, "result": summary} if data is not result else summary


def normalize(command: str, data: Result, *, object_id: str = "") -> Result:
    if not isinstance(data, dict) or data.get("ok") is False or data.get("version", 1) != 1:
        raise HiringCafeError("Unexpected HiringCafe response")
    if command == "search":
        # Old unversioned summaries without a page size used a 20-row cap.
        body = data.get("result", data)
        modern = isinstance(body, dict) and "pageSize" in body
        data = _compact_search(data, MAX_JOBS if modern else 20)
        result = data.get("result", data)
        if "result" in data and not (
            _count(result.get("page"))
            and result["page"] == 0
            and _count(result.get("totalCount"))
            and type(result.get("isLastPage")) is bool
        ):
            raise HiringCafeError("HiringCafe returned inconsistent pagination")
        if "totalCount" in result:
            count = result["totalCount"]
            if (
                not _count(count)
                or count < result["available_in_page"]
                or (count and not result["jobs"])
            ):
                raise HiringCafeError("HiringCafe returned an inconsistent result count")
            result["truncated"] = count > result["returned_jobs"]
        result["paginationSupported"] = False
    elif command == "count":
        if not _count(data.get("count")):
            raise HiringCafeError("HiringCafe returned an invalid count")
    elif command == "job":
        if job_id(data.get("job")) != object_id:
            raise HiringCafeError("HiringCafe returned a different job ID")
        description = data["job"].get("description")
        if not isinstance(description, str) or not description.strip():
            raise HiringCafeError("HiringCafe returned no job description")
    elif command == "saved-jobs":
        if not isinstance(data.get("jobs"), list):
            raise HiringCafeError("HiringCafe returned an invalid saved-job list")
        for job in data["jobs"]:
            job_id(job)
    return bounded(data)
