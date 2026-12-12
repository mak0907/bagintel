from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pytest

from bagintel.extraction.field_paths import (
    MISSING,
    FieldPathError,
    Step,
    extract,
    parse_path,
    plan_columns,
    resolve,
)


@dataclass
class Time:
    sec: int = 5
    nanosec: int = 7


@dataclass
class Header:
    stamp: Time = field(default_factory=Time)
    frame_id: str = "odom"


@dataclass
class Item:
    name: str = "a"
    value: float = 1.5


@dataclass
class Msg:
    header: Header = field(default_factory=Header)
    ranges: np.ndarray = field(default_factory=lambda: np.array([1.0, np.inf], np.float32))
    data: np.ndarray = field(default_factory=lambda: np.array([1, 2, 3], np.uint8))
    names: list = field(default_factory=lambda: ["x", "y"])
    items: list = field(default_factory=lambda: [Item(), Item("b", 2.5)])
    flag: bool = True


def names(cols):
    return [c.name for c in cols]


def test_parse_path() -> None:
    assert parse_path("a.b[2].c") == (Step("a"), Step("b"), Step(index=2), Step("c"))
    assert parse_path("r[-1]") == (Step("r"), Step(index=-1))
    for bad in ("", "a..b", "a.", "1a", "a[x]", "a b"):
        with pytest.raises(FieldPathError):
            parse_path(bad)


def test_resolve_and_missing_index() -> None:
    m = Msg()
    assert resolve(m, parse_path("header.stamp.sec")) == 5
    assert resolve(m, parse_path("items[1].name")) == "b"
    assert resolve(m, parse_path("ranges[5]")) is MISSING
    with pytest.raises(FieldPathError, match="no field 'stmp'") as ei:
        resolve(m, parse_path("header.stmp"), "header.stmp")
    assert "stamp" in ei.value.hint
    with pytest.raises(FieldPathError, match="cannot index"):
        resolve(m, parse_path("flag[0]"), "flag[0]")


def test_expand_all_fields_csv_skips_arrays_and_binary() -> None:
    cols, skipped = plan_columns(Msg(), None, "csv")
    assert names(cols) == ["header.stamp.sec", "header.stamp.nanosec", "header.frame_id", "flag"]
    assert any(s.startswith("ranges") for s in skipped)
    assert any(s.startswith("data (binary") for s in skipped)
    assert any(s.startswith("items (list of messages)") for s in skipped)


def test_parquet_keeps_lists_binary_opt_in() -> None:
    cols, _ = plan_columns(Msg(), None, "parquet")
    kinds = {c.name: c.kind for c in cols}
    assert kinds["ranges"] == "list_float" and kinds["names"] == "list_str"
    assert "data" not in kinds
    cols, _ = plan_columns(Msg(), None, "parquet", include_binary=True)
    assert {c.name: c.kind for c in cols}["data"] == "binary"


def test_explicit_paths() -> None:
    cols, _ = plan_columns(Msg(), ["header.stamp", "ranges[0]", "items[1].value"], "csv")
    assert names(cols) == ["header.stamp.sec", "header.stamp.nanosec", "ranges[0]",
                           "items[1].value"]
    m = Msg()
    assert [extract(m, c) for c in cols] == [5, 7, 1.0, 2.5]
    with pytest.raises(FieldPathError, match="cannot be exported"):
        plan_columns(Msg(), ["ranges"], "csv")
    with pytest.raises(FieldPathError, match="list of messages"):
        plan_columns(Msg(), ["items"], "parquet")
    cols, _ = plan_columns(Msg(), ["ranges[9]", "names[5]"], "csv")  # kind from container
    assert [(c.kind, extract(Msg(), c)) for c in cols] == [("float", None), ("str", None)]
    with pytest.raises(FieldPathError, match="out of range"):
        plan_columns(Msg(), ["items[5].value"], "csv")
    cols, _ = plan_columns(Msg(), ["ranges[1]", "ranges[1]"], "csv")
    assert names(cols) == ["ranges[1]"]


def test_extract_types_and_missing() -> None:
    m = Msg()
    cols, _ = plan_columns(m, ["ranges", "flag", "data"], "parquet", include_binary=True)
    assert [extract(m, c) for c in cols] == [[1.0, float("inf")], True, b"\x01\x02\x03"]
    cols, _ = plan_columns(m, ["items[1].name"], "csv")
    m.items = [Item()]
    assert extract(m, cols[0]) is None


def test_primitive_types_refine_kinds() -> None:
    prim = {"ranges": "float32[]", "header.stamp.sec": "int32", "items.value": "float32",
            "big": "uint64"}

    @dataclass
    class M(Msg):
        big: int = 2**64 - 1
        bigs: np.ndarray = field(default_factory=lambda: np.array([1], np.uint64))

    cols, _ = plan_columns(M(), ["ranges", "ranges[0]", "header.stamp.sec", "items[1].value",
                                 "big"], "parquet", primitives={**prim, "bigs": "uint64[]"})
    assert [(c.kind, c.ros_type) for c in cols] == [
        ("list_float32", "float32[]"), ("float32", "float32"), ("int", "int32"),
        ("float32", "float32"), ("uint64", "uint64")]
    assert extract(M(), cols[-1]) == 2**64 - 1


def test_missing_in_first_message_uses_declared_type() -> None:
    """e.g. a service request event: response[] is empty, response[0].sum is still int64."""
    m = Msg()
    m.items = []
    prim = {"items.value": "float32", "items.name": "string", "ranges": "float32[]"}
    cols, _ = plan_columns(m, ["items[0].value", "items[0].name", "ranges[7]"], "csv",
                           primitives=prim)
    assert [(c.name, c.kind) for c in cols] == [
        ("items[0].value", "float32"), ("items[0].name", "str"), ("ranges[7]", "float32")]
    assert [extract(m, c) for c in cols] == [None, None, None]
    with pytest.raises(FieldPathError, match="out of range"):
        plan_columns(m, ["items[0].value"], "csv")  # no declared type: cannot know


def test_message_constants_are_not_fields() -> None:
    """rosbags declares constants (and __msgtype__) as string ClassVar annotations, which
    dataclasses.fields() reports as fields: they must not become columns or preview rows."""
    from rosbags.typesys import Stores, get_typestore

    from bagintel.analysis.fields import field_names
    from bagintel.services.explore import to_tree

    T = get_typestore(Stores.ROS2_JAZZY).types
    status = T["sensor_msgs/msg/NavSatStatus"](status=0, service=1)
    assert field_names(status) == ("status", "service")
    point = T["sensor_msgs/msg/PointField"](name="x", offset=0, datatype=7, count=1)
    assert [n.name for n in to_tree("p", point).children] == ["name", "offset", "datatype",
                                                               "count"]
