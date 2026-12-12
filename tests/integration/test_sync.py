"""Golden results for `sync` on the sync fixture, plus outputs and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app
from bagintel.core.errors import InvalidInputError
from bagintel.services.sync import analyze_sync

MS = 1_000_000
runner = CliRunner()


def pair(rep, target):
    return next(p for p in rep.pairs if p.target == target)


def src(rep, topic):
    return next(s for s in rep.sources if s.topic == topic)


def run(fx: Path, targets, **kw):
    return analyze_sync(fx / "sync_mcap", reference="/ref", targets=targets, **kw)


def test_header_time_golden(fx: Path) -> None:
    rep = run(fx, ["/tgt_a"])
    p = pair(rep, "/tgt_a")
    assert (p.reference_source, p.target_source, p.mixed_sources) == (
        "header_time", "header_time", False)
    assert (p.reference_count, p.target_count, p.matched) == (20, 19, 18)
    assert (p.unmatched_reference, p.unmatched_target, p.reused_targets) == (2, 1, 0)
    o = p.offsets
    assert (o.abs_median_ns, o.abs_mean_ns, o.abs_max_ns) == (6 * MS, 6 * MS, 7 * MS)
    assert (o.signed_mean_ns, o.signed_min_ns, o.signed_max_ns) == (-1 * MS, -7 * MS, 5 * MS)
    assert sum(p.histogram.counts) == 18
    assert rep.config["tolerance_ns"] == 20 * MS and "nearest" in rep.config["algorithm"]
    assert "not how accurately" in rep.note
    assert [i.code for i in rep.issues] == []


def test_log_time_shifts_by_recording_latency(fx: Path, gen) -> None:
    rep = run(fx, ["/tgt_a"], timestamp_source="log")
    o = pair(rep, "/tgt_a").offsets
    lat = gen.SYNC_LATENCY_NS
    assert (o.signed_min_ns, o.signed_max_ns) == (-7 * MS + lat, 5 * MS + lat)
    assert o.signed_mean_ns == -1 * MS + lat
    assert {s.source for s in rep.sources} == {"log_time"}


def test_one_to_one_vs_nearest_reuse(fx: Path) -> None:
    near = pair(run(fx, ["/tgt_slow"], tolerance_ms="60"), "/tgt_slow")
    assert (near.matched, near.reused_targets, near.unmatched_target) == (20, 10, 0)
    assert near.offsets.signed_min_ns == -50 * MS and near.offsets.signed_max_ns == 50 * MS
    one = pair(run(fx, ["/tgt_slow"], tolerance_ms="60", one_to_one=True), "/tgt_slow")
    assert (one.matched, one.reused_targets, one.unmatched_reference) == (10, 0, 10)
    assert one.offsets.signed_mean_ns == 50 * MS  # ties resolved to the earlier reference


def test_zero_stamps_excluded_and_sorted(fx: Path) -> None:
    rep = run(fx, ["/zero_hdr"])
    s = src(rep, "/zero_hdr")
    assert (s.messages, s.used_stamps, s.excluded_stamps, s.out_of_order_steps) == (
        10, 8, {"zero_stamp": 2}, 1)
    p = pair(rep, "/zero_hdr")
    assert (p.matched, p.unmatched_target) == (7, 1)
    assert {i.code for i in rep.issues} == {"header_stamps_excluded", "header_time_sorted",
                                            "partial_matching"}


def test_mixing_requires_permission(fx: Path) -> None:
    with pytest.raises(InvalidInputError, match="/no_hdr"):
        run(fx, ["/no_hdr"])
    with pytest.raises(InvalidInputError):
        run(fx, ["/no_hdr", "/tgt_a"], timestamp_source="auto")
    rep = run(fx, ["/no_hdr"], allow_mixed=True)
    s = src(rep, "/no_hdr")
    assert (s.source, s.fallback) == ("log_time", True)
    p = pair(rep, "/no_hdr")
    assert p.mixed_sources and p.matched == 20 and p.offsets.signed_mean_ns == 1 * MS
    assert {"log_time_fallback", "mixed_time_sources"} <= {i.code for i in rep.issues}


def test_empty_target_and_reference(fx: Path) -> None:
    rep = run(fx, ["/tgt_a", "/no_hdr"], start_s="0", end_s="0.0005")  # only /ref k=0 inside
    assert [(p.target, p.target_count, p.matched) for p in rep.pairs] == [
        ("/tgt_a", 0, 0), ("/no_hdr", 0, 0)]
    assert [i.code for i in rep.issues if i.code == "no_messages"] == ["no_messages"] * 2
    with pytest.raises(InvalidInputError, match="reference"):
        analyze_sync(fx / "sync_mcap", reference="/tgt_slow", targets=["/ref"],
                     start_s="0", end_s="0.01")


def test_window(fx: Path) -> None:
    rep = run(fx, ["/tgt_a"], start_s="0", end_s="0.95")
    p = pair(rep, "/tgt_a")
    assert (p.reference_count, p.target_count, p.matched) == (10, 10, 10)


@pytest.mark.parametrize("kw", [
    {"targets": []}, {"targets": ["/ref"]}, {"targets": ["/nope"]},
    {"targets": ["/tgt_a"], "tolerance_ms": "0"}, {"targets": ["/tgt_a"], "tolerance_ms": "x"},
])
def test_invalid(fx: Path, kw) -> None:
    targets = kw.pop("targets")
    with pytest.raises(InvalidInputError):
        run(fx, targets, **kw)


def test_systematic_offset_flag(fx: Path) -> None:
    rep = run(fx, ["/no_hdr"], timestamp_source="log", tolerance_ms="1.5")
    assert "systematic_offset" in {i.code for i in rep.issues}


def test_cli_sync_outputs(fx: Path, tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    out = tmp_path / "s"
    res = runner.invoke(app, ["sync", str(fx / "sync_mcap"), "--reference", "/ref",
                              "--topics", "/tgt_a,/tgt_slow", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "not how accurately" in " ".join(res.output.split())
    data = json.loads((out / "sync.json").read_text())
    assert data["kind"] == "sync" and "plots" not in data
    assert data["pairs"][0]["offsets"]["abs_median_ns"] == 6 * MS
    assert sorted(p.name for p in (out / "plots").iterdir()) == [
        "sync_ref__tgt_a.png", "sync_ref__tgt_slow.png"]
    res = runner.invoke(app, ["sync", str(fx / "sync_mcap"), "--reference", "/ref",
                              "--topics", "/tgt_a,/tgt_slow", "--out", str(out)])
    assert res.exit_code == 3


def test_cli_sync_exit_codes(fx: Path) -> None:
    res = runner.invoke(app, ["sync", str(fx / "sync_mcap"), "--reference", "/ref",
                              "--topics", "/no_hdr"])
    assert res.exit_code == 3 and "--allow-mixed" in res.output
    res = runner.invoke(app, ["sync", str(fx / "sync_mcap"), "--topics", "/tgt_a"])
    assert res.exit_code == 2  # --reference is required
    res = runner.invoke(app, ["sync", str(fx / "sync_mcap"), "--reference", "/ref",
                              "--topics", "/tgt_a", "--json", "--one-to-one"])
    assert res.exit_code == 0 and json.loads(res.stdout)["config"]["one_to_one"] is True
