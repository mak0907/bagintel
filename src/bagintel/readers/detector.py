"""Detect what kind of bag an input path is, from content and metadata, not extensions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from bagintel.core.errors import InvalidInputError, UnsupportedFormatError
from bagintel.core.models import InputKind, Issue, Severity, StorageFormat
from bagintel.core.paths import safe_join
from bagintel.readers.metadata import METADATA_FILE, BagMetadata, parse_metadata

MCAP_MAGIC = b"\x89MCAP0\r\n"
SQLITE_MAGIC = b"SQLite format 3\x00"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
ROSBAG1_MAGIC = b"#ROSBAG V2.0"

_STORAGE_IDS = {"sqlite3": StorageFormat.SQLITE3, "mcap": StorageFormat.MCAP}
_STORAGE_SUFFIXES = (".db3", ".mcap")


@dataclass(frozen=True)
class DetectedInput:
    """A validated input, ready to hand to a reader."""

    path: Path  # resolved path the user gave
    kind: InputKind
    storage_format: StorageFormat
    storage_files: tuple[Path, ...]
    metadata: BagMetadata | None
    issues: tuple[Issue, ...] = ()


def sniff_file(path: Path) -> StorageFormat:
    """Identify a single storage file by its magic bytes (and, for SQLite, its tables)."""
    try:
        with path.open("rb") as f:
            head = f.read(16)
    except OSError as exc:
        raise InvalidInputError(f"Cannot read {path}: {exc}") from exc
    if head.startswith(MCAP_MAGIC):
        return StorageFormat.MCAP
    if head.startswith(SQLITE_MAGIC):
        return StorageFormat.SQLITE3 if _is_rosbag2_sqlite(path) else StorageFormat.UNKNOWN
    return StorageFormat.UNKNOWN


def _is_rosbag2_sqlite(path: Path) -> bool:
    """True if the SQLite database has rosbag2's ``topics`` and ``messages`` tables.

    Opened with ``immutable=1`` and read-only, so the file is never touched.
    """
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        try:
            rows = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return False
    tables = {r[0] for r in rows}
    return {"topics", "messages"} <= tables


def _unsupported_file_hint(path: Path) -> UnsupportedFormatError:
    try:
        with path.open("rb") as f:
            head = f.read(16)
    except OSError:
        head = b""
    if head.startswith(ROSBAG1_MAGIC):
        return UnsupportedFormatError(f"{path} is a ROS 1 bag; only ROS 2 bags are supported.")
    if head.startswith(ZSTD_MAGIC):
        return UnsupportedFormatError(
            f"{path} is a zstd-compressed file.",
            hint="Point at the bag directory (with metadata.yaml) so compression can be handled.",
        )
    if head.startswith(SQLITE_MAGIC):
        return UnsupportedFormatError(
            f"{path} is an SQLite database but not a rosbag2 bag (no topics/messages tables)."
        )
    return UnsupportedFormatError(f"{path} is not an MCAP or rosbag2 SQLite file.")


def _detect_file(path: Path) -> DetectedInput:
    fmt = sniff_file(path)
    if fmt is StorageFormat.UNKNOWN:
        raise _unsupported_file_hint(path)
    issues: list[Issue] = []
    meta_path = path.parent / METADATA_FILE
    if meta_path.is_file():
        try:
            listed = parse_metadata(meta_path).relative_file_paths
        except InvalidInputError:
            listed = ()
        if path.name in listed:
            split = len(listed) > 1
            issues.append(
                Issue(
                    Severity.WARNING if split else Severity.INFO,
                    "part_of_bag_directory",
                    f"This file belongs to the bag directory {path.parent}"
                    + (f" with {len(listed)} storage files; only this file's messages are read."
                       if split else "; its metadata (type hashes, distro) is not used.")
                    + " Pass the directory instead.",
                )
            )
    kind = InputKind.MCAP_FILE if fmt is StorageFormat.MCAP else InputKind.SQLITE_FILE
    return DetectedInput(path, kind, fmt, (path,), None, tuple(issues))


def _detect_directory(path: Path) -> DetectedInput:
    meta_path = path / METADATA_FILE
    if not meta_path.is_file():
        candidates = sorted(p.name for p in path.iterdir() if p.suffix in _STORAGE_SUFFIXES)
        hint = (
            f"Found storage file(s) {', '.join(candidates)}; pass one of them directly."
            if candidates
            else None
        )
        raise InvalidInputError(f"{path} has no {METADATA_FILE}; it is not a bag directory.",
                                hint=hint)
    meta = parse_metadata(meta_path)
    storage = _STORAGE_IDS.get((meta.storage_identifier or "").lower())
    if storage is None:
        raise UnsupportedFormatError(
            f"Storage plugin {meta.storage_identifier!r} in {meta_path} is not supported "
            "(supported: sqlite3, mcap)."
        )
    if not meta.relative_file_paths:
        raise InvalidInputError(f"{meta_path} lists no storage files (relative_file_paths).")

    issues: list[Issue] = []
    files = tuple(safe_join(path, rel) for rel in meta.relative_file_paths)
    missing = [f.name for f in files if not f.is_file()]
    if missing:
        raise InvalidInputError(
            f"Storage file(s) listed in {meta_path} are missing: {', '.join(missing)}."
        )
    compressed = (meta.compression_mode or "").lower() == "file"
    if not compressed:
        for f in files:
            if (actual := sniff_file(f)) is not storage:
                raise InvalidInputError(
                    f"{f.name} does not look like {storage.value} storage "
                    f"(detected: {actual.value}) although {METADATA_FILE} says so."
                )
    if meta.compression_mode and meta.compression_mode.lower() not in ("", "none"):
        issues.append(
            Issue(
                Severity.INFO,
                "compressed_bag",
                f"Bag uses {meta.compression_format} compression in {meta.compression_mode} "
                "mode. File-mode bags are decompressed to a temporary directory while reading.",
            )
        )
    listed = {f.name for f in files}
    extra = sorted(
        p.name for p in path.iterdir()
        if p.is_file() and p.suffix in _STORAGE_SUFFIXES and p.name not in listed
    )
    if extra:
        issues.append(
            Issue(
                Severity.WARNING,
                "unlisted_storage_files",
                f"Storage files not listed in {METADATA_FILE} are ignored: {', '.join(extra)}.",
            )
        )
    return DetectedInput(path, InputKind.BAG_DIRECTORY, storage, files, meta, tuple(issues))


def detect(path: Path | str) -> DetectedInput:
    """Validate an input path and determine its bag kind and storage files.

    Raises:
        InvalidInputError: If the path does not exist or the bag layout is broken.
        UnsupportedFormatError: If the input is not a supported ROS 2 bag.
    """
    p = Path(path).expanduser()
    if not p.exists():
        raise InvalidInputError(f"Input path {p} does not exist.")
    p = p.resolve()
    return _detect_directory(p) if p.is_dir() else _detect_file(p)
