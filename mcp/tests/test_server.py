"""In-process tests: tool registration, results and error mapping."""

from __future__ import annotations

import asyncio
from typing import Any

from bagintel import api
from conftest import error_text
from mcp import Client

from bagintel_mcp import __version__
from bagintel_mcp.errors import tool_errors
from bagintel_mcp.server import build_server


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _call(server: Any, tool: str, args: dict | None = None) -> Any:
    async with Client(server) as client:
        return await client.call_tool(tool, args or {})


async def _tools(server: Any) -> list:
    async with Client(server) as client:
        return (await client.list_tools()).tools


def test_server_identifies_itself() -> None:
    server = build_server()
    assert server.name == "bagintel"
    assert "never modified" in (server.instructions or "")


READ_ONLY_TOOLS = ["list_profiles", "inspect_bag", "list_topics", "topic_rates",
                   "analyze_quality", "check_sync", "preview_messages", "list_fields"]
WRITE_TOOLS = ["export_fields", "export_all_topics", "build_report"]


def test_every_tool_is_annotated_and_documented() -> None:
    tools = _run(_tools(build_server()))
    assert [t.name for t in tools] == READ_ONLY_TOOLS + WRITE_TOOLS
    for t in tools:
        assert t.annotations.read_only_hint is (t.name in READ_ONLY_TOOLS), t.name
        assert t.annotations.open_world_hint is False, t.name
        assert t.description and len(t.description) > 40, t.name
        # structured results need a typed return annotation, e.g. dict[str, Any], not dict
        assert t.output_schema is not None, f"{t.name} returns unstructured output"
        assert "ctx" not in t.input_schema["properties"], t.name
    for t in tools:
        if t.name in WRITE_TOOLS:
            assert t.annotations.destructive_hint is True, t.name  # overwrite=true replaces


def test_list_profiles() -> None:
    r = _run(_call(build_server(), "list_profiles"))
    assert not r.is_error
    doc = r.structured_content
    assert doc["profiles"] == list(api.available_profiles())
    assert doc["default"] == api.DEFAULT_PROFILE in doc["profiles"]
    assert (doc["bagintel_version"], doc["server_version"]) == (api.__version__, __version__)


def _server_with_failing_tools() -> Any:
    server = build_server()

    @server.tool()
    @tool_errors
    def bad_bag(path: str) -> dict:
        """Fails like a corrupt bag."""
        raise api.BagReadError(f"{path} is truncated", hint="re-record or repair it")

    @server.tool()
    @tool_errors
    def no_hint() -> dict:
        """Fails without a hint."""
        raise api.InvalidInputError("unknown topic /nope")

    @server.tool()
    @tool_errors
    def crash() -> dict:
        """Fails like a bug."""
        raise ZeroDivisionError("division by zero")

    return server


def test_expected_error_reaches_the_model_with_code_and_hint() -> None:
    r = _run(_call(_server_with_failing_tools(), "bad_bag", {"path": "x.mcap"}))
    assert error_text(r) == "[bag_unreadable] x.mcap is truncated\nhint: re-record or repair it"


def test_error_without_hint() -> None:
    r = _run(_call(_server_with_failing_tools(), "no_hint"))
    assert error_text(r) == "[invalid_input] unknown topic /nope"


def test_unexpected_error_is_reported_without_traceback() -> None:
    r = _run(_call(_server_with_failing_tools(), "crash"))
    text = error_text(r)
    assert text.startswith("[internal_error] ZeroDivisionError: division by zero")
    assert "bug in bagintel" in text and "Traceback" not in text


def test_decorator_keeps_the_input_schema() -> None:
    tools = {t.name: t for t in _run(_tools(_server_with_failing_tools()))}
    schema = tools["bad_bag"].input_schema
    assert schema["required"] == ["path"]
    assert schema["properties"]["path"]["type"] == "string"


def test_cli_terms_become_tool_terms() -> None:
    from bagintel_mcp.errors import to_tool_terms

    assert to_tool_terms("run 'bagintel topics --check-decode', then --msg-defs DIR") == \
        "run 'list_topics check_decode=true', then msg_defs DIR"
    assert to_tool_terms("use --start/--end") == "use start_s/end_s"
    # options without a tool equivalent, and look-alikes, stay as they are
    assert to_tool_terms("Pass --overwrite to replace it.") == "Pass overwrite=true to replace it."
    assert to_tool_terms("--out-dir, --out") == "out_dir, out"
    assert to_tool_terms("--config, --start-time, x--end") == "--config, --start-time, x--end"
