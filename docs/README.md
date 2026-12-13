# HiringCafe MCP guide

[Back to the README](../README.md)

## Get started

Install Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). Run the
commands in this guide from the repository root after cloning.

```sh
git clone --branch harden/production-readiness https://github.com/whoIsStella/HiringCafe-MCP.git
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

## Local releases

For a stable Linux or macOS install, run the installer from a trusted checkout.
It uses `uv` to install the locked package in a fresh environment, checks the
dependencies, starts the server and verifies all four tools before switching
the `current` link. It leaves the previous environment available for rollback.

```sh
python3 scripts/local_release.py install
python3 scripts/local_release.py check
```

Use the absolute path printed by the installer as the Codex command. Remove
the `args` line from the checkout configuration above. Replace `/home/you`
with your own home directory.

```toml
[mcp_servers.hiringcafe]
command = "/home/you/.local/share/hiringcafe-mcp/current/bin/hiringcafe-mcp"
startup_timeout_sec = 20
tool_timeout_sec = 110
```

To upgrade, run `install` from the new checkout and restart the client.
If an upgrade fails its live check, run `python3 scripts/local_release.py rollback`
and restart. Rollback checks the previous build before switching. A first
install has no rollback target. Existing server processes keep their current
version until restarted. Use `--root` to select a separate install directory
for a rehearsal. Old builds stay on disk. Keep the directories referenced by
`current`, `previous` or a running server.

## Tools and input limits

| Tool | Result |
| --- | --- |
| `search_jobs(query, pages=1, no_cache=false, limit=25)` | Between zero and 25 unique summaries in `result.jobs`, with the total in `result.totalCount`. |
| `count_jobs(query)` | The number of matches in `count`. Fetches the smallest result set needed to get the count. |
| `show_job(object_id)` | A single `job` with a description. Pass the exact `id` from search. |
| `list_saved_jobs()` | The host account's saved `jobs` and stages, subject to the access rules below. |

`limit` accepts integers from 1 through 25. The CLI's search command requests
10 rows. This adapter supplies the limit directly to the public MCP tool in
a single request. It preserves rank and keeps the first occurrence of each
job ID. A search with 250 matches can return at most 25 jobs.
`result.returned_jobs` counts unique listings, `result.truncated` flags omitted
matches and `result.paginationSupported` is false. Only `pages=1` is valid.
Use the returned `hiringCafeUrl` as supplied. An employer URL may be absent.

Queries and IDs must contain 1 to 1,024 printable characters after trimming.
Public reads have a 30-second network budget including transient retries.
Saved-job subprocesses have a 60-second timeout. Tool results over 512 KiB
are rejected before MCP serialization.

Check for both a protocol error and `ok: false` in structured content.
A failed read tells you nothing about how many jobs match.

## Optional account access

Sign in locally as the same user who runs the server. The following check
reads the board without printing any private listings.

```sh
uv run --locked hiringcafe auth login --email YOU@example.com
uv run --locked python scripts/smoke_stdio.py --saved-jobs
```

The pinned CLI reads up to 20 board entries. This is separate from the
25-result public search limit. The CLI owns credential storage. Keep its session outside the checkout, build
context and logs. Saved-job results are never cached. Set
`MCP_DISABLE_SAVED_JOBS=1` to block private reads on both transports.
This setting takes precedence over the HTTP opt-in.

## ChatGPT connectivity

A local Codex connection and a ChatGPT plugin are separate. For a private
ChatGPT connection, see [OpenAI's Secure MCP Tunnel guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels).
A supported workspace, appropriate permissions and a running tunnel client
on the server machine are required. Use the installed stdio command with
`MCP_DISABLE_SAVED_JOBS=1` and keep runtime keys outside the checkout.
No tunnel is created by this project.

After connecting, check that ChatGPT discovers the four tools above and that
`search_jobs` advertises a maximum of 25. Ask for a broad search, then compare
the ID from the last result with `show_job`. A browser relay with a
`browser_status` tool is a separate integration.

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
docker build -t hiringcafe-mcp .
docker run --rm --read-only --tmpfs /tmp -e MCP_ACCESS_TOKEN -p 127.0.0.1:8000:8000 hiringcafe-mcp
```

## Monitoring and limits

The adapter runs on demand. It has no background poller. The repository sets
`git.deploymentEnabled` to false in `vercel.json` to prevent automatic Vercel
builds. This does not remove existing deployments.

- Each process allows two distinct upstream reads at once. Identical concurrent
  requests share a read. Excess requests get `retry_after: 5` in seconds.
- Public reads can burst to 30, then refill at one per second. An upstream
  429 pauses new public reads for 30 seconds. Cached entries remain available.
- Authenticated HTTP requests share one bucket per process, with a burst of
  60 and a refill of two per second. HTTP 429 includes `Retry-After`.
- Cache entries expire after 60 seconds for successful public reads or 15
  seconds for failures. Responses with retry instructions are never retained.
  The cache holds up to 128 entries and 4 MiB of serialized keys and values.
  `no_cache=true` discards the cached search for that query and limit.

`GET /health` is a public process check. It makes no upstream request.
`GET /metrics` requires the same bearer as `/mcp` and reports aggregate read
counts, cache hits, failures, throttling and p95 latency over the last 256
reads. It carries no queries, job IDs, credentials or saved listings. Three
consecutive failed public reads trigger a warning on stderr. The next
successful public read resets the alert. Restarting the server resets counters.

## Release checks

Start with [the offline checks](../CONTRIBUTING.md). Then run the live
stdio check against a broad public search.

```sh
uv run --locked python scripts/smoke_stdio.py --live-query "backend engineer" --min-results 25
```

For local HTTP, use the same shell environment as the server.

```sh
python3 scripts/smoke_http.py http://127.0.0.1:8000/mcp
python3 scripts/smoke_http.py http://127.0.0.1:8000/mcp --live-query "backend engineer" --min-results 25
```

The live checks require the specified number of distinct IDs, a positive
count and a full description matching the last ID. They print no tokens or
listing data. The HTTP check also verifies authentication, request size,
private metrics, tool discovery and invalid input.

[The live workflow](../.github/workflows/live.yml) checks a public search
without credentials. It requires at least 11 jobs to detect a regression to
the old cap. A failed run generates a GitHub Actions failure annotation.
The weekly schedule takes effect once the workflow is on the default branch.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| HTTP 401 or 503 on POST | With 401, check the client's bearer token. With 503, check the server's token configuration and restart. |
| HTTP 403 on POST | Use a native client without an Origin header. Check any separate deployment protection. |
| `ok: false` | Read `error` and any `exit_code`, `stderr` or `retry_after`. Raw CLI errors are withheld. |
| CLI exit 1, 2 or 3 | Check upstream access, input or rate limits respectively. Back off on rate limits. |
| CLI exit 4 or 5 | The CLI session is missing or was rejected. Sign in under the local server account. |
| Missing CLI or unsupported options | Run `uv sync --locked` and launch through `uv run --locked`. The adapter can use the installed Python package when a console script is absent. |
| Proxy connection failure | If the shell works but the MCP client fails, forward only the proxy and CA settings you need. See the commented line in the Codex example. |
| Timeout or invalid response | Check the CLI independently with `uv run --locked hiringcafe search --json -- "backend engineer"`. If access is blocked, use the HiringCafe website. |

This integration is unofficial. Upstream availability, response formats and
listings can change.
