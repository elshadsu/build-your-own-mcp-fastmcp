# Your server

Your Log Triage server goes in this folder. It starts empty apart from this file: you and your coding agent write all of it, one practice at a time, and it keeps growing here from one practice to the next.

Start with [1-surface-and-contract/README.md](../1-surface-and-contract/README.md). Each practice's README shows what this folder holds once that practice is done.

## Command line

| Flag | Meaning | Default |
|---|---|---|
| `--root DIR` | The log root. Every `path` argument is resolved under it. Required | none |
| `--reports DIR` | Where `save_finding` writes | `reports` |
| `--read-only` | Do not register `save_finding` | off |
| `--scan-ttl SECONDS` | How long a `scan_id` works, 1 or more. A value below 1 exits with code 2 | `900` |
| `--log-level LEVEL` | `debug`, `info`, `warning` or `error`: the server's own logging threshold. An unknown level exits with code 2. At `debug` every tool call writes one stderr line containing `tool=<name>`; a masked unexpected error writes its detail at `error`. Every log line goes to stderr, none to stdout | `warning` |
| `--http HOST:PORT` | Serve streamable HTTP at `/mcp` on this address instead of stdio, for example `127.0.0.1:8765`. Needs `LOG_TRIAGE_TOKENS`. A value without a host and a port exits with code 2 | stdio |

## HTTP

`--http HOST:PORT` serves stateless streamable HTTP at `/mcp` instead of stdio. The bearer tokens come from the environment variable `LOG_TRIAGE_TOKENS`, a comma-separated list of `token=principal` or `token=principal:read-only`; without it the server exits with code 2. A request needs an `Authorization: Bearer <token>` header naming one of them (otherwise 401), and an `Origin` header, when present, must be `http://localhost` or `http://127.0.0.1`, with or without a port (otherwise 403). With `--http` nothing is written to stdout.

```
set -a; . 4-agents-and-clients/tokens.example.env; set +a
uv run --project solution log-triage --root s3_logs --reports reports --http 127.0.0.1:8765
```

## Tests

Run the server's own tests from the repository root:

```
uv run --project solution pytest solution/tests
```

`uv sync --project solution` installs the `dev` group (pytest and pytest-asyncio) with the server. One layer runs alone, for example `uv run --project solution pytest solution/tests/unit`.

## Probe

`solution/scripts/probe.py` starts the server over stdio, sends five requests in an order a careless host might (a scan nobody made, a real scan, the same scan after it expired, an unknown argument, a path that climbs out of the root) and prints one `step <k> <name>: <tool> -> <outcome>` line for each. It exits 0 only when every step got its expected answer.

```
uv run --project solution python solution/scripts/probe.py --root s3_logs
```
