"""CLI behaviour: help, exit codes and JSON output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app

runner = CliRunner()


def run(*args: str):
    return runner.invoke(app, [str(a) for a in args])


@pytest.mark.parametrize("cmd", [[], ["inspect"], ["topics"], ["profiles"]])
def test_help_everywhere(cmd: list[str]) -> None:
    r = run(*cmd, "--help")
    assert r.exit_code == 0 and "Usage" in r.output


def test_inspect_ok(fx: Path) -> None:
    r = run("inspect", fx / "jazzy_mcap")
    assert r.exit_code == 0, r.output
    assert "jazzy_mcap" in r.output and "No issues found" in r.output


def test_inspect_json_is_valid_and_precise(fx: Path, gen) -> None:
    r = run("inspect", fx / "jazzy_mcap", "--json", "--check-decode")
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["schema_version"] == 1
    bag = data["bag"]
    assert bag["start_time_ns"] == gen.BASE_NS and bag["time_basis"] == "log_time"
    assert bag["start_time_iso"].endswith("Z")
    assert {t["name"]: t["decode_check"]["status"] for t in bag["topics"]} == {
        "/imu": "decoded", "/odom": "decoded"}


def test_topics_sort_and_json(fx: Path) -> None:
    r = run("topics", fx / "jazzy_mcap", "--sort", "count", "--json")
    assert r.exit_code == 0, r.output
    names = [t["name"] for t in json.loads(r.stdout)["topics"]]
    assert names == ["/imu", "/odom"]


def test_warnings_still_exit_zero(fx: Path) -> None:
    r = run("topics", fx / "custom_sqlite")
    assert r.exit_code == 0
    assert "schema_missing" in r.output


def test_custom_defs_via_cli(fx: Path) -> None:
    r = run("topics", fx / "custom_sqlite", "--msg-defs", fx / "CUSTOM_MSG_DEFS",
            "--check-decode", "--json")
    assert r.exit_code == 0, r.output
    (t,) = json.loads(r.stdout)["topics"]
    assert t["schema_source"] == "user" and t["decode_check"]["status"] == "decoded"


@pytest.mark.parametrize(("args", "code", "text"), [
    (["inspect", "/definitely/not/here"], 3, "does not exist"),
    (["inspect", "{fx}/truncated_mcap"], 4, "truncated"),
    (["inspect", "{fx}/jazzy_mcap", "--ros-profile", "kinetic"], 3, "Unknown ROS profile"),
    (["inspect", "{fx}/custom_sqlite", "--msg-defs", "{fx}/nope"], 3, "not a directory"),
    (["topics", "{fx}/jazzy_mcap", "--sort", "bogus"], 2, ""),
    (["inspect"], 2, ""),
])
def test_exit_codes(fx: Path, args: list[str], code: int, text: str) -> None:
    args = [a.replace("{fx}", str(fx)).replace("truncated_mcap", "truncated_mcap.mcap")
            for a in args]
    r = run(*args)
    assert r.exit_code == code, r.output
    assert text in r.output


def test_profiles_command() -> None:
    r = run("profiles", "--json")
    data = json.loads(r.stdout)
    assert "foxy" in data["profiles"] and data["default"] == "jazzy"


def test_version() -> None:
    r = run("--version")
    assert r.exit_code == 0 and "bagintel" in r.output
