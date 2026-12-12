"""Field paths into decoded messages, and planning of output columns.

Syntax: dot-separated field names with optional ``[index]`` suffixes, e.g.
``pose.pose.position.x``, ``header.stamp``, ``ranges[0]``, ``transforms[0].child_frame_id``.
Negative indexes count from the end. A path that ends at a nested message expands to all of
its leaf fields (``header.stamp`` -> ``header.stamp.sec``, ``header.stamp.nanosec``), so names
and units are kept exactly as in the message definition.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from bagintel.core.errors import InvalidInputError

_SEGMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)((?:\[-?\d+\])*)$")
_INDEX = re.compile(r"\[(-?\d+)\]")

SCALAR_KINDS = ("int", "uint64", "float", "float32", "bool", "str")
LIST_KINDS = ("list_int", "list_uint64", "list_float", "list_float32", "list_str", "list_bool")
# Refinement of the value-derived kind by the ROS primitive type, where it matters for
# storage: uint64 does not fit int64, float32 is kept at its own width.
_REFINE = {
    "uint64": {"int": "uint64", "list_int": "list_uint64"},
    "float32": {"float": "float32", "list_float": "list_float32"},
}


class FieldPathError(InvalidInputError):
    """A field path is malformed or does not exist in the message type."""

    code = "field_path"


@dataclass(frozen=True)
class Step:
    """One attribute access or one index."""

    attr: str | None = None
    index: int | None = None


@dataclass(frozen=True)
class Column:
    """An output column: its name (the field path), how to reach it and its value kind."""

    name: str
    steps: tuple[Step, ...]
    kind: str  # see SCALAR_KINDS, LIST_KINDS, or "binary"
    ros_type: str | None = None  # ROS primitive type of the field (element type for arrays)


class _Missing:
    """Marker for an index that does not exist in a particular message."""

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()


def parse_path(path: str) -> tuple[Step, ...]:
    """Parse ``a.b[2].c`` into steps.

    Raises:
        FieldPathError: For malformed paths.
    """
    text = path.strip()
    if not text:
        raise FieldPathError("Empty field path.")
    steps: list[Step] = []
    for seg in text.split("."):
        m = _SEGMENT.match(seg)
        if not m:
            raise FieldPathError(f"Malformed field path {path!r} (at {seg!r}).",
                                 hint="Use names and [index], e.g. pose.pose.position.x or "
                                      "ranges[0].")
        steps.append(Step(attr=m.group(1)))
        steps.extend(Step(index=int(i)) for i in _INDEX.findall(m.group(2)))
    return tuple(steps)


def _fields(obj: Any) -> tuple[str, ...]:
    """Message field names (rosbags adds a ``__msgtype__`` field, which is not one)."""
    if not dataclasses.is_dataclass(obj):
        return ()
    return tuple(f.name for f in dataclasses.fields(obj) if not f.name.startswith("__"))


def resolve(msg: Any, steps: tuple[Step, ...], path: str = "") -> Any:
    """Follow ``steps``; an out-of-range index gives :data:`MISSING`.

    Raises:
        FieldPathError: If a field does not exist or a non-sequence is indexed.
    """
    cur = msg
    for st in steps:
        if st.attr is not None:
            names = _fields(cur)
            if st.attr not in names:
                where = type(cur).__name__.replace("__msg__", "/msg/").replace("__", "/")
                avail = ", ".join(names) if names else "none (not a message)"
                raise FieldPathError(f"Field path {path!r}: {where} has no field {st.attr!r}.",
                                     hint=f"Available fields: {avail}")
            cur = getattr(cur, st.attr)
        else:
            if not isinstance(cur, (list, tuple, np.ndarray)):
                raise FieldPathError(f"Field path {path!r}: cannot index a "
                                     f"{type(cur).__name__} with [{st.index}].")
            try:
                cur = cur[st.index]
            except IndexError:
                return MISSING
    return cur


def classify(value: Any) -> str | None:
    """Value kind for a leaf value, or ``None`` for a nested message / list of messages."""
    if isinstance(value, (bool, np.bool_)):
        return "bool"
    if isinstance(value, (int, np.integer)):
        return "int"
    if isinstance(value, (float, np.floating)):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, np.ndarray):
        k = value.dtype.kind
        if value.dtype.itemsize == 1 and k in "ui":
            return "binary"
        return {"f": "list_float", "i": "list_int", "u": "list_int", "b": "list_bool"}.get(k)
    if isinstance(value, (list, tuple)):
        if not value or all(isinstance(v, str) for v in value):
            return "list_str"
        if all(isinstance(v, (bool, np.bool_)) for v in value):
            return "list_bool"
        if all(isinstance(v, (int, np.integer)) for v in value):
            return "list_int"
        if all(isinstance(v, (float, int, np.number)) for v in value):
            return "list_float"
        return None
    return None


def _expand(prefix: str, steps: tuple[Step, ...], value: Any, out: list[Column],
            skipped: list[str], explicit: bool) -> None:
    if dataclasses.is_dataclass(value):
        for name in _fields(value):
            _expand(f"{prefix}.{name}" if prefix else name, (*steps, Step(attr=name)),
                    getattr(value, name), out, skipped, explicit=False)
        return
    kind = classify(value)
    if kind is None:
        msg = (f"{prefix} is a list of messages; select one element and a field, e.g. "
               f"{prefix}[0].<field>")
        if explicit:
            raise FieldPathError(msg)
        skipped.append(f"{prefix} (list of messages)")
        return
    out.append(Column(prefix, steps, kind))


def _element_kind(sample: Any, steps: tuple[Step, ...], path: str) -> str:
    """Kind of ``container[i]`` when index ``i`` is out of range in the sample message.

    Works for a final index into a numeric array (kind from its dtype) or a non-empty list.
    """
    if steps[-1].index is None:
        raise FieldPathError(f"Field path {path!r}: index out of range in the first message.")
    container = resolve(sample, steps[:-1], path)
    kind = None
    if isinstance(container, np.ndarray):
        kind = {"f": "float", "i": "int", "u": "int", "b": "bool"}.get(container.dtype.kind)
    elif isinstance(container, (list, tuple)) and container:
        kind = classify(container[0])
    if kind is None or kind in LIST_KINDS or kind == "binary":
        raise FieldPathError(f"Field path {path!r}: index out of range in the first message, "
                             "and the element type cannot be determined from it.",
                             hint="Index a field that the first message has, or use a "
                                  "--start window that begins where it is present.")
    return kind


_INT_TYPES = frozenset({"int8", "uint8", "int16", "uint16", "int32", "uint32", "int64",
                        "byte", "char", "octet"})


def _refine(col: Column, primitives: dict[str, str]) -> Column:
    ros_type = primitives.get(_INDEX.sub("", col.name))
    if ros_type is None:
        return col
    base = ros_type.removesuffix("[]")
    kind = _REFINE.get(base, {}).get(col.kind, col.kind)
    shown = ros_type if kind in LIST_KINDS or kind == "binary" else base
    return Column(col.name, col.steps, kind, shown)


def _kind_from_ros_type(ros_type: str, steps: tuple[Step, ...]) -> str | None:
    """Column kind from the declared ROS type (when the sample has no value to look at)."""
    base, is_array = ros_type.removesuffix("[]"), ros_type.endswith("[]")
    if base in ("float32", "float64", "float", "double"):
        scalar = "float32" if base in ("float32", "float") else "float"
    elif base == "uint64":
        scalar = "uint64"
    elif base in _INT_TYPES:
        scalar = "int"
    elif base == "bool":
        scalar = "bool"
    elif base in ("string", "wstring"):
        scalar = "str"
    else:
        return None
    if is_array and steps[-1].index is None:  # the whole array, not one element
        if base in ("uint8", "byte", "octet", "char"):
            return "binary"
        return {"float32": "list_float32", "float": "list_float", "uint64": "list_uint64",
                "int": "list_int", "bool": "list_bool", "str": "list_str"}[scalar]
    return scalar


def plan_columns(
    sample: Any,
    paths: list[str] | None,
    fmt: str,
    include_binary: bool = False,
    primitives: dict[str, str] | None = None,
) -> tuple[list[Column], list[str]]:
    """Columns for ``paths`` (or every field when ``None``) based on a sample message.

    ``primitives`` (index-free path -> ROS primitive type, from the reader) refines kinds:
    ``uint64`` and ``float32`` fields get matching column types.

    Returns (columns, skipped). Columns the format cannot hold are an error when requested
    explicitly and are skipped (and listed) when they came from expanding all fields.

    Raises:
        FieldPathError: For invalid paths or explicit fields the format cannot hold.
    """
    cols: list[Column] = []
    skipped: list[str] = []
    if paths is None:
        _expand("", (), sample, cols, skipped, explicit=False)
        explicit_names: set[str] = set()
    else:
        explicit_names = set()
        for p in paths:
            steps = parse_path(p)
            value = resolve(sample, steps, p)
            name = p.strip()
            if value is MISSING:
                declared = (primitives or {}).get(_INDEX.sub("", name))
                kind = _kind_from_ros_type(declared, steps) if declared else None
                if kind is None:
                    kind = _element_kind(sample, steps, p)
                cols.append(Column(name, steps, kind))
                explicit_names.add(name)
                continue
            before = len(cols)
            _expand(name, steps, value, cols, skipped, explicit=True)
            if len(cols) == before + 1 and cols[-1].name == name:
                explicit_names.add(name)  # named leaf: an unsupported kind is an error
    if primitives:
        cols = [_refine(c, primitives) for c in cols]
    kept: list[Column] = []
    seen: set[str] = set()
    for c in cols:
        if c.name in seen:
            continue
        seen.add(c.name)
        reason = None
        if c.kind == "binary" and not include_binary:
            reason = "binary payload (use --include-binary with parquet)"
        elif fmt == "csv" and (c.kind in LIST_KINDS or c.kind == "binary"):
            reason = "array (CSV holds scalars only; use parquet or index an element)"
        if reason:
            if c.name in explicit_names and paths is not None:
                raise FieldPathError(f"Field {c.name!r} cannot be exported: {reason}.")
            skipped.append(f"{c.name} ({reason})")
            continue
        kept.append(c)
    if not kept:
        raise FieldPathError("No exportable columns: every selected field was skipped.",
                             hint="; ".join(skipped[:5]) or None)
    return kept, skipped


def extract(msg: Any, col: Column) -> Any:
    """Value of ``col`` in ``msg`` as a plain Python value (``None`` when missing)."""
    v = resolve(msg, col.steps, col.name)
    if v is MISSING:
        return None
    k = col.kind
    if k in ("float", "float32"):
        return float(v)
    if k in ("int", "uint64"):
        return int(v)
    if k == "bool":
        return bool(v)
    if k == "str":
        return str(v)
    if k == "binary":
        return bytes(np.asarray(v, dtype=np.uint8))
    if k in ("list_float", "list_float32"):
        return [float(x) for x in v]
    if k in ("list_int", "list_uint64"):
        return [int(x) for x in v]
    if k == "list_bool":
        return [bool(x) for x in v]
    return [str(x) for x in v]
