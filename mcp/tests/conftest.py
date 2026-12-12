"""Fixture bags come from bagintel's generator in the repository (../scripts)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture(scope="session")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Directory with every generated fixture bag."""
    if not (SCRIPTS / "generate_fixtures.py").exists():
        pytest.skip("needs the bagintel repository (scripts/generate_fixtures.py)")
    sys.path.insert(0, str(SCRIPTS))
    import generate_fixtures

    dest = tmp_path_factory.mktemp("fixtures") / "generated"
    generate_fixtures.main(dest)
    return dest


@pytest.fixture(scope="session")
def call():
    """``call(tool, **arguments)`` -> CallToolResult, against a fresh in-process server."""
    from mcp import Client

    from bagintel_mcp.server import build_server

    async def _call(tool: str, args: dict[str, Any]) -> Any:
        async with Client(build_server()) as client:
            return await client.call_tool(tool, args)

    return lambda tool, **args: asyncio.run(_call(tool, args))


def error_text(result: Any) -> str:
    """The tool's own error message; the SDK prefixes "Error executing tool <name>: "."""
    assert result.is_error, result
    text = result.content[0].text
    prefix, sep, own = text.partition(": ")
    assert prefix.startswith("Error executing tool") and sep, text
    return own
