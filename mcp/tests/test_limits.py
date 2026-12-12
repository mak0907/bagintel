"""Phase 3: size budget, allowed folders, progress and cancellation."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

import anyio
import pytest
from bagintel import api
from conftest import error_text
from mcp import Client

from bagintel_mcp import jobs
from bagintel_mcp.config import Config, parse
from bagintel_mcp.server import build_server
from bagintel_mcp.shrink import fit, size


def _call(server: Any, tool: str, **args: Any) -> Any:
    async def go() -> Any:
        async with Client(server) as client:
            return await client.call_tool(tool, args)
    return asyncio.run(go())


# ---- size budget ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def rates_doc(fx: Path) -> dict:
    return api.rates_to_json(api.analyze_rates(fx / "timing_mcap"))


def test_small_results_are_unchanged(rates_doc: dict) -> None:
    assert fit("rates", rates_doc) is rates_doc
    assert fit("rates", rates_doc, "full", budget=2_000) is rates_doc


def test_summary_keeps_key_numbers_and_every_issue(rates_doc: dict) -> None:
    out = fit("rates", rates_doc, "summary")
    assert out["mcp_result"]["detail"] == "summary"
    assert out["issues"] == rates_doc["issues"]
    t = next(t for t in out["topics"] if t["topic"] == "/jitter_gap")
    assert set(t["log_time"]) >= {"median_rate_hz", "gap_count", "std_period_ns"}
    assert "largest_gaps" not in t["log_time"]
    assert size(out) < size(rates_doc)


def test_tight_budget_keeps_problem_topics_and_names_the_rest(rates_doc: dict) -> None:
    summary = size(fit("rates", rates_doc, "summary"))
    budget = summary - 200
    out = fit("rates", rates_doc, "auto", budget=budget)
    kept = [t["topic"] for t in out["topics"]]
    omitted = out["mcp_result"]["omitted_topics"]
    assert size(out) <= budget
    assert sorted(kept + omitted) == sorted(t["topic"] for t in rates_doc["topics"])
    warned = {i["topic"] for i in rates_doc["issues"] if i["severity"] == "warning"}
    assert warned <= set(kept), "topics with warnings must be kept before healthy ones"


def test_every_kind_fits_a_tight_budget(fx: Path) -> None:
    docs = {
        "summary": api.summary_to_json(api.inspect_bag(fx / "sensors_mcap")),
        "topics": api.topics_to_json(api.inspect_bag(fx / "sensors_mcap")),
        "analysis": api.analysis_to_json(api.analyze_bag(fx / "sensors_mcap")),
        "sync": api.sync_to_json(api.analyze_sync(fx / "sync_mcap", reference="/ref",
                                                  targets=["/tgt_a", "/tgt_slow"])),
    }
    for kind, doc in docs.items():
        budget = max(size(doc) // 2, 2_500)
        out = fit(kind, doc, "auto", budget=budget)
        assert size(out) <= budget, kind
        assert "mcp_result" in out, kind


def test_sync_keeps_the_reference_topic(fx: Path) -> None:
    doc = api.sync_to_json(api.analyze_sync(fx / "sync_mcap", reference="/ref",
                                            targets=["/tgt_a", "/tgt_slow"]))
    out = fit("sync", doc, "auto", budget=size(fit("sync", doc, "summary")) - 300)
    assert "/ref" in [s["topic"] for s in out["sources"]]


def test_server_budget_applies_to_tools(fx: Path) -> None:
    server = build_server(Config(max_result_chars=2_500))
    r = _call(server, "topic_rates", path=str(fx / "timing_mcap"))
    assert not r.is_error and "mcp_result" in r.structured_content
    full = _call(server, "topic_rates", path=str(fx / "timing_mcap"), detail="full")
    assert "mcp_result" not in full.structured_content


# ---- allowed folders -----------------------------------------------------------------

def test_paths_inside_a_root_are_allowed(fx: Path) -> None:
    server = build_server(Config(roots=(fx.resolve(),)))
    assert not _call(server, "inspect_bag", path=str(fx / "jazzy_mcap")).is_error


def test_paths_outside_the_roots_are_refused(fx: Path, tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    server = build_server(Config(roots=(allowed.resolve(),)))
    text = error_text(_call(server, "topic_rates", path=str(fx / "jazzy_mcap")))
    assert text.startswith("[path_not_allowed] bag ")
    assert str(allowed.resolve()) in text and "--root" in text


def test_a_symlink_cannot_leave_the_roots(fx: Path, tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "link").symlink_to(fx / "jazzy_mcap")
    server = build_server(Config(roots=(allowed.resolve(),)))
    text = error_text(_call(server, "inspect_bag", path=str(allowed / "link")))
    assert text.startswith("[path_not_allowed]")


def test_msg_defs_are_checked_too(fx: Path, tmp_path: Path) -> None:
    server = build_server(Config(roots=(fx.resolve(),)))
    text = error_text(_call(server, "inspect_bag", path=str(fx / "custom_sqlite"),
                            msg_defs=str(tmp_path)))
    assert text.startswith("[path_not_allowed] msg_defs folder ")


def test_allowed_roots_are_reported(fx: Path) -> None:
    doc = _call(build_server(Config(roots=(fx.resolve(),))), "list_profiles").structured_content
    assert doc["allowed_roots"] == [str(fx.resolve())]


def test_parse_options_and_environment(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert parse([], {}) == Config()
    assert parse(["--root", str(a), "--root", str(a)], {}).roots == (a.resolve(),)
    env = {"BAGINTEL_MCP_ROOTS": f"{a}{os.pathsep}{b}", "BAGINTEL_MCP_MAX_RESULT_CHARS": "9000"}
    cfg = parse([], env)
    assert cfg.roots == (a.resolve(), b.resolve()) and cfg.max_result_chars == 9000
    assert parse(["--root", str(b)], env).roots == (b.resolve(),)  # options win
    with pytest.raises(SystemExit):
        parse(["--root", str(tmp_path / "missing")], {})
    with pytest.raises(SystemExit):
        parse(["--max-result-chars", "10"], {})


# ---- progress and cancellation -------------------------------------------------------

def test_long_tools_report_progress(fx: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "PROGRESS_INTERVAL_S", 0.0)
    updates: list[tuple] = []

    async def on_progress(done: float, total: float | None, message: str | None) -> None:
        updates.append((done, total, message))

    async def go() -> Any:
        async with Client(build_server()) as client:
            return await client.call_tool("analyze_quality", {"path": str(fx / "sensors_mcap")},
                                          progress_callback=on_progress)

    assert not asyncio.run(go()).is_error
    assert updates and updates[-1][0] == updates[-1][1]  # last update: all messages done
    assert updates[-1][2].startswith("analyze:")


def test_cancelling_stops_the_worker_thread() -> None:
    """A cancelled call sets bagintel's cancel token; the reader then stops."""
    from bagintel.core.cancel import check_cancelled  # what the reader calls

    state = {"steps": 0, "cancelled": False}

    def slow(progress: Any) -> str:
        for i in range(200):
            time.sleep(0.02)
            state["steps"] = i
            try:
                check_cancelled()
            except api.OperationCancelled:
                state["cancelled"] = True
                raise
        return "finished"

    async def go() -> None:
        with anyio.move_on_after(0.2):
            await jobs.run_job(None, slow)
        await anyio.sleep(0.2)  # let the thread see the token

    asyncio.run(go())
    assert state["cancelled"] and state["steps"] < 50
