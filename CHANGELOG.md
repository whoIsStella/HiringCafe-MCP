# Changelog

## 0.3.0 (release candidate)

- Search returns up to 25 unique listings per request. Set `limit=10` to keep
  the previous search size. Page numbers beyond one remain unsupported.
- Public reads use the pinned Python client's MCP transport and response parser.
  Saved-job reads use the CLI from the server's environment.
- Added rate limits, upstream backoff, private metrics and an option to disable
  saved jobs on all transports.
- Added local installation and rollback checks, a synthetic concurrency benchmark,
  secret scanning and a scheduled public integration test.
- Renamed the self-hosted container recipe to `Dockerfile` and disabled automatic
  Vercel Git deployments in the repository configuration.

## 0.2.0 (previous candidate)

- Required bearer authentication for HTTP and made account reads opt-in over HTTP.
- Switched public reads to the supported single-page API through the CLI.
- Added installed-package tests across Python 3.11 through 3.14.
