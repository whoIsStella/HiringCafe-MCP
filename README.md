# HiringCafe MCP

HiringCafe MCP connects [HiringCafe](https://hiringcafe.com) to Codex and other
apps that support the Model Context Protocol (MCP).

I made it for my own job search. I wanted to look up roles and read job
descriptions from the same workspace I use to code.

## What it does

- Search for jobs by keyword.
- Read a full job description using its ID.
- Count the jobs that match a search.
- Read your saved jobs when you're signed in.

The server uses the unofficial `hiringcafe-cli` package. It is read-only: it
cannot submit applications, save jobs, or change stages on your saved-job board.

## Documentation

[Start with the setup guide](docs/README.md#get-started) to install the server
and connect it to Codex. You'll need Python 3.11 or newer and `uv`.

The guide also covers:

- [Available tools and input limits](docs/README.md#tools-and-input-limits)
- [Signing in to read saved jobs](docs/README.md#optional-account-access)
- [Connecting over HTTP](docs/README.md#http-access)
- [Deploying on Vercel](docs/README.md#vercel-deployment)
- [Troubleshooting](docs/README.md#troubleshooting)

This is an unofficial HiringCafe integration.
