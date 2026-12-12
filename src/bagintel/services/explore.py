"""Interactive exploration: message preview, field listing and field time series.

Used by the GUI, but independent of it (no Qt imports), so it is tested like any service.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from bagintel.analysis.fields import field_names
from bagintel.analysis.series import BoundedSeries
from bagintel.core.errors import InvalidInputError
from bagintel.core.models import DecodeStatus, HeaderStatus, ProgressFn
from bagintel.extraction.field_paths import (
    LIST_KINDS,
    Column,
    extract,
    parse_path,
    plan_columns,
)
from bagintel.inventory.scanner import open_bag
from bagintel.services.rates import to_ns

NUMERIC_KINDS = ("int", "uint64", "float", "float32", "bool")
MAX_LIST_ITEMS = 32  # longer arrays are shortened in previews


# -- message preview ------------------------------------------------------------------------
@dataclass(frozen=True)
class Node:
    """One field in a message preview tree."""

    name: str
    value: str  # display text; empty for nested messages
    type: str  # python/numpy type description, or the ROS type for nested messages
    children: tuple[Node, ...] = ()


@dataclass(frozen=True)
class PreviewMessage:
    index: int  # position within the topic (0-based, inside the window)
    log_time_ns: int
    header_time_ns: int | None
    status: str  # DecodeStatus value
    error: str | None
    root: Node | None


@dataclass(frozen=True)
class TopicPreview:
    topic: str
    message_type: str
    messages: tuple[PreviewMessage, ...]
    bag_start_ns: int | None


def _unknown_topic(topic: str, summary: Any) -> InvalidInputError:
    """Unknown topic, with the same "Available topics" hint the reader gives."""
    return InvalidInputError(f"Topic {topic} is not in the bag.",
                             hint=f"Available topics: {', '.join(t.name for t in summary.topics)}")


def _ros_type(obj: Any) -> str:
    return getattr(type(obj), "__msgtype__", type(obj).__name__)


def to_tree(name: str, value: Any, max_items: int = MAX_LIST_ITEMS,
            types: dict[str, str] | None = None, path: str = "") -> Node:
    """Plain display tree for a decoded value (message, array, list or scalar).

    ``types`` (index-free path -> ROS primitive type, from the reader) labels leaves with
    their declared type; ``path`` is the index-free path of ``value``.
    """
    types = types or {}
    declared = types.get(path)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        kids = tuple(to_tree(n, getattr(value, n), max_items, types,
                             f"{path}.{n}" if path else n)
                     for n in field_names(value))
        return Node(name, "", _ros_type(value), kids)
    if isinstance(value, np.ndarray):
        n = value.size
        label = f"{(declared or str(value.dtype)).removesuffix('[]')}[{n}]"
        if value.dtype == np.uint8 and n > max_items:
            return Node(name, f"<{n:,} bytes>", label)
        f32 = (declared or "").startswith("float32")
        shown = ", ".join(_fmt(x, f32) for x in value.ravel()[:max_items].tolist())
        more = f", ... ({n:,} values)" if n > max_items else ""
        return Node(name, f"[{shown}{more}]", label)
    if isinstance(value, (list, tuple)):
        if value and dataclasses.is_dataclass(value[0]):
            kids = tuple(to_tree(f"[{i}]", v, max_items, types, path)
                         for i, v in enumerate(value[:max_items]))
            if len(value) > max_items:
                kids += (Node(f"... {len(value) - max_items} more", "", ""),)
            return Node(name, f"{len(value)} item(s)", f"{_ros_type(value[0])}[]", kids)
        shown = ", ".join(_fmt(x) for x in value[:max_items])
        more = f", ... ({len(value):,} items)" if len(value) > max_items else ""
        label = f"{(declared or 'list').removesuffix('[]')}[{len(value)}]"
        return Node(name, f"[{shown}{more}]", label)
    return Node(name, _fmt(value, declared == "float32"), declared or type(value).__name__)


def _fmt(v: Any, float32: bool = False) -> str:
    if isinstance(v, float):
        return str(np.float32(v)) if float32 else repr(v)
    if isinstance(v, str):
        return repr(v)
    return str(v)


def preview_messages(
    path: Path | str,
    topic: str,
    *,
    limit: int = 20,
    start_s: str | float | None = None,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
) -> TopicPreview:
    """Decode the first ``limit`` messages of ``topic`` (from ``start_s`` if given).

    Undecodable messages are included with their status and error.
    """
    if limit < 1:
        raise InvalidInputError("limit must be at least 1.")
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        info = summary.topic(topic)
        if info is None:
            raise _unknown_topic(topic, summary)
        start = summary.start_time_ns
        w_start = None if start_s is None or start is None else start + to_ns(start_s, "start")
        out = []
        types = reader.field_primitives(info.message_type)
        for i, rec in enumerate(reader.iter_records(topics={topic}, start_ns=w_start)):
            if i >= limit:
                break
            d = reader.decode(rec)
            h = reader.header_stamp(rec) if d.decode_status is DecodeStatus.DECODED else None
            out.append(PreviewMessage(
                index=i, log_time_ns=rec.log_time_ns,
                header_time_ns=h.stamp_ns if h and h.status is HeaderStatus.OK else None,
                status=d.decode_status.value, error=d.decode_error,
                root=to_tree(topic, d.decoded, types=types) if d.decoded is not None
                else None))
    return TopicPreview(topic, info.message_type, tuple(out), start)


# -- fields ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class FieldInfo:
    path: str  # field path usable with export/plot, e.g. "pose.pose.position.x"
    kind: str  # column kind (see extraction.field_paths)
    ros_type: str | None
    numeric: bool  # scalar number/bool: can be plotted directly
    array: bool  # list column: plot one element with "path[i]"


def list_fields(
    path: Path | str,
    topic: str,
    *,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
) -> tuple[str, list[FieldInfo]]:
    """All leaf fields of ``topic``'s type, from its first decodable message.

    Returns (message type, fields). Lists of messages are not expanded (they need an index).

    Raises:
        InvalidInputError: Unknown topic, or no message of the topic can be decoded.
    """
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        info = summary.topic(topic)
        if info is None:
            raise _unknown_topic(topic, summary)
        for rec in reader.iter_records(topics={topic}):
            d = reader.decode(rec)
            if d.decoded is None:
                continue
            cols, _ = plan_columns(d.decoded, None, "parquet", include_binary=True,
                                   primitives=reader.field_primitives(rec.message_type))
            return info.message_type, [
                FieldInfo(c.name, c.kind, c.ros_type, c.kind in NUMERIC_KINDS,
                          c.kind in LIST_KINDS) for c in cols]
    raise InvalidInputError(f"No message of {topic} could be decoded, so its fields are "
                            "unknown.", hint="Check the topic's schema with 'bagintel topics "
                                             "--check-decode'; supply --msg-defs if missing.")


# -- time series -----------------------------------------------------------------------------
@dataclass(frozen=True)
class Series:
    """Field values over time, downsampled evenly to at most ``max_points``."""

    topic: str
    time_source: str  # "log_time" | "header_time"
    bag_start_ns: int | None
    t_ns: np.ndarray
    values: dict[str, np.ndarray]  # field path -> float64 (NaN where missing/non-numeric)
    total_messages: int
    skipped_messages: dict[str, int]  # reason -> count (undecodable, no header stamp)


def extract_series(
    path: Path | str,
    topic: str,
    fields: list[str],
    *,
    time_source: str = "log",
    start_s: str | float | None = None,
    end_s: str | float | None = None,
    max_points: int = 20_000,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    progress: ProgressFn | None = None,
) -> Series:
    """Numeric fields of ``topic`` over log or header time (one streaming pass).

    Raises:
        InvalidInputError: Unknown topic, bad or non-numeric field, bad time source.
    """
    if not fields:
        raise InvalidInputError("Choose at least one field to plot.")
    if time_source not in ("log", "header"):
        raise InvalidInputError("time_source must be 'log' or 'header'.")
    for f in fields:
        parse_path(f)
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        info = summary.topic(topic)
        if info is None:
            raise _unknown_topic(topic, summary)
        start = summary.start_time_ns
        w_start = None if start_s is None or start is None else start + to_ns(start_s, "start")
        w_end = None if end_s is None or start is None else start + to_ns(end_s, "end")
        series = BoundedSeries(tuple(fields), max_points)
        cols: list[Column] | None = None
        skipped: dict[str, int] = {}
        n = 0
        for rec in reader.iter_records(topics={topic}, start_ns=w_start, end_ns=w_end):
            n += 1
            if progress and n % 2000 == 0:
                progress(n, info.message_count)
            d = reader.decode(rec)
            if d.decoded is None:
                skipped[d.decode_status.value] = skipped.get(d.decode_status.value, 0) + 1
                continue
            if cols is None:
                cols, _ = plan_columns(d.decoded, fields, "parquet",
                                       primitives=reader.field_primitives(rec.message_type))
                bad = [c.name for c in cols if c.kind not in NUMERIC_KINDS]
                if bad:
                    raise InvalidInputError(
                        f"Not a single number: {', '.join(bad)}.",
                        hint="Plot one element of an array, e.g. ranges[0].")
            t = rec.log_time_ns
            if time_source == "header":
                h = reader.header_stamp(rec)
                if h.status is not HeaderStatus.OK or h.stamp_ns is None:
                    skipped[f"header_{h.status.value}"] = skipped.get(
                        f"header_{h.status.value}", 0) + 1
                    continue
                t = h.stamp_ns
            row = []
            for c in cols:
                v = extract(d.decoded, c)
                row.append(np.nan if v is None else float(v))
            series.add(t, *row)
        if progress:
            progress(n, info.message_count)
    arrays = series.arrays()
    t_ns = arrays.pop("t_ns")
    order = np.argsort(t_ns, kind="stable")  # header time may go backward
    return Series(topic, f"{time_source}_time", start, t_ns[order],
                  {k: v[order] for k, v in arrays.items()}, n, skipped)
