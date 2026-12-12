# bagintel-mcp

An [MCP](https://modelcontextprotocol.io) server that lets coding agents (Claude Code,
Cursor, Codex, Gemini CLI, VS Code and others) inspect and analyze **ROS 2 bags** with
[bagintel](https://github.com/mak0907/bagintel), **without installing ROS**.

> **Status: pre-alpha (Phase 1 skeleton).** The server runs and has one tool,
> `list_profiles`. The bag tools (inspect, topics, rates, analyze, sync, preview,
> fields) come next.

- **Read-only:** bags are never modified. Every tool is marked `readOnlyHint`.
- **Local:** runs as a subprocess of your agent over stdio. Bag paths are paths on your
  machine.
- **Honest errors:** a failed call returns `[code] message` plus a `hint:` line the
  agent can act on, e.g. `[schema_definition] ...` / `hint: pass ros_profile="foxy"`.

## Tools

| Tool | What it does |
|---|---|
| `list_profiles` | Built-in ROS 2 type profiles, the default, and the bagintel / server versions |

## Install

Needs Python 3.12+ on Linux. Once released on PyPI, agents can run it with no install
step through [uv](https://docs.astral.sh/uv/): the command is `uvx bagintel-mcp`.
Or install it yourself: `pipx install bagintel-mcp` (the command is then `bagintel-mcp`).

## Add it to your agent

Each agent needs only the command. Replace `uvx bagintel-mcp` with the full path to
`bagintel-mcp` if you installed it in a virtual environment. Config file locations
change between agent versions: check your agent's MCP documentation if one does not work.

**Claude Code**

```bash
claude mcp add bagintel -- uvx bagintel-mcp            # just you
claude mcp add --scope project bagintel -- uvx bagintel-mcp   # shared via .mcp.json
```

**Cursor** (`.cursor/mcp.json`), **Gemini CLI** (`~/.gemini/settings.json`), and other
clients that use the `mcpServers` format:

```json
{ "mcpServers": { "bagintel": { "command": "uvx", "args": ["bagintel-mcp"] } } }
```

**VS Code** (`.vscode/mcp.json`):

```json
{ "servers": { "bagintel": { "type": "stdio", "command": "uvx", "args": ["bagintel-mcp"] } } }
```

**Codex CLI** (`~/.codex/config.toml`):

```toml
[mcp_servers.bagintel]
command = "uvx"
args = ["bagintel-mcp"]
```

## Develop

This package lives in the `mcp/` folder of the bagintel repository and uses only
`bagintel.api`, bagintel's public and versioned Python API (a test enforces this).
Until bagintel 0.2.0 is on PyPI, install it against the bagintel code in this repo:

```bash
cd mcp
python3 -m venv .venv
.venv/bin/pip install -e ..                 # bagintel from the repo root
.venv/bin/pip install "mcp>=2.3,<3" "pytest>=9.2,<10" "ruff>=0.17,<0.18"
.venv/bin/pip install --no-deps -e .        # bagintel-mcp (skips the >=0.2 pin)
.venv/bin/python -m pytest
.venv/bin/ruff check src tests
```

Try it by hand with the MCP Inspector (needs Node.js):
`npx @modelcontextprotocol/inspector .venv/bin/bagintel-mcp`

Rules for new tools:

- Call `bagintel.api` only; no analysis logic here.
- Decorate with `@tool_errors` (below `@server.tool(...)`) so failures reach the model
  as `[code] message` + hint instead of a bare "Error executing tool".
- Return `dict[str, Any]` (not bare `dict`), so the result is structured JSON.
- Pass `annotations=READ_ONLY` for tools that do not write files.
- Write the docstring for a model: what it returns, when to use it, units.

## Versions

`bagintel-mcp` has its own version and release tags (`mcp-vX.Y.Z`), separate from
bagintel's (`vX.Y.Z`). Each release depends on one bagintel minor series
(currently `bagintel>=0.2,<0.3`).
