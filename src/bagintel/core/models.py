"""Stable, parser-independent data models.

Analysis, reporting and CLI code only ever see these types, never ``rosbags``
objects. All timestamps are integer nanoseconds since the Unix epoch.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

#: Progress callback used by every long operation: (messages done, total or None).
ProgressFn = Callable[[int, int | None], None]


class StorageFormat(StrEnum):
    """Bag storage backend."""

    SQLITE3 = "sqlite3"
    MCAP = "mcap"
    UNKNOWN = "unknown"


class InputKind(StrEnum):
    """What the user pointed at."""

    BAG_DIRECTORY = "bag_directory"  # directory with metadata.yaml
    MCAP_FILE = "mcap_file"  # standalone .mcap
    SQLITE_FILE = "sqlite_file"  # standalone rosbag2 .db3


class Severity(StrEnum):
    """Severity of a validation observation."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class SchemaSource(StrEnum):
    """Where the definition used to decode a topic's type comes from."""

    EMBEDDED = "embedded"  # definition stored in the bag
    USER = "user"  # user-supplied .msg/.idl
    PROFILE = "profile"  # built-in ROS distribution type store
    MISSING = "missing"  # type (or a dependency) is unknown
    SCHEMALESS = "schemaless"  # MCAP channel without schema: type name unknown


class DecodeStatus(StrEnum):
    """Result of trying to deserialize one message."""

    DECODED = "decoded"
    SCHEMA_MISSING = "schema_missing"
    UNSUPPORTED = "unsupported"  # e.g. non-CDR serialization
    DECODE_ERROR = "decode_error"


class HeaderStatus(StrEnum):
    """Result of extracting ``header.stamp`` from one message."""

    OK = "ok"
    ZERO = "zero_stamp"  # stamp is 0: header not filled in by the publisher
    NO_HEADER = "no_header"  # type has no std_msgs/Header field
    SCHEMA_MISSING = "schema_missing"
    DECODE_ERROR = "decode_error"


@dataclass(frozen=True)
class HeaderStamp:
    """A message's header time (sensor/publisher time), separate from its log time."""

    status: HeaderStatus
    stamp_ns: int | None = None
    frame_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class Issue:
    """A validation observation with evidence. Not every issue means the data is bad."""

    severity: Severity
    code: str
    message: str
    topic: str | None = None


@dataclass(frozen=True)
class DecodeCheck:
    """Outcome of decoding the first message of a topic."""

    status: DecodeStatus
    log_time_ns: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class TopicInfo:
    """Inventory entry for one topic (aggregated over its connections)."""

    name: str
    message_type: str
    message_count: int | None
    serialization_format: str | None
    offered_qos_profiles: tuple[str, ...] = ()
    connection_count: int = 1
    schema_source: SchemaSource = SchemaSource.MISSING
    definition_format: str | None = None  # "msg" | "idl" | None (as embedded in the bag)
    type_hash: str | None = None  # RIHS01 hash recorded in the bag, if any
    decode_check: DecodeCheck | None = None


@dataclass(frozen=True)
class StorageFile:
    """One storage file of a (possibly split) bag."""

    path: Path
    size_bytes: int | None
    message_count: int | None = None


@dataclass(frozen=True)
class TypeProfileInfo:
    """Which built-in type store was used and why."""

    name: str  # e.g. "jazzy"
    source: str  # "user" | "bag_metadata" | "default"


@dataclass(frozen=True)
class BagSummary:
    """Result of inspecting a bag. Times are bag/log times, not header times."""

    input_path: Path
    display_name: str
    input_kind: InputKind
    storage_format: StorageFormat
    metadata_version: int | None
    ros_distro: str | None
    start_time_ns: int | None  # log time of the first message
    end_time_ns: int | None  # log time of the last message
    duration_ns: int | None  # end - start (same convention as metadata.yaml)
    message_count: int | None
    topics: tuple[TopicInfo, ...]
    files: tuple[StorageFile, ...]
    type_profile: TypeProfileInfo
    user_definition_types: tuple[str, ...] = ()
    compression_format: str | None = None
    compression_mode: str | None = None
    issues: tuple[Issue, ...] = ()

    @property
    def total_size_bytes(self) -> int | None:
        """Sum of storage file sizes, or ``None`` if any size is unknown."""
        sizes = [f.size_bytes for f in self.files]
        return None if any(s is None for s in sizes) else sum(s for s in sizes if s is not None)

    def topic(self, name: str) -> TopicInfo | None:
        """Look up a topic by name."""
        return next((t for t in self.topics if t.name == name), None)


@dataclass(frozen=True)
class MessageRecord:
    """One raw message as stored in the bag."""

    topic: str
    message_type: str
    log_time_ns: int
    publish_time_ns: int | None
    sequence_number: int | None
    raw_data: bytes = field(repr=False)


@dataclass(frozen=True)
class DecodedRecord:
    """A message plus its decoding outcome. ``decoded`` is ``None`` unless status is DECODED."""

    record: MessageRecord
    decoded: object | None
    decode_status: DecodeStatus
    decode_error: str | None = None


def to_jsonable(obj: Any) -> Any:
    """Convert models (dataclasses, enums, paths, tuples) to JSON-compatible values.

    Integers stay integers, so nanosecond timestamps keep full precision.
    """
    if is_dataclass(obj) and not isinstance(obj, type):
        return {
            f.name: to_jsonable(getattr(obj, f.name))
            for f in fields(obj)
            if f.name != "raw_data" and f.metadata.get("json", True)
        }
    if isinstance(obj, StrEnum):
        return obj.value
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    return obj
