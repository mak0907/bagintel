"""Exploration services used by the GUI (no Qt needed), cancellation and bag discovery."""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pytest

from bagintel.core.cancel import (
    CancelToken,
    OperationCancelled,
    cancellable,
    check_cancelled,
)
from bagintel.core.errors import InvalidInputError
from bagintel.inventory.discovery import find_bags
from bagintel.services.analyze import analyze_bag
from bagintel.services.explore import (
    extract_series,
    list_fields,
    preview_messages,
    to_tree,
)
from bagintel.services.export import ExportSpec, export_topics


# -- preview ---------------------------------------------------------------------------------
def test_preview_decodes_with_declared_types(fx: Path) -> None:
    p = preview_messages(fx / "sensors_mcap", "/scan", limit=3)
    assert p.message_type == "sensor_msgs/msg/LaserScan"
    assert len(p.messages) == 3
    m = p.messages[0]
    assert m.status == "decoded" and m.header_time_ns is not None
    kids = {c.name: c for c in m.root.children}
    assert kids["angle_min"].type == "float32"
    assert kids["angle_min"].value == "-1.5707964"  # float32 shown as float32, not widened
    assert kids["ranges"].type == "float32[5]"
    assert "inf" in kids["ranges"].value and "nan" in kids["ranges"].value
    assert kids["header"].type == "std_msgs/msg/Header"


def test_preview_window_and_limit(fx: Path) -> None:
    full = preview_messages(fx / "jazzy_mcap", "/odom", limit=100)
    assert len(full.messages) == 20
    later = preview_messages(fx / "jazzy_mcap", "/odom", limit=2, start_s="1.0")
    assert len(later.messages) == 2
    assert later.messages[0].log_time_ns >= full.bag_start_ns + 1_000_000_000


def test_preview_shows_undecodable_messages(fx: Path) -> None:
    p = preview_messages(fx / "mcap_no_schema.mcap", "/opaque", limit=2)
    assert p.messages and all(m.root is None and m.status != "decoded" for m in p.messages)


def test_preview_errors(fx: Path) -> None:
    with pytest.raises(InvalidInputError, match="not in the bag"):
        preview_messages(fx / "jazzy_mcap", "/nope")
    with pytest.raises(InvalidInputError):
        preview_messages(fx / "jazzy_mcap", "/odom", limit=0)


def test_to_tree_shortens_long_arrays() -> None:
    n = to_tree("data", np.arange(1000, dtype=np.float64))
    assert "1,000 values" in n.value
    b = to_tree("data", np.zeros(5000, dtype=np.uint8))
    assert b.value == "<5,000 bytes>"


# -- fields and series -----------------------------------------------------------------------
def test_list_fields_marks_numeric_and_arrays(fx: Path) -> None:
    msgtype, fields = list_fields(fx / "sensors_mcap", "/scan")
    by = {f.path: f for f in fields}
    assert msgtype == "sensor_msgs/msg/LaserScan"
    assert by["range_max"].numeric and by["range_max"].ros_type == "float32"
    assert by["ranges"].array and not by["ranges"].numeric
    assert not by["header.frame_id"].numeric


def test_list_fields_undecodable_topic(fx: Path) -> None:
    with pytest.raises(InvalidInputError, match="could be decoded"):
        list_fields(fx / "mcap_no_schema.mcap", "/opaque")


def test_series_log_and_header_time(fx: Path) -> None:
    log = extract_series(fx / "jazzy_mcap", "/odom", ["pose.pose.position.x"])
    hdr = extract_series(fx / "jazzy_mcap", "/odom", ["pose.pose.position.x"],
                         time_source="header")
    assert log.total_messages == hdr.total_messages == 20
    assert log.time_source == "log_time" and hdr.time_source == "header_time"
    assert np.allclose(log.values["pose.pose.position.x"][:3], [0.0, 0.01, 0.02])
    assert not np.array_equal(log.t_ns, hdr.t_ns)  # header stamps differ from log time
    assert log.t_ns.dtype == np.int64


