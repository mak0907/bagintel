# Changelog

All notable changes to bagintel-mcp. Versions follow [Semantic Versioning](https://semver.org);
release tags are `mcp-vX.Y.Z`.

## Unreleased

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
