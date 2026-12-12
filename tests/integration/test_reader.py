"""RosbagsReader + inspect service against the generated fixture matrix."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from bagintel.core.errors import BagReadError, InvalidInputError
from bagintel.core.models import DecodeStatus, SchemaSource, Severity
from bagintel.inventory.scanner import inspect_bag, open_bag


def codes(summary, topic=None):
    return sorted(i.code for i in summary.issues if topic is None or i.topic == topic)


@pytest.mark.parametrize("name", ["jazzy_sqlite", "jazzy_mcap", "jazzy_mcap/jazzy_mcap.mcap"])
def test_jazzy_bags_embedded(fx: Path, gen, name: str) -> None:
    s = inspect_bag(fx / name, check_decode=True)
    assert [(t.name, t.message_count, t.schema_source) for t in s.topics] == [
        ("/imu", gen.N_IMU, SchemaSource.EMBEDDED), ("/odom", gen.N_ODOM, SchemaSource.EMBEDDED)]
    assert all(t.decode_check.status is DecodeStatus.DECODED for t in s.topics)
    # rosbag2 records type hashes in metadata.yaml, so a standalone .mcap has none
    standalone = name.endswith(".mcap")
    assert all((t.type_hash is None) if standalone else t.type_hash.startswith("RIHS01_")
               for t in s.topics)
    assert codes(s) == (["part_of_bag_directory"] if standalone else [])
    assert all(i.severity is Severity.INFO for i in s.issues)


def test_times_are_int_ns_and_match_fixture(fx: Path, gen) -> None:
    s = inspect_bag(fx / "jazzy_mcap")
    last = max((gen.N_ODOM - 1) * gen.ODOM_PERIOD_NS, (gen.N_IMU - 1) * gen.IMU_PERIOD_NS)
    assert s.start_time_ns == gen.BASE_NS
    assert s.end_time_ns == gen.BASE_NS + last
    assert s.duration_ns == last
    assert isinstance(s.start_time_ns, int)
    assert s.message_count == gen.N_ODOM + gen.N_IMU


@pytest.mark.parametrize("profile", ["foxy", "humble", "jazzy"])
def test_foxy_bag_uses_profile(fx: Path, profile: str) -> None:
    s = inspect_bag(fx / "foxy_sqlite", ros_profile=profile, check_decode=True)
    assert s.metadata_version == 4
    assert (s.type_profile.name, s.type_profile.source) == (profile, "user")
    assert {t.schema_source for t in s.topics} == {SchemaSource.PROFILE}
    assert all(t.decode_check.status is DecodeStatus.DECODED for t in s.topics)


def test_default_profile_without_distro(fx: Path) -> None:
    s = inspect_bag(fx / "foxy_sqlite")
    assert (s.type_profile.name, s.type_profile.source) == ("jazzy", "default")


def test_split_bag(fx: Path, gen) -> None:
    s = inspect_bag(fx / "split_sqlite")
    assert len(s.files) == 2 and all(f.size_bytes for f in s.files)
    assert s.message_count == gen.N_ODOM + gen.N_IMU
    with open_bag(fx / "split_sqlite") as r:
        stamps = [rec.log_time_ns for rec in r.iter_records()]
    assert len(stamps) == gen.N_ODOM + gen.N_IMU and stamps == sorted(stamps)


def test_custom_type_missing_then_supplied(fx: Path) -> None:
    s = inspect_bag(fx / "custom_sqlite", check_decode=True)
    (t,) = s.topics
    assert t.schema_source is SchemaSource.MISSING
    assert t.decode_check.status is DecodeStatus.SCHEMA_MISSING
    assert codes(s) == ["schema_missing"]  # no duplicate decode_failed issue

    s = inspect_bag(fx / "custom_sqlite", msg_defs=fx / "CUSTOM_MSG_DEFS", check_decode=True)
    (t,) = s.topics
    assert t.schema_source is SchemaSource.USER
    assert t.decode_check.status is DecodeStatus.DECODED
    assert s.user_definition_types == ("my_robot_msgs/msg/Battery",)
    assert s.issues == ()


def test_mixed_bag_embedded_plus_user(fx: Path) -> None:
    """The case AnyReader cannot handle: some topics embed definitions, others do not."""
    s = inspect_bag(fx / "mixed_mcap", check_decode=True)
    assert s.topic("/odom").schema_source is SchemaSource.EMBEDDED
    assert s.topic("/battery").schema_source is SchemaSource.MISSING
    assert s.topic("/odom").decode_check.status is DecodeStatus.DECODED

    s = inspect_bag(fx / "mixed_mcap", msg_defs=fx / "CUSTOM_MSG_DEFS", check_decode=True)
    assert s.topic("/battery").schema_source is SchemaSource.USER
    assert s.topic("/battery").decode_check.status is DecodeStatus.DECODED
    assert s.issues == ()


def test_wrong_user_definition_is_flagged_by_hash(fx: Path) -> None:
    s = inspect_bag(fx / "mixed_mcap", msg_defs=fx / "CUSTOM_MSG_DEFS_WRONG", check_decode=True)
    assert codes(s, "/battery") == ["decode_failed", "type_hash_mismatch"]
    assert s.topic("/battery").decode_check.status is DecodeStatus.DECODE_ERROR


def test_embedded_definition_wins_over_user(fx: Path, tmp_path: Path) -> None:
    d = tmp_path / "nav_msgs" / "msg"
    d.mkdir(parents=True)
    (d / "Odometry.msg").write_text("int32 not_really_odometry\n")
    s = inspect_bag(fx / "jazzy_mcap", msg_defs=tmp_path, check_decode=True)
    assert s.topic("/odom").schema_source is SchemaSource.EMBEDDED
    assert s.topic("/odom").decode_check.status is DecodeStatus.DECODED
    assert codes(s) == ["user_definition_ignored"]


def test_schemaless_mcap(fx: Path) -> None:
    s = inspect_bag(fx / "mcap_no_schema.mcap", check_decode=True)
    (t,) = s.topics
    assert (t.name, t.message_count, t.schema_source) == ("/opaque", 5, SchemaSource.SCHEMALESS)
    assert codes(s) == ["schemaless_channel"]
    with open_bag(fx / "mcap_no_schema.mcap") as r:
        recs = list(r.iter_records())
        assert [len(x.raw_data) for x in recs] == [8] * 5
        d = r.decode(recs[0])
    assert d.decode_status is DecodeStatus.SCHEMA_MISSING and d.decoded is None


def test_truncated_mcap_error_has_diagnosis(fx: Path) -> None:
    with pytest.raises(BagReadError) as ei:
        inspect_bag(fx / "truncated_mcap.mcap")
    assert ei.value.exit_code == 4
    assert ei.value.hint and "truncated" in ei.value.hint


def test_iter_records_topic_and_time_filters(fx: Path, gen) -> None:
    with open_bag(fx / "jazzy_mcap") as r:
        odom = list(r.iter_records(topics={"/odom"}))
        assert len(odom) == gen.N_ODOM and {x.topic for x in odom} == {"/odom"}
        assert list(r.iter_records(topics=set())) == []
        start = gen.BASE_NS + 5 * gen.ODOM_PERIOD_NS
        end = gen.BASE_NS + 10 * gen.ODOM_PERIOD_NS
        window = list(r.iter_records(topics={"/odom"}, start_ns=start, end_ns=end))
        assert [x.log_time_ns for x in window] == [
            gen.BASE_NS + i * gen.ODOM_PERIOD_NS for i in range(5, 10)]
        with pytest.raises(InvalidInputError) as ei:
            list(r.iter_records(topics={"/nope"}))
        assert "/odom" in ei.value.hint


def test_decode_returns_message_with_header_time(fx: Path, gen) -> None:
    with open_bag(fx / "jazzy_sqlite") as r:
        rec = next(r.iter_records(topics={"/odom"}))
        d = r.decode(rec)
    assert d.decode_status is DecodeStatus.DECODED
    stamp = d.decoded.header.stamp
    header_ns = stamp.sec * 1_000_000_000 + stamp.nanosec
    assert rec.log_time_ns == gen.BASE_NS
    assert header_ns == gen.BASE_NS - 2_000_000  # header time != log time, kept separate


def test_reader_close_is_idempotent(fx: Path) -> None:
    with open_bag(fx / "jazzy_mcap") as r:
        pass
    r.close()
    with pytest.raises(BagReadError):
        r.inspect()


def test_sources_are_never_modified(fx: Path) -> None:
    def snapshot() -> dict[str, str]:
        return {str(p.relative_to(fx)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(fx.rglob("*")) if p.is_file()}

    before = snapshot()
    for name in ["jazzy_sqlite", "jazzy_mcap", "foxy_sqlite", "split_sqlite", "custom_sqlite",
                 "mixed_mcap", "mcap_no_schema.mcap", "split_sqlite/split_sqlite_0.db3"]:
        with open_bag(fx / name, msg_defs=fx / "CUSTOM_MSG_DEFS") as r:
            r.inspect()
            for rec in r.iter_records():
                r.decode(rec)
    with pytest.raises(BagReadError):
        inspect_bag(fx / "truncated_mcap.mcap")
    assert snapshot() == before


def test_issue_severities_are_valid(fx: Path) -> None:
    s = inspect_bag(fx / "split_sqlite" / "split_sqlite_0.db3")
    assert [(i.severity, i.code) for i in s.issues] == [
        (Severity.WARNING, "part_of_bag_directory")]
