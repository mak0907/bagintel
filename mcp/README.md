# bagintel-mcp

An [MCP](https://modelcontextprotocol.io) server that lets coding agents (Claude Code,
Cursor, Codex, Gemini CLI, VS Code and others) inspect and analyze **ROS 2 bags** with
[bagintel](https://github.com/mak0907/bagintel), **without installing ROS**.

> **Status: pre-alpha.** All tools work: read-only analysis, exports and reports, with
> size limits, allowed folders, progress and cancel. Not yet on PyPI (it needs
> bagintel 0.2.0).

- **Read-only:** bags are never modified. Every tool is marked `readOnlyHint`.
- **Local:** runs as a subprocess of your agent over stdio. Bag paths are paths on your
  machine.
- **Honest errors:** a failed call returns `[code] message` plus a `hint:` line the
  agent can act on, e.g. `[invalid_input] Topic(s) not in bag: /missing.` /
  `hint: Available topics: /imu, /odom`.

## Tools

All tools are read-only. Typical flow: `inspect_bag` first, then the others.

| Tool | What it does |
|---|---|
| `inspect_bag` | **Start here.** Format, distro, time range, counts, sizes, every topic, and the issues found |
| `list_topics` | Topic table (type, count, schema source, QoS, optional decode check), sortable |
| `topic_rates` | Real publication rates, jitter, gaps, duplicate and backward timestamps, on log and/or header time |
| `analyze_quality` | Decodes everything: decode status, frame IDs, NaN/inf, odometry, IMU, LaserScan, JointState, image/point-cloud, TF tree |
| `check_sync` | Timestamp alignment of target topics against a reference topic (matches, offsets, histogram) |
| `preview_messages` | The first messages of one topic as compact nested JSON (up to 20) |
| `list_fields` | Every field path of a topic's type, with ROS type, numeric and array flags |
| `list_profiles` | Built-in ROS 2 type profiles, the default, and the bagintel / server versions |

Tools that **write files** (marked as such, so agents can ask before running them):

| Tool | What it writes |
|---|---|
| `export_fields` | One topic's fields to `.csv` or `.parquet`, with a `.meta.json` provenance sidecar |
| `export_all_topics` | Every exportable topic (or the given ones), all fields, one file per topic; the rest are listed with the reason |
| `build_report` | `report.html` (self-contained), `report.md` and/or `report.json`, with plots |

Outputs go only to the absolute path given, never into the bag directory, never over
existing files unless `overwrite=true`, and inside the allowed folders when `--root`
is set. Small outputs (`.md`, `.json`, `.csv`, `.html`, `.png` up to 5 MB) are also
MCP resources (`bagintel://outputs/<n>/<name>`) the agent can read; only files the
server wrote are exposed.

**Prompt:** `diagnose_bag(path)` walks an agent through inspect, rates, quality and
sync checks and asks for a short verdict with evidence.

The bag tools take `ros_profile` and `msg_defs` for bags without embedded definitions,
and the analysis tools take `topics`, `start_s` and `end_s` to narrow the work.
The inspect, topics, rates, analysis and sync results are bagintel's own JSON
documents (`schema_version` 1), the same as `bagintel <command> --json` prints.

Speed, measured on a 531 MB, 2-minute MCAP bag (lidar, camera, IMU, odometry, TF):
`inspect_bag` 0.1 s, `topic_rates` 0.6 s, `check_sync` 0.5 s, `analyze_quality` 2.4 s.
Results are 3-11k characters. On large bags with many topics, pass `topics` to keep
results small.

## Large bags, safety and long calls

- **Size budget.** Results over the budget (default 40,000 characters, about 10k
  tokens) are summarized: key numbers per topic, every issue kept. If that is still too
  big, whole topics are left out, healthy ones first, so topics with errors and warnings
  stay. A reduced result has an `mcp_result` object that names every omitted topic and
  says how to get the rest. Each per-topic tool takes `detail`: `auto` (default),
  `summary` or `full`. Measured on a 60-topic bag, `topic_rates` goes from 93k to 31k
  characters with no topic left out.
- **Allowed folders.** Start the server with `--root DIR` (repeatable) or
  `BAGINTEL_MCP_ROOTS=DIR1:DIR2` to allow only bags, definitions and outputs inside
  those folders; symlinks are resolved first. Without it, any path the user can read
  is allowed.
- **Progress and cancel.** Long calls (`topic_rates`, `analyze_quality`, `check_sync`)
  send MCP progress notifications. Cancelling a call stops the bag scan; it does not
  keep running in the background.

```text
bagintel-mcp [--root DIR]... [--max-result-chars N]
  env: BAGINTEL_MCP_ROOTS (separated by ':'), BAGINTEL_MCP_MAX_RESULT_CHARS
```

## Tested with

- **MCP Inspector** (CLI): tools, prompts and resources list; tool calls and errors.
- **Claude Code** (headless, only this server, `--root` set), seven scenarios from
  `scripts/agent_check.py`: every one chose the right tools with the right arguments
  in 2-4 turns, read the numbers correctly, followed `hint:` lines (`msg_defs`,
  `--root`) and explained summarized results honestly. $0.03-0.19 per request.
- Not yet tried: Cursor, Codex CLI, Gemini CLI, VS Code. They use the same stdio
  protocol; reports welcome.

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
.venv/bin/pip install -e "..[all]"          # bagintel from the repo root, with extras
.venv/bin/pip install "mcp>=2.3,<3" "pytest>=9.2,<10" "ruff>=0.17,<0.18"
.venv/bin/pip install --no-deps -e .        # bagintel-mcp (skips the >=0.2 pin)
.venv/bin/python -m pytest
.venv/bin/ruff check src tests
```

Try it by hand with the MCP Inspector (needs Node.js):
`npx @modelcontextprotocol/inspector .venv/bin/bagintel-mcp` (a web UI), or
`npx @modelcontextprotocol/inspector --cli .venv/bin/bagintel-mcp --method tools/list`.

Check it with a real agent before a release (manual, costs about $0.70):
`.venv/bin/python scripts/agent_check.py` runs headless Claude Code with only this
server against seven realistic requests (diagnose, sync, export, custom types, report,
a result over the size budget, a refused path) and checks the tools it chose. Read the
answers it prints too.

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
