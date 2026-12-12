# Changelog

All notable changes to bagintel-mcp. Versions follow [Semantic Versioning](https://semver.org);
release tags are `mcp-vX.Y.Z`.

## Unreleased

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
