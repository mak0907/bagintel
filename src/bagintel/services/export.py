"""``export`` service: one pass over the bag feeding one or more CSV/Parquet exports."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bagintel import __version__
from bagintel.core.errors import BagIntelError, InvalidInputError
from bagintel.core.logging import get_logger
from bagintel.core.models import DecodeStatus, to_jsonable
from bagintel.extraction.export import open_sink
from bagintel.extraction.field_paths import Column, FieldPathError, extract, plan_columns
from bagintel.inventory.scanner import open_bag
from bagintel.reporting.io import atomic_write_text, check_output_dir, dumps_json
from bagintel.services.rates import to_ns

log = get_logger("export")
ProgressFn = Callable[[int, int | None], None]
FORMATS = ("csv", "parquet")
SIDECAR_SUFFIX = ".meta.json"


@dataclass(frozen=True)
class ExportSpec:
    """One export: a topic, fields (``None`` = all exportable fields), format and target."""

    topic: str
    out: Path
    format: str = "parquet"
    fields: tuple[str, ...] | None = None
    include_binary: bool = False

    @property
    def sidecar(self) -> Path:
        return self.out.with_name(self.out.name + SIDECAR_SUFFIX)


@dataclass(frozen=True)
class ExportResult:
    spec: ExportSpec
    message_type: str
    rows: int
    columns: tuple[dict[str, str], ...]
    skipped_fields: tuple[str, ...]
    missing_values: dict[str, int]  # column -> rows where an index was out of range
    skipped_messages: dict[str, int] = field(default_factory=dict)  # decode status -> count


def infer_format(out: Path, fmt: str | None) -> str:
    """Explicit format, else from the file suffix, else parquet."""
    if fmt:
        f = fmt.lower()
    else:
        f = {".csv": "csv", ".parquet": "parquet", ".pq": "parquet"}.get(out.suffix.lower(),
                                                                         "parquet")
    if f not in FORMATS:
        raise InvalidInputError(f"Unknown export format {fmt!r}; use csv or parquet.")
    return f


def load_export_config(path: Path, out_dir: Path | None) -> list[ExportSpec]:
    """Read ``exports:`` from a YAML file (see examples/export_config.yaml).

    Each entry: ``topic`` (required), ``fields`` (list, optional = all), ``format``
    (csv|parquet), ``out`` (file; relative paths are relative to ``out_dir`` or the current
    directory), ``include_binary`` (bool).
    """
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    try:
        data = YAML(typ="safe").load(Path(path).read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise InvalidInputError(f"Cannot read export config {path}: {exc}") from exc
    entries = data.get("exports") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise InvalidInputError(f"{path} needs a non-empty 'exports:' list.")
    base = Path(out_dir) if out_dir else Path.cwd()
    specs = []
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or not e.get("topic"):
            raise InvalidInputError(f"{path}: exports[{i}] needs a 'topic'.")
        fmt_in = e.get("format")
        out = e.get("out")
        fmt = infer_format(Path(out) if out else Path(), fmt_in)
        if out is None:
            slug = str(e["topic"]).strip("/").replace("/", "_") or "root"
            out = f"{slug}.{fmt}"
        fields = e.get("fields")
        if fields is not None and (not isinstance(fields, list) or not fields):
            raise InvalidInputError(f"{path}: exports[{i}].fields must be a non-empty list.")
        specs.append(ExportSpec(str(e["topic"]), base / out, fmt,
                                tuple(str(f) for f in fields) if fields else None,
                                bool(e.get("include_binary", False))))
    return specs


def _fingerprint(files: Any) -> list[dict[str, Any]]:
    out = []
    for f in files:
        st = f.path.stat()
        out.append({"path": str(f.path), "size_bytes": st.st_size, "mtime_ns": st.st_mtime_ns})
    return out


def topic_file_stem(topic: str) -> str:
    """File-name stem for a topic: ``/robot1/odom`` -> ``robot1__odom``."""
    stem = topic.strip("/").replace("/", "__")
    stem = "".join(ch if ch.isalnum() or ch in "_-." else "_" for ch in stem)
    return stem.lstrip(".") or "topic"


def all_topic_specs(
    summary: Any, out_dir: Path, fmt: str, include_binary: bool = False,
) -> tuple[list[ExportSpec], dict[str, str]]:
    """One spec per exportable topic, and ``{topic: reason}`` for the topics left out.

    Left out: topics without messages and topics without a usable definition. File names
    are unique case-insensitively (a numeric suffix is added on a clash).
    """
    ext = ".parquet" if fmt == "parquet" else ".csv"
    specs: list[ExportSpec] = []
    skipped: dict[str, str] = {}
    used: set[str] = set()
    for t in summary.topics:
        if not t.message_count:
            skipped[t.name] = "no messages"
            continue
        if t.schema_source.value in ("missing", "schemaless"):
            skipped[t.name] = f"no message definition for {t.message_type}"
            continue
        stem = base = topic_file_stem(t.name)
        n = 2
        while stem.lower() in used:
            stem = f"{base}_{n}"
            n += 1
        used.add(stem.lower())
        specs.append(ExportSpec(t.name, out_dir / f"{stem}{ext}", fmt, None, include_binary))
    return specs, skipped


def export_topics(
    path: Path | str,
    specs: list[ExportSpec],
    *,
    start_s: str | float | None = None,
    end_s: str | float | None = None,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    overwrite: bool = False,
    skip_undecodable: bool = False,
    chunk_rows: int = 10_000,
    progress: ProgressFn | None = None,
    left_out: dict[str, str] | None = None,
) -> list[ExportResult]:
    """Run all exports in one streaming pass. All-or-nothing per call: on any error no
    export file (and no sidecar) is left behind.

    With ``left_out`` (a dict to fill), a topic that has no decodable message in the
    window, or no field the format can hold, produces no file and no result; its reason
    is recorded in ``left_out`` instead of failing the export. It is still an error if
    no topic produces output.

    Raises:
        InvalidInputError: Bad topics, fields, outputs, or nothing to export.
        BagReadError: The bag cannot be read.
    """
    if not specs:
        raise InvalidInputError("Nothing to export: give --topic or --config.")
    targets = [s.out.expanduser().resolve() for s in specs]
    if len(set(targets)) != len(targets):
        raise InvalidInputError("Two exports write to the same file.")
    t0 = time.perf_counter()
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        for s in specs:
            check_output_dir(s.out.parent, summary.input_path)
            t = summary.topic(s.topic)
            if t is None:
                raise InvalidInputError(f"Topic {s.topic} is not in the bag.",
                                        hint="Available: " + ", ".join(x.name for x in
                                                                       summary.topics))
            if t.schema_source.value in ("missing", "schemaless"):
                raise InvalidInputError(
                    f"{s.topic} ({t.message_type}) cannot be decoded: no message definition.",
                    hint="Supply it with --msg-defs or choose another --ros-profile.")
            for p in (s.out, s.sidecar):
                if p.exists() and not overwrite:
                    raise InvalidInputError(f"{p} already exists.",
                                            hint="Pass --overwrite to replace it.")
        start = summary.start_time_ns
        w_start = None if start_s is None or start is None else start + to_ns(start_s, "--start")
        w_end = None if end_s is None or start is None else start + to_ns(end_s, "--end")
        if w_start is not None and w_end is not None and w_end <= w_start:
            raise InvalidInputError("--end must be after --start.")

        by_topic: dict[str, list[int]] = {}
        for i, s in enumerate(specs):
            by_topic.setdefault(s.topic, []).append(i)
        sinks: list[Any] = [None] * len(specs)
        cols: list[list[Column]] = [[] for _ in specs]
        skipped: list[list[str]] = [[] for _ in specs]
        missing: list[dict[str, int]] = [{} for _ in specs]
        bad: dict[str, dict[str, int]] = {}
        committed: list[int] = []
        n = 0
        try:
            for rec in reader.iter_records(topics=set(by_topic), start_ns=w_start, end_ns=w_end):
                d = reader.decode(rec)
                n += 1
                if progress and n % 5000 == 0:
                    progress(n, None)
                if d.decode_status is not DecodeStatus.DECODED:
                    if not skip_undecodable:
                        raise InvalidInputError(
                            f"{rec.topic}: message at log time {rec.log_time_ns} could not be "
                            f"decoded ({d.decode_status.value}: {d.decode_error}).",
                            hint="Pass --skip-undecodable to leave such messages out "
                                 "(they are counted in the sidecar).")
                    c = bad.setdefault(rec.topic, {})
                    c[d.decode_status.value] = c.get(d.decode_status.value, 0) + 1
                    continue
                for i in by_topic[rec.topic]:
                    s = specs[i]
                    if sinks[i] is False:  # left out (no exportable field)
                        continue
                    if sinks[i] is None:
                        try:
                            cols[i], skipped[i] = plan_columns(
                                d.decoded, list(s.fields) if s.fields else None, s.format,
                                s.include_binary, reader.field_primitives(rec.message_type))
                        except FieldPathError as exc:
                            if left_out is None:
                                raise
                            left_out[s.topic] = (f"no field fits {s.format}"
                                                 + (f" ({exc.hint})" if exc.hint else ""))
                            sinks[i] = False
                            continue
                        sinks[i] = open_sink(s.format, s.out, cols[i], chunk_rows)
                    row: list[Any] = [rec.topic, rec.log_time_ns]
                    for c in cols[i]:
                        v = extract(d.decoded, c)
                        if v is None:
                            missing[i][c.name] = missing[i].get(c.name, 0) + 1
                        row.append(v)
                    sinks[i].write(row)
            empty = [specs[i].topic for i in range(len(specs)) if sinks[i] is None]
            if left_out is not None:
                for t in empty:
                    left_out[t] = "no decodable messages in the selected time range"
                if any(sinks):
                    empty = []
                elif not empty:
                    raise InvalidInputError("No topic has a field that fits the format: "
                                            + "; ".join(f"{t} ({r})"
                                                        for t, r in left_out.items()))
            if empty:
                raise InvalidInputError(
                    f"No decodable messages in the selected range for: {', '.join(empty)}; "
                    "nothing was exported.")
            for i, sink in enumerate(sinks):
                if not sink:
                    continue
                sink.commit()
                committed.append(i)
        except BaseException:
            for i, sink in enumerate(sinks):
                if not sink or i in committed:
                    continue
                try:
                    sink.abort()
                except (OSError, BagIntelError):
                    pass
            for i in committed:  # a later commit failed: do not leave half of the set
                specs[i].out.unlink(missing_ok=True)
            raise
        if progress:
            progress(n, None)

    results = []
    created = datetime.now(UTC).isoformat(timespec="seconds")
    for i, s in enumerate(specs):
        if not sinks[i]:  # left out (only with left_out)
            continue
        t = summary.topic(s.topic)
        res = ExportResult(
            spec=s, message_type=t.message_type if t else "", rows=sinks[i].rows,
            columns=tuple(
                [{"name": "topic", "kind": "str", "ros_type": None},
                 {"name": "log_time_ns", "kind": "int", "ros_type": None}]
                + [{"name": c.name, "kind": c.kind, "ros_type": c.ros_type} for c in cols[i]]),
            skipped_fields=tuple(skipped[i]), missing_values=dict(missing[i]),
            skipped_messages=dict(bad.get(s.topic, {})))
        sidecar = {
            "schema_version": 1,
            "kind": "export",
            "tool": "bagintel",
            "tool_version": __version__,
            "created_at": created,
            "source": {"bag": str(summary.input_path), "storage_format":
                       summary.storage_format.value, "files": _fingerprint(summary.files)},
            "topic": s.topic,
            "message_type": res.message_type,
            "schema_source": t.schema_source.value if t else None,
            "type_profile": summary.type_profile.name,
            "format": s.format,
            "file": s.out.name,
            "rows": res.rows,
            "requested_fields": list(s.fields) if s.fields else "all",
            "columns": list(res.columns),
            "skipped_fields": list(res.skipped_fields),
            "missing_values": res.missing_values,
            "skipped_undecodable_messages": res.skipped_messages,
            "time": {
                "log_time_ns": "recorder log time (integer ns since the Unix epoch)",
                "header_fields": "exported exactly as recorded (sec / nanosec)",
                "window_start_ns": w_start, "window_end_ns": w_end},
            "units": "as in the message definition; no unit or frame conversion",
            "types": "float32 fields are stored as float32 (Parquet) or their shortest "
                     "float32 text (CSV); uint64 as uint64",
        }
        atomic_write_text(s.sidecar, dumps_json(to_jsonable(sidecar)))
        results.append(res)
    log.info("export done", extra={"ctx": {"input_path": summary.input_path,
                                            "exports": len(specs), "messages": n,
                                            "elapsed_s": f"{time.perf_counter() - t0:.2f}"}})
    return results
