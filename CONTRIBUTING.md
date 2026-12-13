# Contributing

Work on a branch. Include the failure you reproduced and a regression test.
Keep public reads independent of account state. Never put a real session,
token, personal listing or private board response in fixtures or logs.

## Local checks

Run from the repository root with Python 3.11 or newer and uv. The initial
install and tool downloads require network access. The tests and Linux
benchmark use synthetic data and temporary credentials.

```sh
uv sync --locked --no-dev --no-editable
uv pip check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/benchmark.py
uvx ruff@0.17.7 check src tests scripts api
uvx ruff@0.17.7 format --check src tests scripts api
uvx mypy@2.4.1 --python-executable .venv/bin/python src/hiringcafe_mcp
git ls-files -z | xargs -0 uvx --from detect-secrets@1.5.0 detect-secrets-hook
uv build
```

The benchmark checks cache reuse, duplicate requests, saturation and recovery.
It reports local timings and peak memory. The CLI measurement times a version
command. It excludes network latency and cannot predict production throughput.

## Review and release

1. Keep the server version, package version, lockfile and changelog in sync.
2. Check the [test matrix](.github/workflows/ci.yml), dependency audit, secret
   scan and read-only container checks. Review changes to pinned dependencies.
3. Run [live checks](docs/README.md#release-checks) with a generic search.
   For account changes, use the optional saved-jobs test in a private session.
4. Install into a separate directory and rehearse [rollback](docs/README.md#local-releases).
   Confirm the supported client can discover all four tools after restart.
5. Keep review builds separate from published releases. CI keeps the wheel
   and source archive as a short-lived artifact. It does not publish to PyPI.
