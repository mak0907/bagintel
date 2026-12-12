from __future__ import annotations

from pathlib import Path

import pytest

from bagintel.core.errors import InvalidInputError, SchemaDefinitionError
from bagintel.schemas.builtin_profiles import (
    DEFAULT_PROFILE,
    available_profiles,
    resolve_profile,
)
from bagintel.schemas.custom_definitions import load_definitions


def test_profiles_include_user_distros() -> None:
    names = available_profiles()
    assert {"foxy", "humble", "jazzy"} <= set(names)
    assert DEFAULT_PROFILE in names


@pytest.mark.parametrize(("requested", "distro", "expected"), [
    ("foxy", "jazzy", ("foxy", "user")),
    ("ROS2_Humble", None, ("humble", "user")),
    (None, "jazzy", ("jazzy", "bag_metadata")),
    (None, "rosbags", (DEFAULT_PROFILE, "default")),
    (None, None, (DEFAULT_PROFILE, "default")),
])
def test_resolve_profile(requested, distro, expected) -> None:
    p = resolve_profile(requested, distro)
    assert (p.name, p.source) == expected


def test_resolve_unknown_profile() -> None:
    with pytest.raises(InvalidInputError) as ei:
        resolve_profile("kinetic", None)
    assert ei.value.hint and "jazzy" in ei.value.hint


def test_load_msg_and_idl(tmp_path: Path) -> None:
    (tmp_path / "pkg_a" / "msg").mkdir(parents=True)
    (tmp_path / "pkg_a" / "msg" / "Foo.msg").write_text("int32 a\nstring b\n")
    (tmp_path / "pkg_b" / "msg").mkdir(parents=True)
    (tmp_path / "pkg_b" / "msg" / "Bar.idl").write_text(
        "module pkg_b { module msg { struct Bar { double x; }; }; };")
    (tmp_path / "pkg_b" / "srv").mkdir()
    (tmp_path / "pkg_b" / "srv" / "Ignored.srv").write_text("int32 a\n---\nint32 b\n")
    defs = load_definitions(tmp_path)
    assert defs.type_names == ("pkg_a/msg/Foo", "pkg_b/msg/Bar")
    assert defs.origin["pkg_a/msg/Foo"].name == "Foo.msg"


def test_load_rejects_flat_msg(tmp_path: Path) -> None:
    (tmp_path / "Foo.msg").write_text("int32 a\n")
    with pytest.raises(SchemaDefinitionError) as ei:
        load_definitions(tmp_path)
    assert ei.value.hint and "<package_name>/msg/Foo.msg" in ei.value.hint


def test_load_rejects_bad_idl_and_empty(tmp_path: Path) -> None:
    with pytest.raises(SchemaDefinitionError, match="No .msg"):
        load_definitions(tmp_path)
    (tmp_path / "p" / "msg").mkdir(parents=True)
    (tmp_path / "p" / "msg" / "X.idl").write_text("garbage {")
    with pytest.raises(SchemaDefinitionError, match="Cannot parse"):
        load_definitions(tmp_path)


def test_load_conflicting_definitions(tmp_path: Path) -> None:
    for sub, body in (("a", "int32 v\n"), ("b", "float64 v\n")):
        d = tmp_path / sub / "pkg" / "msg"
        d.mkdir(parents=True)
        (d / "T.msg").write_text(body)
    with pytest.raises(SchemaDefinitionError, match="defined differently"):
        load_definitions(tmp_path)


def test_load_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError):
        load_definitions(tmp_path / "nope")


GENERATED_IDL = """// generated from rosidl_adapter/resource/msg.idl.em
// with input from my_robot_msgs/msg/Battery.msg

#include "std_msgs/msg/Header.idl"

module my_robot_msgs {
  module msg {
    @verbatim (language="comment", text=
      "Battery state")
    struct Battery {
      std_msgs::msg::Header header;

      @unit (value="V")
      float voltage;

      uint8 percent;
    };
  };
};
"""

SERVICE_EVENT_IDL = """#include "service_msgs/msg/ServiceEventInfo.idl"
module example_interfaces { module srv {
  struct AddTwoInts_Request { int64 a; int64 b; };
  struct AddTwoInts_Response { int64 sum; };
  struct AddTwoInts_Event {
    service_msgs::msg::ServiceEventInfo info;
    sequence<example_interfaces::srv::AddTwoInts_Request, 1> request;
    sequence<example_interfaces::srv::AddTwoInts_Response, 1> response;
  };
}; };
"""


def test_load_rosidl_generated_idl_with_includes_next_to_msg(tmp_path: Path) -> None:
    """An install's share/<pkg>/msg holds X.msg and the generated X.idl (with #include)."""
    d = tmp_path / "my_robot_msgs" / "msg"
    d.mkdir(parents=True)
    (d / "Battery.idl").write_text(GENERATED_IDL)
    (d / "Battery.msg").write_text("std_msgs/Header header\nfloat32 voltage\nuint8 percent\n")
    srv = tmp_path / "example_interfaces" / "srv"
    srv.mkdir(parents=True)
    (srv / "AddTwoInts_Event.idl").write_text(SERVICE_EVENT_IDL)
    defs = load_definitions(tmp_path)
    assert {"my_robot_msgs/msg/Battery", "example_interfaces/srv/AddTwoInts_Event"} <= set(
        defs.fielddefs)
