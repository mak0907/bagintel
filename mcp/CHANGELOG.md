# Changelog

All notable changes to bagintel-mcp. Versions follow [Semantic Versioning](https://semver.org);
release tags are `mcp-vX.Y.Z`.

## Unreleased

### Phase 5: real-client testing

- Checked with the MCP Inspector CLI and with headless Claude Code on seven realistic
  requests: right tools and arguments every time, no tool description needed changing.
- `scripts/agent_check.py`: repeatable real-agent check for releases (manual).
- `scripts/make_many_topics_bag.py`: 60-topic test bag for size-budget checks.

### Phase 4: write tools, resources, prompt

- `export_fields` (one topic to CSV/Parquet), `export_all_topics` (one file per
  topic, unexportable topics listed with the reason) and `build_report` (HTML,
  Markdown, JSON, plots). Marked as writing tools; absolute output paths only;
  optional packages checked before the bag is read.
- Files the server writes are published as MCP resources
  (`bagintel://outputs/<n>/<name>`: text, JSON, CSV, HTML, PNG up to 5 MB).
- `diagnose_bag` prompt: the inspect, rates, quality, sync flow and a short verdict.
- Depends on `bagintel[all]`, so Parquet and the HTML report work out of the box.

### Phase 3: safety and output size

- Size budget (`--max-result-chars`, default 40,000): larger results are summarized
  (key numbers per topic, every issue kept); if still too large, healthy topics are
  left out first. Reduced results carry `mcp_result` naming every omitted topic.
  `detail` argument (`auto`, `summary`, `full`) on the per-topic tools.
- Allowed folders (`--root`, `BAGINTEL_MCP_ROOTS`): bag and definition paths outside
  them are refused with `[path_not_allowed]`; symlinks are resolved first.
- Bag work runs in a worker thread: long tools report MCP progress, and cancelling a
  call sets bagintel's cancel token so the scan stops.
- `list_profiles` also reports the allowed folders and the size budget.

### Phase 2: read-only bag tools

- `inspect_bag`, `list_topics`, `topic_rates`, `analyze_quality`, `check_sync`,
  `preview_messages`, `list_fields`: each calls `bagintel.api` and returns its JSON
  document. Parameters are typed and described for the model (choices as enums, limits
  checked before the tool runs).
- `preview_messages` returns compact nested JSON (field name -> value) instead of the
  GUI's display tree: about a quarter of the size.
- Error text uses tool terms: CLI flags and commands in bagintel's messages and hints
  (`--msg-defs`, `bagintel topics --check-decode`) become tool arguments and names.
- The server instructions describe the typical flow between the tools.

### Phase 1: skeleton

- `bagintel-mcp` console script: an MCP server over stdio, built on the MCP Python SDK
  v2 (`MCPServer`). Logs go to stderr; the SDK keeps stray stdout output off the
  protocol stream.
- `list_profiles` tool: built-in ROS 2 type profiles plus bagintel and server versions.
- Error mapping (`@tool_errors`): bagintel errors reach the model as `[code] message`
  with the hint; unexpected exceptions as `[internal_error]`, without a traceback.
- Tests: in-process tool and error tests, a stdio round trip through the console
  script, a check that stdout carries only JSON-RPC even when a tool prints, and a rule
  that only `bagintel.api` is imported.
