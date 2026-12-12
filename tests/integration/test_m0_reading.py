"""Milestone 0: prove rosbags reads every fixture class without ROS installed."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import generate_fixtures as gen
import pytest
from rosbags.highlevel import AnyReader, AnyReaderError
from rosbags.typesys import Stores, get_types_from_msg, get_typestore

ROOT = Path(__file__).resolve().parents[2]


def decode_all(bag: Path, store) -> tuple[dict[str, int], dict[str, int]]:
    ok: dict[str, int] = {}
    bad: dict[str, int] = {}
    with AnyReader([bag], default_typestore=store) as r:
        for c, _t, raw in r.messages():
            try:
                r.deserialize(raw, c.msgtype)
                ok[c.topic] = ok.get(c.topic, 0) + 1
            except KeyError:
                bad[c.topic] = bad.get(c.topic, 0) + 1
    return ok, bad


@pytest.mark.parametrize("name", ["jazzy_sqlite", "jazzy_mcap", "foxy_sqlite", "split_sqlite"])
@pytest.mark.parametrize("profile", [Stores.ROS2_JAZZY, Stores.ROS2_FOXY])
def test_standard_bags_decode(fx: Path, name: str, profile: Stores) -> None:
    ok, bad = decode_all(fx / name, get_typestore(profile))
    assert ok == {"/odom": gen.N_ODOM, "/imu": gen.N_IMU}
    assert bad == {}


def test_embedded_definitions_present_only_in_v9(fx: Path) -> None:
    for name, expect in [("jazzy_mcap", True), ("jazzy_sqlite", True), ("foxy_sqlite", False)]:
        with AnyReader([fx / name], default_typestore=get_typestore(Stores.EMPTY)) as r:
            assert all(bool(c.msgdef and c.msgdef.data) is expect for c in r.connections), name


def test_split_bag_is_one_logical_bag(fx: Path) -> None:
    with AnyReader([fx / "split_sqlite"], default_typestore=get_typestore(Stores.EMPTY)) as r:
        assert r.message_count == gen.N_ODOM + gen.N_IMU
        stamps = [t for _c, t, _ in r.messages()]
    assert stamps == sorted(stamps) and len(stamps) == gen.N_ODOM + gen.N_IMU


def test_definitionless_bag_needs_a_typestore_even_to_open(fx: Path) -> None:
    with pytest.raises(AnyReaderError, match="no type definitions"):
        AnyReader([fx / "foxy_sqlite"]).open()


def test_custom_type_needs_user_definition(fx: Path) -> None:
    bag = fx / "custom_sqlite"
    ok, bad = decode_all(bag, get_typestore(Stores.ROS2_FOXY))
    assert ok == {} and bad == {"/battery": 10}

    store = get_typestore(Stores.ROS2_FOXY)
    msg = (fx / "CUSTOM_MSG_DEFS" / "my_robot_msgs" / "msg" / "Battery.msg").read_text()
    store.register(get_types_from_msg(msg, gen.CUSTOM_TYPE))
    ok, bad = decode_all(bag, store)
    assert ok == {"/battery": 10} and bad == {}


def test_schemaless_mcap_exposes_raw_but_not_decoded(fx: Path) -> None:
    with AnyReader(
        [fx / "mcap_no_schema.mcap"], default_typestore=get_typestore(Stores.EMPTY)
    ) as r:
        (conn,) = r.connections
        assert conn.topic == "/opaque" and conn.msgtype == "__schemaless__"
        raws = [raw for _c, _t, raw in r.messages()]
    assert len(raws) == 5 and all(len(x) == 8 for x in raws)


def test_truncated_mcap_fails_clearly_and_is_not_modified(fx: Path) -> None:
    path = fx / "truncated_mcap.mcap"
    before = path.read_bytes()
    with pytest.raises(AnyReaderError, match="magic"):
        AnyReader([path]).open()
    assert path.read_bytes() == before


def test_reading_a_bag_loads_no_ros_modules(fx: Path) -> None:
    code = (
        "import sys\n"
        "from bagintel.inventory.scanner import inspect_bag\n"
        f"s = inspect_bag({str(fx / 'jazzy_mcap')!r}, check_decode=True)\n"
        "assert s.message_count == 220\n"
        "ros = ('rclpy', 'rosbag2_py', 'rosidl_runtime_py', 'tf2_ros', 'rosidl_parser')\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ros))"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                         check=False)
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.strip() == "[]"
