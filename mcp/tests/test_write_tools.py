"""Phase 4: export and report tools, their outputs as resources, and the prompt."""

from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import error_text
from mcp import Client

from bagintel_mcp.config import Config
from bagintel_mcp.server import build_server


def _session(server: Any, steps: Any) -> Any:
    """Run ``await steps(client)`` in one session (resources live per server)."""
    async def go() -> Any:
        async with Client(server) as client:
            return await steps(client)
    return asyncio.run(go())


def _ok(result: Any) -> dict:
    assert not result.is_error, result.content[0].text
    return result.structured_content


def test_export_fields_to_csv(fx: Path, call, tmp_path: Path) -> None:
    out = tmp_path / "odom.csv"
    doc = _ok(call("export_fields", path=str(fx / "jazzy_mcap"), topic="/odom", out=str(out),
                   fields=["pose.pose.position.x", "pose.pose.position.y"]))
    (exp,) = doc["exports"]
    assert exp["rows"] == 20 and out.exists() and Path(f"{out}.meta.json").exists()
    with out.open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 20 and "pose.pose.position.x" in rows[0]
    assert [Path(w["path"]).name for w in doc["written"]] == ["odom.csv", "odom.csv.meta.json"]
    assert all(w["resource_uri"].startswith("bagintel://outputs/") for w in doc["written"])


def test_export_parquet_is_not_exposed_as_a_resource(fx: Path, call, tmp_path: Path) -> None:
    doc = _ok(call("export_fields", path=str(fx / "jazzy_mcap"), topic="/odom",
                   out=str(tmp_path / "o.parquet")))
    parquet, sidecar = doc["written"]
    assert "resource_uri" not in parquet and parquet["bytes"] > 0
    assert sidecar["resource_uri"].endswith("o.parquet.meta.json")


def test_overwrite_is_refused_unless_asked(fx: Path, call, tmp_path: Path) -> None:
    args = {"path": str(fx / "jazzy_mcap"), "topic": "/odom", "out": str(tmp_path / "o.csv")}
    _ok(call("export_fields", **args))
    text = error_text(call("export_fields", **args))
    assert "already exists" in text and "overwrite=true" in text and "--" not in text
    _ok(call("export_fields", **args, overwrite=True))


def test_outputs_must_be_absolute(fx: Path, call) -> None:
    text = error_text(call("export_fields", path=str(fx / "jazzy_mcap"), topic="/odom",
                           out="o.csv"))
    assert text.startswith("[invalid_input] out must be an absolute path")


def test_never_writes_into_the_bag(fx: Path, call) -> None:
    text = error_text(call("export_fields", path=str(fx / "jazzy_mcap"), topic="/odom",
                           out=str(fx / "jazzy_mcap" / "x.csv")))
    assert "source bag" in text
    assert not (fx / "jazzy_mcap" / "x.csv").exists()


def test_outputs_outside_the_roots_are_refused(fx: Path, tmp_path: Path) -> None:
    server = build_server(Config(roots=(fx.resolve(),)))
    r = _session(server, lambda c: c.call_tool("export_fields", {
        "path": str(fx / "jazzy_mcap"), "topic": "/odom", "out": str(tmp_path / "o.csv")}))
    assert error_text(r).startswith("[path_not_allowed] out ")
    assert not (tmp_path / "o.csv").exists()


def test_failed_export_leaves_no_files(fx: Path, call, tmp_path: Path) -> None:
    out = tmp_path / "bad.csv"
    text = error_text(call("export_fields", path=str(fx / "jazzy_mcap"), topic="/odom",
                           out=str(out), fields=["pose.nope"]))
    assert text.startswith("[field_path]")
    assert list(tmp_path.iterdir()) == []


def test_export_all_topics_accounts_for_every_topic(fx: Path, call, tmp_path: Path) -> None:
    from bagintel import api

    bag = fx / "mixed_mcap"
    doc = _ok(call("export_all_topics", path=str(bag), out_dir=str(tmp_path)))
    exported = {e["spec"]["topic"] for e in doc["exports"]}
    assert exported and exported | set(doc["left_out"]) == {
        t.name for t in api.inspect_bag(bag).topics}
    for e in doc["exports"]:
        assert Path(e["spec"]["out"]).exists()


