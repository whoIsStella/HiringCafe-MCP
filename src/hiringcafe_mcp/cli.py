"""Subprocess boundary for the pinned hiringcafe-cli."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The CLI limits each external response to 8 MiB. Check its serialized output
# before decoding as well, since list commands can combine multiple responses.
MAX_JSON_BYTES = 8 * 1024 * 1024
_EXIT_MESSAGES = {
    1: "HiringCafe transport/API error",
    2: "Invalid HiringCafe arguments/search state",
    3: "HiringCafe rate limit reached",
    4: "HiringCafe authentication required",
    5: "Stored HiringCafe credential was rejected; re-authenticate",
    6: "HiringCafe conflict or prerequisite missing; refresh state",
}
# No server bearer, unrelated service keys, login passwords or refresh-token
# import variables. Saved reads use the CLI's own credential store.
_CHILD_ENV = {
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "APPDATA",
    "LOCALAPPDATA",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "VIRTUAL_ENV",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "HIRINGCAFE_CONFIG_HOME",
    "HIRINGCAFE_BASE_URL",
    "HIRINGCAFE_CACHE_HOME",
}


@dataclass(slots=True)
class HiringCafeError(RuntimeError):
    message: str
    exit_code: int | None = None
    stderr: str = ""

    def __str__(self) -> str:
        suffix = f" (exit {self.exit_code})" if self.exit_code is not None else ""
        detail = f": {self.stderr}" if self.stderr else ""
        return f"{self.message}{suffix}{detail}"


def _command() -> list[str]:
    # Saved-job reads must never execute a different CLI from the caller's PATH.
    binary = shutil.which("hiringcafe", path=str(Path(sys.executable).parent))
    if binary:
        return [binary]
    # Native Python deployments can bundle packages without console scripts.
    if importlib.util.find_spec("hiringcafe_cli") is None:
        raise HiringCafeError("hiringcafe executable not found; install hiringcafe-cli==0.2.1")
    return [sys.executable, "-P", "-c", "from hiringcafe_cli import main; main()"]


def _safe_detail(stderr: str | bytes) -> str:
    # Upstream error messages can contain credentials, job data or request URLs.
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr
    match = re.search(r"returned HTTP ([1-5][0-9]{2})\b", text)
    if match:
        return "Upstream HTTP " + match[1]
    if "unrecognized HiringCafe" in text or "invalid HiringCafe MCP response" in text:
        return "Unrecognized HiringCafe response"
    return ""


def _invalid_number(_: str) -> None:
    raise ValueError("Not a JSON number")


def run_json(args: Sequence[str], *, timeout: float = 60) -> dict[str, Any]:
    """Run the CLI without a shell, an interactive stdin or a second cache."""
    env = {key: value for key, value in os.environ.items() if key.upper() in _CHILD_ENV}
    if os.getenv("VERCEL") and "PYTHONPATH" in os.environ:
        # Vercel can install the bundled CLI outside the interpreter's site-packages.
        env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    env.update(HIRINGCAFE_NO_CACHE="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(
            [*_command(), *args],
            stdin=subprocess.DEVNULL,
            check=False,
            capture_output=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise HiringCafeError("HiringCafe command timed out") from exc
    except (OSError, ValueError) as exc:
        raise HiringCafeError("Could not start HiringCafe command") from exc

    if proc.returncode != 0:
        raise HiringCafeError(
            _EXIT_MESSAGES.get(proc.returncode, "HiringCafe command failed"),
            exit_code=proc.returncode,
            stderr=_safe_detail(proc.stderr),
        )

    if len(proc.stdout) > MAX_JSON_BYTES:
        raise HiringCafeError("HiringCafe output exceeds the JSON size limit")
    try:
        raw = proc.stdout.decode("utf-8") if isinstance(proc.stdout, bytes) else proc.stdout
        data = json.loads(raw, parse_constant=_invalid_number)
        if not isinstance(data, dict):
            raise TypeError("Expected a JSON object")
        # Escaped unpaired surrogates and overflowing exponents pass json.loads
        # but cannot be safely serialized by the MCP transport.
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise HiringCafeError("HiringCafe returned non-JSON output", exit_code=0) from exc
    return data
