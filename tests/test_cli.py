from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hiringcafe_mcp.cli import HiringCafeError, run_json


class CliTests(unittest.TestCase):
    def test_native_package_runs_without_console_script(self) -> None:
        # Exercise the installed package in a real subprocess, without network
        # access or credentials. A missing session must retain exit code 4.
        with (
            tempfile.TemporaryDirectory() as config,
            patch.dict(
                os.environ,
                {"VERCEL": "1", "HIRINGCAFE_CONFIG_HOME": config},
            ),
            patch("hiringcafe_mcp.cli.shutil.which", return_value=None),
            self.assertRaises(HiringCafeError) as error,
        ):
            run_json(["saved-jobs", "list", "--json"], timeout=10)
        self.assertEqual(error.exception.exit_code, 4)

    def test_package_entrypoint_without_console_script(self) -> None:
        with (
            patch("hiringcafe_mcp.cli.shutil.which", return_value=None),
            patch(
                "hiringcafe_mcp.cli.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, stdout='{"ok":true}', stderr=""),
            ) as run,
            patch.dict(os.environ, {"VERCEL": "1"}),
        ):
            self.assertEqual(run_json(["count", "backend", "--json"]), {"ok": True})
            command = run.call_args.args[0]
            self.assertEqual(command[0], sys.executable)
            self.assertEqual(command[-3:], ["count", "backend", "--json"])
            self.assertEqual(run.call_args.kwargs["env"]["HIRINGCAFE_NO_CACHE"], "1")

    def _fake_cli(self, body: str) -> tuple[tempfile.TemporaryDirectory, str]:
        td = tempfile.TemporaryDirectory()
        path = Path(td.name) / "hiringcafe"
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return td, td.name

    def test_other_path_entries_cannot_override_the_credential_reader(self):
        td, bindir = self._fake_cli("exit 99")
        self.addCleanup(td.cleanup)
        with (
            tempfile.TemporaryDirectory() as config,
            patch.dict(os.environ, {"PATH": bindir, "HIRINGCAFE_CONFIG_HOME": config}),
            self.assertRaises(HiringCafeError) as error,
        ):
            run_json(["saved-jobs", "list", "--json"], timeout=10)
        self.assertEqual(error.exception.exit_code, 4)

    def test_parses_json(self) -> None:
        td, bindir = self._fake_cli("printf '%s\\n' '{\"jobs\":[{\"id\":1}]}'")
        self.addCleanup(td.cleanup)
        with (
            patch.dict(os.environ, {"PATH": bindir}),
            patch("hiringcafe_mcp.cli.sys.executable", str(Path(bindir) / "python")),
        ):
            result = run_json(["search", "backend", "--json"])
        self.assertEqual(result["jobs"][0]["id"], 1)

    def test_maps_auth_error(self) -> None:
        td, bindir = self._fake_cli("echo 'login required' >&2; exit 4")
        self.addCleanup(td.cleanup)
        with (
            patch.dict(os.environ, {"PATH": bindir}),
            patch("hiringcafe_mcp.cli.sys.executable", str(Path(bindir) / "python")),
            self.assertRaises(HiringCafeError) as ctx,
        ):
            run_json(["saved-jobs", "list", "--json"])
        self.assertEqual(ctx.exception.exit_code, 4)
        self.assertIn("authentication required", str(ctx.exception).lower())

    def test_rejects_non_json(self) -> None:
        td, bindir = self._fake_cli("echo not-json")
        self.addCleanup(td.cleanup)
        with (
            patch.dict(os.environ, {"PATH": bindir}),
            patch("hiringcafe_mcp.cli.sys.executable", str(Path(bindir) / "python")),
            self.assertRaises(HiringCafeError) as ctx,
        ):
            run_json(["count", "backend", "--json"])
        self.assertIn("non-JSON", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
