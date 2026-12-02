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