def test_export_all_topics_with_a_topic_filter(fx: Path, call, tmp_path: Path) -> None:
    doc = _ok(call("export_all_topics", path=str(fx / "jazzy_mcap"), out_dir=str(tmp_path),
                   topics=["/imu"]))
    assert [e["spec"]["topic"] for e in doc["exports"]] == ["/imu"]
    text = error_text(call("export_all_topics", path=str(fx / "jazzy_mcap"),
                           out_dir=str(tmp_path / "x"), topics=["/nope"]))
    assert "/nope" in text and "Available topics: /imu, /odom" in text


def test_build_report_and_read_it_as_a_resource(fx: Path, tmp_path: Path) -> None:
    async def steps(c: Any) -> tuple:
        r = await c.call_tool("build_report", {"path": str(fx / "sensors_mcap"),
                                               "out_dir": str(tmp_path)})
        doc = _ok(r)
        md = next(w for w in doc["written"] if w["path"].endswith("report.md"))
        text = (await c.read_resource(md["resource_uri"])).contents[0].text
        listed = [str(x.uri) for x in (await c.list_resources()).resources]
        return doc, text, listed

    doc, text, listed = _session(build_server(), steps)
    assert {Path(w["path"]).name for w in doc["written"]} == {"report.html", "report.md",
                                                              "report.json"}
    assert doc["plots"] and all(Path(p).exists() for p in doc["plots"])
    assert text.startswith("# Bag report: sensors_mcap")
    assert sorted(listed) == sorted(w["resource_uri"] for w in doc["written"])
    assert isinstance(doc["issue_counts"], dict) and len(doc["issues"]) <= 50
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["kind"] == "report"


def test_build_report_options(fx: Path, call, tmp_path: Path) -> None:
    doc = _ok(call("build_report", path=str(fx / "sync_mcap"), out_dir=str(tmp_path),
                   formats=["markdown"], plots=False, sync_reference="/ref",
                   sync_targets=["/tgt_a"]))
    assert [Path(w["path"]).name for w in doc["written"]] == ["report.md"]
    assert "/tgt_a" in (tmp_path / "report.md").read_text()
    text = error_text(call("build_report", path=str(fx / "sync_mcap"),
                           out_dir=str(tmp_path / "x"), sync_reference="/ref"))
    assert "sync_reference and sync_targets go together" in text


def test_only_written_files_are_resources(fx: Path) -> None:
    async def steps(c: Any) -> tuple:
        before = (await c.list_resources()).resources
        try:
            await c.read_resource("bagintel://outputs/1/../../etc/passwd")
        except Exception as exc:  # noqa: BLE001 - any refusal is fine
            return before, exc
        return before, None

    before, exc = _session(build_server(), steps)
    assert before == [] and exc is not None


def test_diagnose_prompt(fx: Path) -> None:
    async def steps(c: Any) -> Any:
        prompts = [p.name for p in (await c.list_prompts()).prompts]
        got = await c.get_prompt("diagnose_bag", {"path": "/data/run1"})
        return prompts, got.messages[0].content.text

    prompts, text = _session(build_server(), steps)
    assert prompts == ["diagnose_bag"]
    assert "/data/run1" in text
    for tool in ("inspect_bag", "topic_rates", "analyze_quality", "check_sync"):
        assert tool in text


@pytest.mark.parametrize("tool, extra", [
    ("export_fields", {"topic": "/odom", "out": "/tmp/never.csv"}),
    ("export_all_topics", {"out_dir": "/tmp/never"}),
    ("build_report", {"out_dir": "/tmp/never"}),
])
def test_write_tools_report_bad_bag_paths(call, tool: str, extra: dict) -> None:
    text = error_text(call(tool, path="/no/such/bag", **extra))
    assert text.startswith("[invalid_input]")