def test_series_array_element_and_missing_index(fx: Path) -> None:
    s = extract_series(fx / "sensors_mcap", "/scan", ["ranges[0]", "ranges[99]"])
    assert not np.isnan(s.values["ranges[0]"]).any()  # values (incl. -inf) are kept as is
    assert np.isnan(s.values["ranges[99]"]).all()  # out of range -> NaN, not an error


def test_series_downsamples_evenly(fx: Path) -> None:
    s = extract_series(fx / "jazzy_mcap", "/imu", ["linear_acceleration.z"], max_points=16)
    assert s.total_messages == 200
    assert 8 <= s.t_ns.size <= 16
    assert np.all(np.diff(s.t_ns) > 0)


def test_series_rejects_non_numeric_and_bad_input(fx: Path) -> None:
    with pytest.raises(InvalidInputError, match="Not a single number"):
        extract_series(fx / "sensors_mcap", "/scan", ["ranges"])
    with pytest.raises(InvalidInputError):
        extract_series(fx / "sensors_mcap", "/scan", [])
    with pytest.raises(InvalidInputError):
        extract_series(fx / "sensors_mcap", "/scan", ["range_max"], time_source="wall")


def test_series_header_time_skips_headerless(fx: Path) -> None:
    s = extract_series(fx / "robot_ns_mcap", "/robot1/battery_state", ["percentage"],
                       time_source="header")
    assert s.total_messages > 0


# -- cancellation ----------------------------------------------------------------------------
def test_check_cancelled_without_token_is_noop() -> None:
    check_cancelled()


def test_cancelled_analysis_raises(fx: Path) -> None:
    token = CancelToken()
    token.cancel()
    with cancellable(token), pytest.raises(OperationCancelled):
        analyze_bag(fx / "jazzy_mcap")


def test_cancel_is_per_context(fx: Path) -> None:
    """A token set in another thread's context does not affect this thread."""
    token = CancelToken()
    token.cancel()
    seen = []

    def other() -> None:
        with cancellable(token):
            try:
                check_cancelled()
            except OperationCancelled:
                seen.append("cancelled")

    t = threading.Thread(target=other)
    t.start()
    t.join()
    assert seen == ["cancelled"]
    assert analyze_bag(fx / "jazzy_mcap").messages_scanned == 220


def test_cancelled_export_leaves_no_files(fx: Path, tmp_path: Path) -> None:
    token = CancelToken()
    token.cancel()
    specs = [ExportSpec("/odom", tmp_path / "odom.csv", "csv"),
             ExportSpec("/imu", tmp_path / "imu.csv", "csv")]
    with cancellable(token), pytest.raises(OperationCancelled):
        export_topics(fx / "jazzy_mcap", specs)
    assert list(tmp_path.iterdir()) == []


# -- discovery -------------------------------------------------------------------------------
def test_find_bags(fx: Path, tmp_path: Path) -> None:
    found = find_bags(fx)
    names = {p.name for p in found}
    assert {"jazzy_mcap", "split_sqlite", "mcap_no_schema.mcap"} <= names
    # files inside a bag directory are not listed separately
    assert not any(p.parent.name == "jazzy_mcap" for p in found)
    assert find_bags(fx / "jazzy_mcap") == [fx / "jazzy_mcap"]
    assert find_bags(fx / "mcap_no_schema.mcap") == [fx / "mcap_no_schema.mcap"]
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "x.mcap").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("x")
    assert find_bags(tmp_path) == []


def test_unknown_topic_hint_lists_available_topics(fx: Path) -> None:
    for call in (lambda: preview_messages(fx / "jazzy_mcap", "/nope"),
                 lambda: list_fields(fx / "jazzy_mcap", "/nope"),
                 lambda: extract_series(fx / "jazzy_mcap", "/nope", ["x"])):
        with pytest.raises(InvalidInputError, match="/nope is not in the bag") as e:
            call()
        assert e.value.hint == "Available topics: /imu, /odom"
