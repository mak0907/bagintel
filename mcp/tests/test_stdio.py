"""Subprocess tests: the server as agents run it, over real stdin/stdout."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

ENTRY_POINT = Path(sys.executable).with_name("bagintel-mcp")


def _command() -> list[str]:
    """The installed console script (what agents start), else ``python -m``."""
    if ENTRY_POINT.exists():
        return [str(ENTRY_POINT)]
    found = shutil.which("bagintel-mcp")
    return [found] if found else [sys.executable, "-m", "bagintel_mcp.server"]


def test_console_script_is_installed() -> None:
    if not ENTRY_POINT.exists() and not shutil.which("bagintel-mcp"):
        pytest.fail("bagintel-mcp is not on PATH: install the package (pip install -e .)")


def test_agent_round_trip_over_stdio() -> None:
    cmd = _command()

    async def go() -> tuple[list[str], dict]:
        params = StdioServerParameters(command=cmd[0], args=cmd[1:])
        async with Client(params, read_timeout_seconds=30) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool("list_profiles", {})
            assert not result.is_error
            return names, result.structured_content

    names, doc = asyncio.run(go())
    assert "list_profiles" in names
    assert "jazzy" in doc["profiles"]


# A server with one tool that writes to stdout in every way a careless library could.
NOISY_SERVER = textwrap.dedent("""
    import logging, os, sys
    from typing import Any
    from bagintel_mcp.errors import tool_errors
    from bagintel_mcp.server import build_server

    server = build_server()

    @server.tool()
    @tool_errors
    def noisy() -> dict[str, Any]:
        '''Writes garbage to stdout.'''
        print("stray print")
        sys.stdout.write("stray write\\n"); sys.stdout.flush()
        os.write(1, b"stray fd write\\n")
        logging.getLogger("x").warning("stray log")
        return {"ok": True}

    server.run("stdio")
""")


def test_stdout_carries_only_protocol_messages() -> None:
    """Every stdout line is JSON-RPC, even when a tool prints: the SDK diverts fd 1 to
    stderr while serving. Guards against an SDK upgrade that drops this protection."""
    proc = subprocess.Popen([sys.executable, "-c", NOISY_SERVER], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.stdin and proc.stdout

    def send(msg: dict) -> None:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "test", "version": "0"}}})
        lines = [proc.stdout.readline()]
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        for i, tool in enumerate(["noisy", "list_profiles"], start=2):
            send({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                  "params": {"name": tool, "arguments": {}}})
            lines.append(proc.stdout.readline())
        proc.stdin.close()
        rest, err = proc.stdout.read(), proc.stderr.read() if proc.stderr else ""
        assert proc.wait(timeout=30) == 0
    finally:
        proc.kill()

    lines += rest.splitlines()
    messages = [json.loads(line) for line in lines if line.strip()]  # fails on stray text
    assert all(m.get("jsonrpc") == "2.0" for m in messages)
    by_id = {m["id"]: m for m in messages if "id" in m}
    assert by_id[2]["result"]["structuredContent"] == {"ok": True}
    assert "jazzy" in by_id[3]["result"]["structuredContent"]["profiles"]
    for stray in ("stray print", "stray write", "stray fd write", "stray log"):
        assert stray in err
