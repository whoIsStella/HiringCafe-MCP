# HiringCafe MCP

HiringCafe MCP connects [HiringCafe](https://hiringcafe.com) to Codex and other
apps that support the Model Context Protocol (MCP).

I made it for my own job search. I wanted to look up roles and read job
descriptions from the same workspace I use to code.

## What it does

- Search by keyword and see up to 10 matches alongside the total count.
- Read a full job description using the ID from a search.
- Count matches without fetching a list.
- Read your saved jobs with a local HiringCafe session.

The server uses the unofficial `hiringcafe-cli` package. It can read listings
and saved jobs. It cannot apply, save a job or change its stage.

## Get started

[Connect over stdio](docs/README.md#get-started) with Python 3.11 or newer
and [uv](https://docs.astral.sh/uv/). Public searches work without signing in.

**Upgrading to 0.2**
HTTP now requires a bearer token, including on localhost. Saved jobs are
disabled over HTTP by default. Search accepts only `pages=1`. If you need
different matches, narrow the query.

## Documentation

- [Tools and input limits](docs/README.md#tools-and-input-limits)
- [Signing in to read saved jobs](docs/README.md#optional-account-access)
- [Connecting over HTTP](docs/README.md#http-access)
- [Deploying on Vercel](docs/README.md#vercel-deployment)
- [Testing a release](docs/README.md#release-checks)
- [Troubleshooting](docs/README.md#troubleshooting)
