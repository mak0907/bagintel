"""Parser-independent access to decoded messages.

Decoded messages are plain dataclasses whose numeric arrays are numpy arrays, so
everything here uses attribute access and ``dataclasses`` only (no rosbags import).
"""

from __future__ import annotations

import dataclasses
import math
from collections import Counter
from typing import Any, ClassVar, get_origin

import numpy as np

NS_PER_S = 1_000_000_000

# Fields where +/-inf or NaN are legitimate by ROS convention (REP 117 for ranges).
NONFINITE_ALLOWED: dict[str, frozenset[str]] = {
    "sensor_msgs/msg/LaserScan": frozenset({"ranges", "intensities"}),
    "sensor_msgs/msg/Range": frozenset({"range"}),
    # BatteryState.msg: "NaN if unmeasured" for these fields.
    "sensor_msgs/msg/BatteryState": frozenset({
        "voltage", "temperature", "current", "charge", "capacity", "design_capacity",
        "percentage", "cell_voltage", "cell_temperature"}),
}

_FIELD_CACHE: dict[type, tuple[str, ...]] = {}


def _is_data_field(f: dataclasses.Field) -> bool:
    """False for what rosbags adds besides the data: ``__msgtype__`` and the message's
    constants (``STATUS_FIX``, ``INT8``...). rosbags declares both as ``ClassVar`` with
    string annotations, which ``dataclasses.fields()`` does not recognise, so they
    would otherwise look like fields."""
    if f.name.startswith("__"):
        return False
    t = f.type
    if isinstance(t, str):
        return not t.removeprefix("typing.").startswith("ClassVar")
    return get_origin(t) is not ClassVar and t is not ClassVar


def field_names(obj: Any) -> tuple[str, ...]:
    """Data field names of a decoded message, in declaration order (cached per class)."""
    if not dataclasses.is_dataclass(obj) or isinstance(obj, type):
        return ()
    cls = type(obj)
    names = _FIELD_CACHE.get(cls)
    if names is None:
        names = tuple(f.name for f in dataclasses.fields(obj) if _is_data_field(f))
        _FIELD_CACHE[cls] = names
    return names


def count_nonfinite(msg: Any, skip: frozenset[str] = frozenset()) -> Counter[str]:
    """Count NaN/inf values per field path (``a.b``, ``list[].c``, ``array[]``).

    Integer, string and byte arrays are ignored. Top-level fields in ``skip`` are not
    checked (see :data:`NONFINITE_ALLOWED`).
    """
    out: Counter[str] = Counter()
    _walk(msg, "", skip, out)
    return out


def _walk(obj: Any, prefix: str, skip: frozenset[str], out: Counter[str]) -> None:
    for name in field_names(obj):
        if not prefix and name in skip:
            continue
        v = getattr(obj, name)
        path = f"{prefix}{name}"
        if isinstance(v, float):
            if not math.isfinite(v):
                out[path] += 1
        elif isinstance(v, np.ndarray):
            if v.dtype.kind == "f" and v.size:
                bad = v.size - int(np.count_nonzero(np.isfinite(v)))
                if bad:
                    out[f"{path}[]"] += bad
        elif isinstance(v, list):
            for item in v:
                if dataclasses.is_dataclass(item):
                    _walk(item, f"{path}[].", frozenset(), out)
        elif dataclasses.is_dataclass(v):
            _walk(v, f"{path}.", frozenset(), out)


def header_of(msg: Any) -> Any | None:
    """The top-level ``header`` field, if the message has one."""
    return getattr(msg, "header", None) if "header" in field_names(msg) else None


def stamp_ns(stamp: Any) -> int:
    """``builtin_interfaces/Time`` to integer nanoseconds."""
    return int(stamp.sec) * NS_PER_S + int(stamp.nanosec)


def yaw_from_quaternion(x: float, y: float, z: float, w: float) -> float:
    """Yaw (rotation about z, radians) of a quaternion; assumes a normalised input."""
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def quaternion_norm(q: Any) -> float:
    return math.sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w)


def wrap_angle(a: float) -> float:
    """Wrap to (-pi, pi]."""
    return math.atan2(math.sin(a), math.cos(a))
