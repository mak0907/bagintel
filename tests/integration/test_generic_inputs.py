"""Inputs unlike the main fixtures: another robot, compression, odd paths, non-bags."""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app
from bagintel.services.analyze import analyze_bag
from bagintel.services.export import ExportSpec, export_topics

runner = CliRunner()
ROBOT_BAGS = ["robot_ns_mcap", "robot_zstd_file_sqlite", "robot_zstd_message_sqlite"]


@pytest.mark.parametrize("bag", ROBOT_BAGS)
def test_other_robot_all_commands(fx: Path, gen, bag: str, tmp_path: Path) -> None:
    path = str(fx / bag)
    for args in (["inspect", path, "--check-decode"], ["topics", path], ["rates", path],
                 ["analyze", path],
                 ["sync", path, "--reference", gen.ROBOT_ODOM, "--topics",
                  "/robot1/lidar/points,/robot1/battery_state"],
                 ["report", path, "--out", str(tmp_path / "r"), "--no-progress"]):
        r = runner.invoke(app, args)
        assert r.exit_code == 0, (args, r.output)
    out = tmp_path / "o.csv"
    (res,) = export_topics(fx / bag, [ExportSpec(gen.ROBOT_ODOM, out, "csv",
                                                 ("pose.pose.position.x",))])
    assert res.rows == gen.N_ROBOT
    last = out.read_text().splitlines()[-1].split(",")
    assert float(last[2]) == math.cos((gen.N_ROBOT - 1) / 10)


def test_other_robot_analysis_is_type_driven(fx: Path) -> None:
    rep = analyze_bag(fx / "robot_ns_mcap")
    kinds = {s.topic: s.kind for s in rep.sensors}
    assert kinds == {"/robot1/odometry/filtered": "odometry", "/robot1/lidar/points": "payload"}
    odom = rep.sensor("/robot1/odometry/filtered")
    assert odom.frame_ids == {"robot1/odom": 50}
    codes = {(i.code, i.topic): i.severity.value for i in rep.issues}
    # BatteryState: NaN means "unmeasured" and an empty frame is conventional
    assert ("non_finite_values", "/robot1/battery_state") not in codes
    assert codes.get(("empty_frame_id", "/robot1/battery_state")) == "info"


def test_unknown_mcap_schema_encoding_is_tolerated(fx: Path) -> None:
    """The ROS 2 recorder writes encoding "unknown" for service events; rosbags alone
    refuses the whole file."""
    r = runner.invoke(app, ["topics", str(fx / "mcap_unknown_encoding.mcap"), "--check-decode"])
    assert r.exit_code == 0, r.output
    out = " ".join(r.output.split())
    assert "unsupported_schema_encoding" in out and "schema_missing" in out
    rep = analyze_bag(fx / "mcap_unknown_encoding.mcap")
    q = {t.topic: t.decode_counts for t in rep.quality}
    assert q["/chatter"] == {"decoded": 5} and q["/big"] == {"decoded": 5}
    assert q["/add/_service_event"] == {"schema_missing": 5}


def test_bag_path_with_spaces_and_unicode(fx: Path, tmp_path: Path) -> None:
    odd = tmp_path / "my bags ünï" / "run 1"
    shutil.copytree(fx / "jazzy_sqlite", odd)
    r = runner.invoke(app, ["report", str(odd), "--out", str(tmp_path / "rep ü"),
                            "--format", "html", "--no-progress"])
    assert r.exit_code == 0, r.output


def test_bare_storage_file_without_metadata(fx: Path, tmp_path: Path) -> None:
    d = tmp_path / "bag"
    shutil.copytree(fx / "jazzy_sqlite", d)
    (d / "metadata.yaml").unlink()
    r = runner.invoke(app, ["inspect", str(d)])
    assert r.exit_code == 3 and "pass one of them directly" in r.output
    r = runner.invoke(app, ["rates", str(next(d.glob("*.db3")))])
    assert r.exit_code == 0, r.output


@pytest.mark.parametrize("kind", ["empty_dir", "text_dir", "garbage_mcap", "corrupt_db3"])
def test_not_a_bag_is_a_clean_error(fx: Path, tmp_path: Path, kind: str) -> None:
    if kind == "empty_dir":
        p = tmp_path / "e"
        p.mkdir()
    elif kind == "text_dir":
        p = tmp_path / "t"
        p.mkdir()
        (p / "notes.txt").write_text("hi")
    elif kind == "garbage_mcap":
        p = tmp_path / "g.mcap"
        p.write_bytes(b"garbage" * 100)
    else:
        p = tmp_path / "c"
        shutil.copytree(fx / "jazzy_sqlite", p)
        db = next(p.glob("*.db3"))
        data = bytearray(db.read_bytes())
        data[0:4000] = b"\xff" * 4000
        db.write_bytes(bytes(data))
    for cmd in (["inspect"], ["rates"], ["analyze"], ["report", "--out", str(tmp_path / "r")]):
        r = runner.invoke(app, [*cmd[:1], str(p), *cmd[1:]])
        assert r.exit_code in (3, 4), (cmd, r.output)
        assert "Traceback" not in r.output and "internal error" not in r.output
