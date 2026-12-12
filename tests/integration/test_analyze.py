"""Golden results for `analyze` on the sensors fixture, plus outputs and CLI."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app
from bagintel.services.analyze import analyze_bag

runner = CliRunner()


@pytest.fixture(scope="module")
def rep(fx: Path):
    return analyze_bag(fx / "sensors_mcap")


def issues(rep, topic=None):
    return sorted((i.topic, i.code, i.severity.value) for i in rep.issues
                  if topic is None or i.topic == topic)


def q(rep, topic):
    return next(x for x in rep.quality if x.topic == topic)


def test_every_message_decoded(rep) -> None:
    assert rep.messages_scanned == 30 + 10 + 3 + 4 + 3 + 1 + 2 + 1 + 1 + 1 + 1
    assert all(x.decode_counts == {"decoded": x.messages} for x in rep.quality)
    assert {s.topic: s.kind for s in rep.sensors} == {
        "/odom": "odometry", "/imu": "imu", "/scan": "laser_scan",
        "/joint_states": "joint_state", "/image": "payload", "/cloud": "payload",
        "/camera_info": "payload"}


def test_odometry_golden(rep) -> None:
    o = rep.sensor("/odom")
    assert o.messages == 30 and o.frame_ids == {"odom": 30} and o.child_frame_ids == {"base": 30}
    assert (o.start_pose.x, o.start_pose.y) == (1.0, 2.0)
    assert o.start_pose.yaw_rad == pytest.approx(math.pi / 2)
    assert (o.end_pose.x, o.end_pose.y) == pytest.approx((1.0, 3.0))
    assert o.end_pose.yaw_rad == pytest.approx(math.pi)
    assert o.displacement_odom_frame == pytest.approx({"dx_m": 0.0, "dy_m": 1.0, "dz_m": 0.0})
    ds = o.displacement_start_frame
    assert (ds["forward_m"], ds["left_m"], ds["dyaw_rad"]) == pytest.approx(
        (1.0, 0.0, math.pi / 2), abs=1e-9)
    assert o.net_yaw_change_rad == pytest.approx(math.pi / 2)
    assert o.total_abs_rotation_rad == pytest.approx(math.pi / 2)
    assert o.path_length_xy_m == pytest.approx(1.0)
    assert o.bbox_xy_m == pytest.approx({"x_min": 1.0, "x_max": 1.0, "y_min": 2.0, "y_max": 3.0})
    assert (o.linear_x.max, o.angular_z.max) == pytest.approx((0.5, math.radians(100)))
    assert o.linear_speed_xy.mean == pytest.approx(21 * 0.5 / 30)
    assert o.non_unit_quaternions == 0
    assert issues(rep, "/odom") == []


def test_imu_golden(rep) -> None:
    s = rep.sensor("/imu")
    assert s.angular_velocity["z"].mean == 0.5 and s.angular_velocity["z"].std == 0
    ax = s.linear_acceleration["x"]
    assert (ax.count, ax.mean) == (9, 0.0)  # the NaN is counted, not averaged
    assert s.linear_acceleration_norm.count == 9
    assert s.linear_acceleration["z"].mean == pytest.approx(9.81)
    assert (s.orientation_provided_messages, s.non_unit_quaternions) == (5, 1)
    assert q(rep, "/imu").nonfinite_values == {"linear_acceleration.x": 1}
    assert issues(rep, "/imu") == [("/imu", "non_finite_values", "warning"),
                                   ("/imu", "non_unit_quaternion", "warning")]


def test_laser_scan_golden(rep) -> None:
    s = rep.sensor("/scan")
    assert (s.messages, s.expected_beams, s.beams_min, s.beams_max) == (3, 5, 4, 5)
    assert (s.angle_min_rad, s.angle_max_rad) == pytest.approx((-math.pi / 2, math.pi / 2))
    assert (s.range_min_m, s.range_max_m, s.scan_time_s) == pytest.approx((0.1, 10.0, 0.125))
    assert (s.ranges_total, s.ranges_valid, s.ranges_below_min, s.ranges_above_max,
            s.ranges_pos_inf, s.ranges_neg_inf, s.ranges_nan) == (14, 9, 1, 1, 1, 1, 1)
    assert s.valid_ratio == pytest.approx(9 / 14)
    assert s.valid_range_m.mean == pytest.approx(14 / 9)
    assert (s.beam_count_mismatch_messages, s.intensities_length_mismatch_messages,
            s.geometry_changed_messages) == (1, 1, 0)
    assert q(rep, "/scan").nonfinite_values == {}  # inf/NaN ranges are legitimate (REP 117)
    assert issues(rep, "/scan") == [("/scan", "scan_beam_count_mismatch", "warning"),
                                    ("/scan", "scan_intensities_length", "warning"),
                                    ("/scan", "scan_nan_ranges", "info")]
    plot = next(p for p in rep.plots if p.topic == "/scan")
    assert [sc["ranges"].size for sc in plot.scans] == [5, 4]


def test_joint_state_golden(rep) -> None:
    s = rep.sensor("/joint_states")
    assert s.joint_names == ("a", "b")
    assert (s.messages_with_position, s.messages_with_velocity, s.messages_with_effort) == (
        4, 1, 0)
    assert s.length_mismatch == {"velocity": 1}
    assert (s.duplicate_name_messages, s.name_set_changes) == (1, 2)
    assert s.joints["a"].position.mean == pytest.approx((0.1 + 0.3 + 0.5 + 0.6 + 0.7) / 5)
    assert s.joints["c"].position.count == 1
    assert issues(rep, "/joint_states") == [
        ("/joint_states", "empty_frame_id", "info"),  # conventional for JointState
        ("/joint_states", "joint_state_duplicate_names", "warning"),
        ("/joint_states", "joint_state_length_mismatch", "warning"),
        ("/joint_states", "joint_state_names_changed", "info")]


def test_tf_golden(rep) -> None:
    tf = rep.tf
    assert tf.topics == ("/tf", "/tf_static")
    assert (tf.messages, tf.transforms) == (4, 8)
    assert tf.frames == ("base", "laser", "map", "odom", "world")
    assert tf.roots == ("map", "world")
    assert tf.children_with_multiple_parents == {"base": ("odom", "world")}
    edges = {(e.parent, e.child): e for e in tf.edges}
    assert edges[("odom", "base")].transforms == 3
    assert edges[("odom", "base")].median_rate_hz == pytest.approx(10.0)
    assert edges[("base", "laser")].static and edges[("base", "laser")].median_rate_hz is None
    assert sorted(i.code for i in rep.issues if i.topic is None) == [
        "tf_multiple_parents", "tf_multiple_roots"]


def test_payload_and_generic_checks(rep) -> None:
    img, cloud, cam = rep.sensor("/image"), rep.sensor("/cloud"), rep.sensor("/camera_info")
    assert img.variants == {"4x2 mono8": 2} and img.inconsistent_messages == 1
    assert (img.payload_bytes.min, img.payload_bytes.max) == (6, 8)
    assert cloud.variants == {"x,y,z 12B dense=True": 1} and cloud.inconsistent_messages == 0
    assert cam.inconsistent_messages == 1 and "K is all zeros" in cam.inconsistency
    assert issues(rep, "/empty_frame") == [("/empty_frame", "empty_frame_id", "warning")]
    assert q(rep, "/nan_point").nonfinite_values == {"point.x": 1}
    assert q(rep, "/tf").has_header is False


def test_decode_failures_are_counted_not_fatal(fx: Path) -> None:
    r = analyze_bag(fx / "mixed_mcap", msg_defs=fx / "CUSTOM_MSG_DEFS_WRONG")
    bat = next(x for x in r.quality if x.topic == "/battery")
    assert bat.decode_counts == {"decode_error": 10}
    assert bat.first_decode_error_log_ns is not None and "SerdeError" in bat.first_decode_error
    assert "decode_error" in {i.code for i in r.issues if i.topic == "/battery"}
    assert r.sensor("/odom").messages == 20  # other topics still analyzed

    r = analyze_bag(fx / "custom_sqlite")
    (bq,) = r.quality
    assert bq.decode_counts == {"schema_missing": 10} and bq.has_header is None
    assert [i.code for i in r.issues] == ["schema_missing"]  # not duplicated


def test_window_and_topic_filter(fx: Path) -> None:
    r = analyze_bag(fx / "sensors_mcap", topics={"/odom"}, start_s="0", end_s="1")
    (o,) = r.sensors
    assert o.messages == 10 and r.tf is None
    assert o.displacement_odom_frame["dy_m"] == pytest.approx(0.45)


def test_write_outputs_and_plots(rep, tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    from bagintel.reporting.analysis_output import write_analysis

    out = tmp_path / "out"
    files = write_analysis(rep, out)
    names = sorted(p.relative_to(out).as_posix() for p in files)
    assert names == ["analysis.json", "plots/imu_imu.png", "plots/odom_velocity.png",
                     "plots/odom_xy.png", "plots/scan_scans.png"]
    assert all(p.stat().st_size > 1000 for p in files[1:])
    data = json.loads((out / "analysis.json").read_text())
    assert data["kind"] == "analysis" and "plots" not in data
    assert data["tf"]["children_with_multiple_parents"] == {"base": ["odom", "world"]}
    from bagintel.core.errors import InvalidInputError

    with pytest.raises(InvalidInputError, match="already exist") as ei:
        write_analysis(rep, out)
    assert "--overwrite" in ei.value.hint
    write_analysis(rep, out, overwrite=True)


def test_cli_analyze(fx: Path, tmp_path: Path) -> None:
    res = runner.invoke(app, ["analyze", str(fx / "sensors_mcap"), "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert {s["topic"] for s in data["sensors"]} >= {"/odom", "/imu", "/scan"}
    res = runner.invoke(app, ["analyze", str(fx / "sensors_mcap"), "--out",
                              str(tmp_path / "a"), "--no-plots"])
    assert res.exit_code == 0, res.output
    assert "net change in start frame: forward +100.0 cm" in res.output
    assert not (tmp_path / "a" / "plots").exists()
    res = runner.invoke(app, ["analyze", str(fx / "sensors_mcap"), "--out",
                              str(fx / "sensors_mcap" / "x")])
    assert res.exit_code == 3
