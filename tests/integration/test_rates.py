"""Golden results for `rates` on the timing fixture, header extraction, and the CLI."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app
from bagintel.core.errors import InvalidInputError
from bagintel.core.models import HeaderStatus, MessageRecord
from bagintel.inventory.scanner import open_bag
from bagintel.services.rates import analyze_rates

MS = 1_000_000
runner = CliRunner()


@pytest.fixture(scope="module")
def report(fx: Path):
    return analyze_rates(fx / "timing_mcap")


def topic(report, name):
    return next(t for t in report.topics if t.topic == name)


def reference(ts: list[int]) -> dict:
    """Independent numpy reference for one series."""
    d = np.diff(np.array(ts, dtype=np.int64))
    pos = d[d > 0]
    return {"dup": int((d == 0).sum()), "back": int((d < 0).sum()), "n": len(pos),
            "mean": float(pos.mean()), "median": float(np.median(pos)),
            "p95": float(np.quantile(pos, 0.95)), "std": float(pos.std()),
            "max": int(pos.max())}


def assert_matches(stats, ts: list[int]) -> None:
    ref = reference(ts)
    assert stats.count == len(ts)
    assert (stats.duplicate_count, stats.backward_count, stats.period_count) == (
        ref["dup"], ref["back"], ref["n"])
    assert stats.mean_period_ns == pytest.approx(ref["mean"])
    assert stats.median_period_ns == pytest.approx(ref["median"])
    assert stats.p95_period_ns == pytest.approx(ref["p95"])
    assert stats.std_period_ns == pytest.approx(ref["std"])
    assert stats.max_period_ns == ref["max"]


def test_steady_golden(report, gen) -> None:
    t = topic(report, "/steady")
    rows = gen.timing_steady()
    assert_matches(t.log_time, [r[0] for r in rows])
    assert_matches(t.header_time, [r[1] for r in rows])
    assert t.log_time.median_rate_hz == 10.0 and t.log_time.gap_count == 0
    assert t.header_time.first_ns == gen.BASE_NS - MS  # header time kept, not log time


def test_jitter_gap_golden(report, gen) -> None:
    s = topic(report, "/jitter_gap").log_time
    assert_matches(s, [r[0] for r in gen.timing_jitter_gap()])
    assert (s.count, s.duplicate_count, s.period_count) == (41, 1, 39)
    assert s.median_period_ns == 20 * MS
    assert s.mean_period_ns == pytest.approx(1280 * MS / 39)
    assert (s.gap_threshold_ns, s.gap_count) == (60 * MS, 1)
    (g,) = s.largest_gaps
    assert g.duration_ns == 520 * MS and g.start_ns == gen.BASE_NS + 29 * 20 * MS


def test_header_glitches_golden(report, gen) -> None:
    t = topic(report, "/header_glitches")
    rows = gen.timing_header_glitches()
    assert_matches(t.log_time, [r[0] for r in rows])
    assert t.log_time.backward_count == 0  # log time is clean...
    assert_matches(t.header_time, [r[1] for r in rows if r[1] != 0])  # ...header is not
    h = t.header_time
    assert (h.count, h.duplicate_count, h.backward_count, h.largest_backward_ns) == (
        19, 1, 1, 30 * MS)
    assert h.mean_period_ns == 61.25 * MS
    assert t.header_status_counts == {"ok": 19, "zero_stamp": 1}


def test_headerless_and_late_header(report) -> None:
    nh = topic(report, "/no_header")
    assert nh.header_time is None and nh.header_status_counts == {"no_header": 10}
    assert nh.log_time.median_rate_hz == 1.0
    lh = topic(report, "/late_header")  # Header is not the first field -> decode path
    assert lh.header_status_counts == {"ok": 5} and lh.header_time.median_rate_hz == 1.0


def test_issue_codes(report) -> None:
    got = sorted((i.topic, i.code, i.severity.value) for i in report.issues)
    assert got == [
        ("/header_glitches", "header_time_backward", "warning"),
        ("/header_glitches", "header_time_duplicate", "info"),
        ("/header_glitches", "header_zero_stamp", "warning"),
        ("/jitter_gap", "header_time_duplicate", "info"),
        ("/jitter_gap", "header_time_gap", "warning"),
        ("/jitter_gap", "log_time_duplicate", "info"),
        ("/jitter_gap", "log_time_gap", "warning"),
        ("/single", "too_few_messages", "info"),
    ]


def test_topic_filter_window_and_sources(fx: Path, gen) -> None:
    r = analyze_rates(fx / "timing_mcap", topics={"/steady"}, header_time=False,
                      start_s="1.0", end_s="2.0")
    (t,) = r.topics
    assert t.header_time is None and t.header_status_counts == {}
    assert t.log_time.count == 10  # [1.0 s, 2.0 s) at 10 Hz
    assert t.log_time.first_ns == gen.BASE_NS + 1_000 * MS
    assert r.window_start_ns == gen.BASE_NS + 1_000 * MS


def test_absolute_gap_rule(fx: Path) -> None:
    r = analyze_rates(fx / "timing_mcap", topics={"/header_glitches"}, gap_ms="75")
    h = topic(r, "/header_glitches").header_time
    assert (h.gap_threshold_ns, h.gap_threshold_basis, h.gap_count) == (75 * MS, "absolute", 3)


@pytest.mark.parametrize("kwargs", [
    {"log_time": False, "header_time": False}, {"gap_ms": "-1"}, {"gap_ms": "abc"},
    {"gap_factor": 0}, {"start_s": "2", "end_s": "1"}, {"topics": {"/nope"}},
])
def test_invalid_options(fx: Path, kwargs) -> None:
    with pytest.raises(InvalidInputError):
        analyze_rates(fx / "timing_mcap", **kwargs)


def test_header_fast_path_byte_order_and_errors(fx: Path) -> None:
    with open_bag(fx / "timing_mcap") as r:
        def rec(raw: bytes) -> MessageRecord:
            return MessageRecord("/steady", "geometry_msgs/msg/PointStamped", 0, None, None, raw)

        be = b"\x00\x00\x00\x00" + struct.pack(">iII", 12, 34, 4) + b"map\x00" + b"\x00" * 24
        h = r.header_stamp(rec(be))
        assert (h.status, h.stamp_ns, h.frame_id) == (HeaderStatus.OK, 12_000_000_034, "map")
        bad_nsec = b"\x00\x01\x00\x00" + struct.pack("<iII", 1, 2_000_000_000, 1) + b"\x00"
        assert r.header_stamp(rec(bad_nsec)).status is HeaderStatus.DECODE_ERROR
        assert r.header_stamp(rec(b"\x00\x01\x00\x00\x01")).status is HeaderStatus.DECODE_ERROR


def test_header_status_for_missing_schema(fx: Path) -> None:
    r = analyze_rates(fx / "custom_sqlite")
    (t,) = r.topics
    assert t.header_status_counts == {"schema_missing": 10}
    assert t.log_time.count == 10 and t.header_time is None
    assert "header_unreadable" in {i.code for i in r.issues}
    r = analyze_rates(fx / "custom_sqlite", msg_defs=fx / "CUSTOM_MSG_DEFS")
    assert r.topics[0].header_time.count == 10


def test_fast_path_equals_full_decode(fx: Path) -> None:
    for name in ("timing_mcap", "jazzy_sqlite", "foxy_sqlite"):
        with open_bag(fx / name) as r:
            for rec in r.iter_records():
                h = r.header_stamp(rec)
                msg = r.decode(rec).decoded
                if hasattr(msg, "header"):
                    st = msg.header.stamp
                    assert h.stamp_ns == st.sec * 1_000_000_000 + st.nanosec
                    assert h.frame_id == msg.header.frame_id


# -- CLI -----------------------------------------------------------------------------------
def test_cli_rates_json(fx: Path) -> None:
    res = runner.invoke(app, ["rates", str(fx / "timing_mcap"), "--json",
                              "--topics", "/steady,/jitter_gap"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["kind"] == "rates" and data["schema_version"] == 1
    assert [t["topic"] for t in data["topics"]] == ["/jitter_gap", "/steady"]
    steady = data["topics"][1]["log_time"]
    assert steady["first_ns"] == 1_700_000_000_000_000_000 and steady["median_rate_hz"] == 10.0


def test_cli_rates_out_and_overwrite(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "reports" / "rates"
    args = ["rates", str(fx / "timing_mcap"), "--out", str(out)]
    res = runner.invoke(app, args)
    assert res.exit_code == 0, res.output
    assert json.loads((out / "rates.json").read_text())["messages_scanned"] == 127
    lines = (out / "rates.csv").read_text().splitlines()
    assert lines[0].startswith("topic,message_type,source,count")
    assert len(lines) == 1 + 6 + 5  # 6 log-time rows, 5 header-time rows
    res = runner.invoke(app, args)
    assert res.exit_code == 3 and "--overwrite" in res.output
    assert runner.invoke(app, [*args, "--overwrite"]).exit_code == 0


def test_cli_refuses_output_inside_bag(fx: Path) -> None:
    res = runner.invoke(app, ["rates", str(fx / "timing_mcap"), "--out",
                              str(fx / "timing_mcap" / "reports")])
    assert res.exit_code == 3 and "source bag" in res.output
    assert not (fx / "timing_mcap" / "reports").exists()


def test_cli_rates_text_and_header_only(fx: Path) -> None:
    res = runner.invoke(app, ["rates", str(fx / "timing_mcap"), "--timestamp-source", "header"])
    assert res.exit_code == 0, res.output
    assert "Header time" in res.output and "Log time:" not in res.output
    assert "header_time_backward" in res.output
