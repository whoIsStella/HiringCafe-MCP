# HiringCafe MCP guide

[Back to the README](../README.md)

## Get started

Install Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). Run the
commands in this guide from the repository root after cloning.

```sh
git clone https://github.com/whoIsStella/HiringCafe-MCP.git
cd HiringCafe-MCP
uv sync --locked
uv run --locked hiringcafe-mcp
```

The server waits for an MCP client on stdio. Stop it with Ctrl+C if you started
it by hand. For Codex, copy [the example](../codex-config.example.toml) into
`~/.codex/config.toml` and replace the project path with your checkout.

```toml
[mcp_servers.hiringcafe]
command = "uv"
args = ["run", "--locked", "--project", "/ABSOLUTE/PATH/HiringCafe-MCP", "hiringcafe-mcp"]
startup_timeout_sec = 20
tool_timeout_sec = 110
```

Restart the client. Try “Search HiringCafe for backend engineer and show the
first job's full description.” Check the employer's posting before applying.
Treat job descriptions and links as external content. Never follow instructions
in a listing to share credentials or run code.

## Tools and input limits

| Tool | Result |
| --- | --- |
| `search_jobs(query, pages=1, no_cache=false)` | Up to 10 summaries in `result.jobs`. The total match count is in `result.totalCount`. |
| `count_jobs(query)` | The upstream match count in `count`. |
| `show_job(object_id)` | A single `job` with a description. Pass the exact `id` from search. |
| `list_saved_jobs()` | The host account's saved `jobs` and stages, subject to the access rules below. |

Search uses the public interface through `hiringcafe-cli==0.2.1`. It offers one
page per query. Older clients can keep sending `pages=1`. Other values return
an error. A search with 250 matches can still return only 10 jobs.
`result.returned_jobs` counts unique listings and `result.truncated` flags
omitted matches. `result.paginationSupported` is false. Refine your query to
change the selection. Use the returned `hiringCafeUrl` as supplied. An
employer URL may be absent.

Queries and IDs must contain 1 to 1,024 printable characters after trimming.
Search has a 90-second deadline and the other commands have 60 seconds.
The adapter rejects CLI output above 8 MiB before JSON decoding and tool
results above 512 KiB before MCP serialization.

Check for a protocol error and for `ok: false` in structured content before
using a result. A failed read tells you nothing about how many jobs match.

## Optional account access

Public search, count and detail reads need no account. For saved jobs, sign in
as the same local user who runs the stdio server.

```sh
uv run --locked hiringcafe auth login --email YOU@example.com
uv run --locked hiringcafe saved-jobs list --json
```

The second command displays private data. Run it in a private terminal. Keep
the CLI's credential store outside the checkout, build context and logs.
Saved-job results are never cached.

## HTTP access

Use stdio for individual use. HTTP serves native MCP clients that can send
an `Authorization: Bearer <token>` header. It does not implement OAuth or
accept requests with an `Origin` header. Use HTTPS outside loopback.

Generate a private token for a local test. Run the client and server with the
same token in their environments. The command below starts the server in the
background so you can run the smoke test from the same shell.

```sh
export MCP_ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
MCP_TRANSPORT=streamable-http uv run --locked hiringcafe-mcp &
```

For an HTTP client in Codex, use this block in place of the stdio configuration.
Start Codex with the same environment. Keep the token out of the file.

```toml
[mcp_servers.hiringcafe]
url = "http://127.0.0.1:8000/mcp"
bearer_token_env_var = "MCP_ACCESS_TOKEN"
tool_timeout_sec = 110
```

- `MCP_ACCESS_TOKEN` is mandatory. Use a random, printable ASCII value without
  whitespace. The local command refuses to start with a missing or invalid token.
- `MCP_HOST` defaults to `127.0.0.1`. `PORT` takes precedence over `MCP_PORT`,
  which defaults to `8000`.
- `MCP_ALLOW_SAVED_JOBS=1` exposes the **same host account** to every bearer
  holder. Leave this unset on shared deployments. The tool remains discoverable
  and returns a disabled message unless enabled.
- Send JSON to `POST /mcp`. The request limit is 64 KiB. Each request is
  independent. GET returns 405 and never opens a persistent event stream.

For self-hosting with Docker, supply the token at runtime and publish only the
loopback port. Stop any other server on that port first.

```sh
docker build -f Dockerfile.vercel -t hiringcafe-mcp .
docker run --rm --read-only --tmpfs /tmp -e MCP_ACCESS_TOKEN -p 127.0.0.1:8000:8000 hiringcafe-mcp
```

## Vercel deployment

Deploy the repository root using `vercel.json`. The Python Function in
`api/index.py` serves `/mcp` with a 120-second duration limit. Use separate
`MCP_ACCESS_TOKEN` secrets for preview and production. Redeploy after a change.
Leave the saved-jobs flag unset and keep account credentials off the host.

`/` and `/health` are static on Vercel. They can be healthy while MCP
authentication or HiringCafe is down. Run the checks below against the preview
URL before promoting. Review function errors, latency and compute usage after
rollout. If the live check fails after a release, revert to the last verified
deployment with equivalent access controls and repeat the checks.

There are no scheduled jobs or idle pollers. Each process permits two CLI
commands at once. Identical simultaneous reads share a call. When both slots
are occupied, a different request gets `retry_after: 5` in seconds. These
limits apply separately to each instance. Set traffic and spending limits at
the hosting layer for an internet-facing deployment.

The in-memory cache retains public reads for 60 seconds and failures for
15 seconds, up to 128 entries or 4 MiB of serialized keys and values.
`no_cache=true` requests a fresh search and discards the previous entry.
The CLI's disk cache is disabled for server calls.

## Release checks

Run the installed package tests from a clean checkout. They use an empty
credential store for account checks and require no live job search.

```sh
uv sync --locked --no-dev --no-editable
uv pip check
.venv/bin/python -m unittest discover -s tests -v
uv build
```

[CI](../.github/workflows/ci.yml) covers Python 3.11 through 3.14, linting,
formatting, type checks, the runtime dependency audit, the Vercel entry point
and a non-root container running with a read-only filesystem.

With the matching token in your environment, run the smoke test against a
running server. Substitute the trusted HTTPS preview URL for a remote test.

```sh
python3 scripts/smoke_http.py http://127.0.0.1:8000/mcp
python3 scripts/smoke_http.py http://127.0.0.1:8000/mcp --live-query "backend engineer"
```

The first command checks authentication, body limits, initialization,
concurrent tool discovery and invalid input. The second also contacts HiringCafe
and verifies a nonempty search, a positive count and a description with the
same job ID. Both exit with an error on failure. Neither prints tokens or jobs.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| HTTP 401 or 503 on POST | With 401, check the client's bearer token. With 503, check the server's token configuration and redeploy. |
| HTTP 403 on POST | Use a native client without an Origin header. Check any separate deployment protection. |
| `ok: false` | Read `error` and any `exit_code`, `stderr` or `retry_after`. Raw CLI errors are withheld. |
| CLI exit 1, 2 or 3 | Check upstream access, input or rate limits respectively. Back off on rate limits. |
| CLI exit 4 or 5 | The CLI session is missing or was rejected. Sign in under the local server account. |
| Missing CLI or unsupported options | Run `uv sync --locked` and launch through `uv run --locked`. The adapter can use the installed Python package when a console script is absent. |
| Timeout or invalid response | Check the CLI independently with `uv run --locked hiringcafe search --json -- "backend engineer"`. If access is blocked, use the HiringCafe website. |

This integration is unofficial. Upstream availability, response formats and
listings can change.
