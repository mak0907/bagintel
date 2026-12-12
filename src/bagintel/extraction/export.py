"""Chunked CSV / Parquet writers.

Rows are written to a temporary file next to the target and renamed only when the export
succeeds, so a failed export never leaves a partial file behind. Every row starts with
``topic`` and ``log_time_ns`` (recorder log time, integer nanoseconds).
"""

from __future__ import annotations

import csv
import os
import tempfile
from pathlib import Path
from typing import Any

from bagintel.core.errors import InvalidInputError
from bagintel.extraction.field_paths import Column
from bagintel.reporting.io import default_file_mode

BASE_COLUMNS = ("topic", "log_time_ns")
DEFAULT_CHUNK_ROWS = 10_000
CHUNK_BYTES = 8 * 1024 * 1024  # also flush when buffered binary/list data exceeds this


def _tmp_path(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".part")
    os.close(fd)
    os.chmod(tmp, default_file_mode())  # mkstemp creates 0600
    return Path(tmp)


def _csv_cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return repr(v)  # shortest exact round-trip representation
    return v


def _csv_float32(v: Any) -> Any:
    """Shortest text that reads back as the same float32 (15.99, not 15.989999771118164)."""
    if v is None:
        return ""
    import numpy as np

    return str(np.float32(v))


class CsvSink:
    """Stream rows to CSV. Scalar columns only."""

    def __init__(self, target: Path, columns: list[Column]) -> None:
        self.target = target
        self.columns = columns
        self.tmp = _tmp_path(target)
        self._f = self.tmp.open("w", encoding="utf-8", newline="")
        self._w = csv.writer(self._f, lineterminator="\n")
        self._w.writerow([*BASE_COLUMNS, *(c.name for c in columns)])
        self._fmt = [_csv_cell] * len(BASE_COLUMNS) + [
            _csv_float32 if c.kind == "float32" else _csv_cell for c in columns]
        self.rows = 0

    def write(self, row: list[Any]) -> None:
        self._w.writerow([f(v) for f, v in zip(self._fmt, row, strict=True)])
        self.rows += 1

    def commit(self) -> None:
        self._f.close()
        os.replace(self.tmp, self.target)

    def abort(self) -> None:
        self._f.close()
        self.tmp.unlink(missing_ok=True)


_ARROW_TYPES = {
    "int": "int64", "uint64": "uint64", "float": "float64", "float32": "float32",
    "bool": "bool_", "str": "string",
    "list_int": ("list_", "int64"), "list_uint64": ("list_", "uint64"),
    "list_float": ("list_", "float64"), "list_float32": ("list_", "float32"),
    "list_str": ("list_", "string"), "list_bool": ("list_", "bool_"), "binary": "binary",
}


def arrow_schema(columns: list[Column]) -> Any:
    import pyarrow as pa

    def typ(kind: str) -> Any:
        spec = _ARROW_TYPES[kind]
        if isinstance(spec, tuple):
            return pa.list_(getattr(pa, spec[1])())
        return getattr(pa, spec)()

    fields = [pa.field("topic", pa.string(), nullable=False),
              pa.field("log_time_ns", pa.int64(), nullable=False)]
    fields += [pa.field(c.name, typ(c.kind)) for c in columns]
    return pa.schema(fields)


class ParquetSink:
    """Stream rows to Parquet in row groups of ``chunk_rows``."""

    def __init__(self, target: Path, columns: list[Column],
                 chunk_rows: int = DEFAULT_CHUNK_ROWS) -> None:
        try:
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise InvalidInputError(
                "Parquet export needs pyarrow.",
                hint='Install the export extra: pip install "bagintel[export]" (or "bagintel[all]"), or use --format csv.',
            ) from exc
        self.target = target
        self.columns = columns
        self.chunk_rows = chunk_rows
        self.schema = arrow_schema(columns)
        self.tmp = _tmp_path(target)
        self._w = pq.ParquetWriter(self.tmp, self.schema, compression="zstd")
        self._buf: list[list[Any]] = [[] for _ in self.schema]
        self._bytes = 0
        self.rows = 0

    def write(self, row: list[Any]) -> None:
        for col, v in zip(self._buf, row, strict=True):
            col.append(v)
            if isinstance(v, (bytes, list)):
                # Python list elements cost ~32 B each (object + pointer) until flushed
                self._bytes += len(v) if isinstance(v, bytes) else 32 * len(v)
        self.rows += 1
        if len(self._buf[0]) >= self.chunk_rows or self._bytes >= CHUNK_BYTES:
            self._flush()

    def _flush(self) -> None:
        import pyarrow as pa

        if not self._buf[0]:
            return
        try:
            batch = pa.record_batch(self._buf, schema=self.schema)
        except (pa.ArrowInvalid, OverflowError) as exc:
            raise InvalidInputError(f"Value does not fit its Parquet column type: {exc}") from exc
        self._w.write_batch(batch)
        self._buf = [[] for _ in self.schema]
        self._bytes = 0

    def commit(self) -> None:
        self._flush()
        self._w.close()
        os.replace(self.tmp, self.target)

    def abort(self) -> None:
        try:
            self._w.close()
        finally:
            self.tmp.unlink(missing_ok=True)


def open_sink(fmt: str, target: Path, columns: list[Column],
              chunk_rows: int = DEFAULT_CHUNK_ROWS) -> CsvSink | ParquetSink:
    if fmt == "csv":
        return CsvSink(target, columns)
    if fmt == "parquet":
        return ParquetSink(target, columns, chunk_rows)
    raise InvalidInputError(f"Unknown export format {fmt!r} (csv or parquet).")
