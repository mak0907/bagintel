"""One command produces a complete JSON/Markdown/HTML report."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app

runner = CliRunner()
pytest.importorskip("matplotlib")
pytest.importorskip("jinja2")


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.anchors: list[str] = []
        self.external: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "a" and a.get("href", "").startswith("#"):
            self.anchors.append(a["href"][1:])
        for k in ("src", "href"):
            v = a.get(k) or ""
            if v and not v.startswith(("#", "data:")):
                self.external.append(v)


def test_full_report(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "rep"
    r = runner.invoke(app, ["report", str(fx / "sensors_mcap"), "--out", str(out),
                            "--sync-reference", "/odom", "--sync-topics", "/imu",
                            "--no-progress"])
    assert r.exit_code == 0, r.output
    assert {p.name for p in out.iterdir()} == {"report.html", "report.md", "report.json",
                                               "plots"}
    data = json.loads((out / "report.json").read_text())
    assert data["kind"] == "report"
    assert {"summary", "rates", "analysis", "sync", "issues", "plots"} <= set(data)
    assert data["sync"]["pairs"][0]["target"] == "/imu"
    assert "/odom" in data["plots"] and data["plots"]["rates"]

    md = (out / "report.md").read_text()
    for h in ("## Overview", "## Topics", "## Rates and timing", "## Sensor summaries",
              "## Timestamp alignment", "## Issues", "## Limitations and method"):
        assert h in md
    for img in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", md):
        assert (out / img).exists()
    assert "tf_multiple_parents" in md and "non_finite_values" in md

    html = (out / "report.html").read_text()
    p = _Links()
    p.feed(html)
    assert p.external == []  # self-contained
    assert p.anchors and not [a for a in p.anchors if a not in p.ids]
    assert html.count("data:image/png;base64,") == len(list((out / "plots").glob("*.png")))
    assert "not how accurately" in html


def test_formats_overwrite_and_errors(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "rep"
    args = ["report", str(fx / "jazzy_mcap"), "--out", str(out), "--no-progress"]
    r = runner.invoke(app, [*args, "--format", "md,json", "--no-plots"])
    assert r.exit_code == 0, r.output
    assert {p.name for p in out.iterdir()} == {"report.md", "report.json"}
    assert runner.invoke(app, [*args, "--format", "md"]).exit_code == 3
    assert runner.invoke(app, [*args, "--format", "md", "--overwrite"]).exit_code == 0
    assert runner.invoke(app, [*args, "--format", "pdf"]).exit_code == 3
    assert runner.invoke(app, [*args, "--sync-reference", "/odom", "--overwrite"]).exit_code == 3
    r = runner.invoke(app, ["report", str(fx / "jazzy_mcap"), "--out",
                            str(fx / "jazzy_mcap" / "r")])
    assert r.exit_code == 3


def test_report_lists_undecodable_topics(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "rep"
    r = runner.invoke(app, ["report", str(fx / "mixed_mcap"), "--out", str(out),
                            "--format", "markdown", "--no-plots", "--no-progress"])
    assert r.exit_code == 0, r.output
    md = (out / "report.md").read_text()
    assert "No message definition for /battery" in md
