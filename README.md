# HiringCafe MCP

Search [HiringCafe](https://hiringcafe.com) from Codex or another MCP client.
I made this for my own job search so I could compare roles and read full job
descriptions from the same workspace I use to code.

The server runs locally over stdio. You can search, count matches and read a
listing without an account. It can also read your saved jobs if you sign in
locally. It cannot apply for jobs or change your board.

## Quick start

Install [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer. From the
repository root, run the following commands to install and check the server.

```sh
uv sync --locked
uv run --locked python scripts/smoke_stdio.py
```

Copy [the Codex configuration](codex-config.example.toml) into your client
settings and replace the checkout path. Try “Find 25 backend engineering jobs
and show me the full description for the last one.”

## What changed in 0.3

One search can return **up to 25 unique listings**. Set `limit` from 1 to 25.
The total count can be much higher. HiringCafe's public search has no next
page, so refine the query when you want different results.

The server uses the public MCP transport and parsers from the unofficial
`hiringcafe-cli` package. Only saved-job reads start the CLI. No hosted
deployment or browser extension is required for local use.

## Documentation

- [Install, upgrade and roll back](docs/README.md#local-releases)
- [Tools and input limits](docs/README.md#tools-and-input-limits)
- [Saved jobs and account access](docs/README.md#optional-account-access)
- [HTTP and Docker](docs/README.md#http-access)
- [ChatGPT connectivity](docs/README.md#chatgpt-connectivity)
- [Monitoring and limits](docs/README.md#monitoring-and-limits)
- [Release checks](docs/README.md#release-checks)
- [Changes](CHANGELOG.md) and [contributing](CONTRIBUTING.md)
