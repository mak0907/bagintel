# Changelog

All notable changes to bagintel-mcp. Versions follow [Semantic Versioning](https://semver.org);
release tags are `mcp-vX.Y.Z`.

## 0.1.0 (2026-12-12)

First release. Requires bagintel 0.2 (`bagintel[all]>=0.2,<0.3`) and the MCP Python SDK
v2 (`mcp>=2.3,<3`).

### Server

- `bagintel-mcp` console script: an MCP server over stdio. Logs go to stderr; stray
  stdout output cannot reach the protocol stream.
- Options: `--root DIR` (repeatable) / `BAGINTEL_MCP_ROOTS` limit bags, definitions and
  outputs to those folders (symlinks resolved first; `[path_not_allowed]` otherwise).
  `--max-result-chars N` / `BAGINTEL_MCP_MAX_RESULT_CHARS` sets the size budget
  (default 40,000).
- Bag work runs in a worker thread: long calls report MCP progress, and cancelling a
  call stops the scan.

### Read-only tools

- `inspect_bag`, `list_topics`, `topic_rates`, `analyze_quality`, `check_sync`,
  `preview_messages`, `list_fields`, `list_profiles`. The analysis results are
  bagintel's own JSON documents (`schema_version` 1).
- Size budget: larger results are summarized (key numbers per topic, every issue
  kept); if still too large, healthy topics are left out first. Reduced results carry
  `mcp_result` naming every omitted topic. `detail` argument (`auto`, `summary`,
  `full`) on the per-topic tools.
- `preview_messages` returns compact nested JSON (field name -> value).

### Tools that write files

- `export_fields` (one topic to CSV/Parquet), `export_all_topics` (one file per topic;
  unexportable topics listed with the reason) and `build_report` (HTML, Markdown, JSON,
  plots). Absolute output paths only, never into the bag directory, no overwrite
  unless `overwrite=true`; optional packages checked before the bag is read.
- Files the server writes are published as MCP resources
  (`bagintel://outputs/<n>/<name>`: Markdown, JSON, CSV, HTML, PNG up to 5 MB).

### Prompt

- `diagnose_bag(path)`: inspect, rates, quality and sync checks, then a short verdict
  with evidence.

### Errors

- Failures reach the model as `[code] message` plus a `hint:` line, with CLI wording
  translated into tool arguments; unexpected exceptions as `[internal_error]`, without
  a traceback.

### Testing

- In-process tool tests on bagintel's fixture bags, a stdio round trip through the
  console script, a check that stdout carries only JSON-RPC even when a tool prints,
  and a rule that only `bagintel.api` is imported.
- Checked with the MCP Inspector CLI and with headless Claude Code on seven realistic
  requests (`scripts/agent_check.py`, manual).
