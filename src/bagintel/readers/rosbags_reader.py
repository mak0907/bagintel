"""Primary bag reader: an adapter over ``rosbags.rosbag2.Reader``.

This is the only module that touches rosbags reader objects. It turns them into
the models in ``core.models`` and turns parser exceptions into application errors.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Self

from bagintel.core.cancel import check_cancelled
from bagintel.core.errors import BagIntelError, BagReadError, InvalidInputError
from bagintel.core.logging import get_logger
from bagintel.core.models import (
    BagSummary,
    DecodeCheck,
    DecodedRecord,
    DecodeStatus,
    HeaderStamp,
    HeaderStatus,
    InputKind,
    Issue,
    MessageRecord,
    SchemaSource,
    Severity,
    StorageFile,
    StorageFormat,
    TopicInfo,
    TypeProfileInfo,
)
from bagintel.readers.detector import DetectedInput
from bagintel.schemas.custom_definitions import UserDefinitions
from bagintel.schemas.registry import BuiltTypes, build_typestore

log = get_logger("reader")

_RIHS = "RIHS01_"
_HEADER = "std_msgs/msg/Header"
_TIME = "builtin_interfaces/msg/Time"
_NS = 1_000_000_000
# CDR encapsulation ids (first two bytes): plain CDR big/little endian.
_CDR_ENDIAN = {b"\x00\x00": ">", b"\x00\x01": "<"}


def _format_qos(qos: Any) -> str:
    """Compact text for one rosbags ``Qos`` (or legacy string) profile."""
    if isinstance(qos, str):
        return qos.strip()
    parts = []
    for attr in ("reliability", "durability", "history"):
        value = getattr(qos, attr, None)
        text = getattr(value, "name", str(value)).lower() if value is not None else ""
        if text and text not in ("unknown", "system_default"):
            parts.append(text)
    depth = getattr(qos, "depth", None)
    if depth:
        parts.append(f"depth={depth}")
    return "/".join(parts)


_KNOWN_MCAP_SCHEMA_ENCODINGS = frozenset({"ros2msg", "ros2idl", "omgidl", ""})
_unknown_schema_encodings: list[tuple[str, str]] = []


def _tolerate_unknown_mcap_schema_encodings() -> None:
    """Make rosbags treat an MCAP schema with an unrecognized encoding as "no definition".

    rosbags 0.11 raises ``KeyError`` for any schema encoding other than ros2msg, ros2idl,
    omgidl or "", which aborts opening the whole bag. The ROS 2 recorder writes the encoding
    "unknown" for service/action event types whose description it does not have. Those
    topics are then handled like any other missing schema (profile or --msg-defs) and the
    encodings are reported as issues.
    """
    from rosbags.rosbag2 import storage_mcap

    if getattr(storage_mcap, "_bagintel_tolerant", False):
        return
    original = storage_mcap.get_msgdef

    def get_msgdef(schema: Any) -> Any:
        if schema is not None and schema.encoding not in _KNOWN_MCAP_SCHEMA_ENCODINGS:
            _unknown_schema_encodings.append((schema.name, schema.encoding))
            return storage_mcap.MessageDefinition(storage_mcap.MessageDefinitionFormat.NONE, "")
        return original(schema)

    storage_mcap.get_msgdef = get_msgdef
    storage_mcap._bagintel_tolerant = True


def _open_rosbags_reader(detected: DetectedInput) -> Any:
    """Create a rosbags reader that uses the detected storage, not the file extension."""
    from rosbags.rosbag2 import Reader

    _tolerate_unknown_mcap_schema_encodings()

    if detected.kind is InputKind.BAG_DIRECTORY:
        return Reader(detected.path)
    key = ".mcap" if detected.storage_format is StorageFormat.MCAP else ".db3"
    storage_cls = Reader.STORAGE_PLUGINS[key]

    class _ContentDetectedReader(Reader):  # type: ignore[misc, valid-type]
        STORAGE_PLUGINS = {detected.path.suffix: storage_cls}  # noqa: RUF012

    return _ContentDetectedReader(detected.path)


class RosbagsReader:
    """Read-only, streaming access to one ROS 2 bag through rosbags.

    Use as a context manager, or call :meth:`close`.
    """

    def __init__(
        self,
        detected: DetectedInput,
        profile: TypeProfileInfo,
        user_definitions: UserDefinitions | None = None,
    ) -> None:
        self.detected = detected
        self.profile = profile
        self.user_definitions = user_definitions
        self._reader: Any = None
        _unknown_schema_encodings.clear()
        try:
            self._reader = _open_rosbags_reader(detected)
            self._reader.open()
        except Exception as exc:
            self._reader = None
            raise self._open_error(exc) from exc
        self._schema_issues = [
            Issue(Severity.WARNING, "unsupported_schema_encoding",
                  f"MCAP schema for {name} has encoding {enc!r}, which is not a ROS message "
                  "definition format; its embedded definition is ignored.")
            for name, enc in dict.fromkeys(_unknown_schema_encodings)]
        _unknown_schema_encodings.clear()
        self._connections = list(self._reader.connections)
        self._types: BuiltTypes = build_typestore(
            self._connections, profile, user_definitions
        )
        self._header_modes: dict[str, tuple[str, str | None]] = {}
        self._topic_format: dict[str, str | None] = {}
        for c in self._connections:
            fmt = getattr(c.ext, "serialization_format", None)
            self._topic_format.setdefault(c.topic, fmt)
        log.info("opened bag", extra={"ctx": {"input_path": detected.path,
                                               "connections": len(self._connections)}})

    def _open_error(self, exc: Exception) -> BagReadError:
        hint = None
        if self.detected.storage_format is StorageFormat.MCAP:
            from bagintel.readers.mcap_inspector import diagnose

            try:
                hint = " ".join(diagnose(f).explain() for f in self.detected.storage_files)
            except OSError:
                hint = None
        if "Serialization format" in str(exc):
            hint = ("bagintel reads CDR-serialized bags (the ROS 2 default). This bag uses "
                    "another serialization format.")
        return BagReadError(
            f"Cannot read bag {self.detected.path}: {type(exc).__name__}: {exc}", hint=hint
        )

    # -- context management -------------------------------------------------------------
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying reader. Safe to call more than once."""
        if self._reader is not None:
            reader, self._reader = self._reader, None
            reader.close()

    def _require_open(self) -> Any:
        if self._reader is None:
            raise BagReadError("Reader is closed.")
        return self._reader

    # -- inventory ------------------------------------------------------------------------
    @property
    def topic_names(self) -> tuple[str, ...]:
        return tuple(sorted({c.topic for c in self._connections}))

    def inspect(self) -> BagSummary:
        """Build the bag summary from metadata and connection information."""
        reader = self._require_open()
        meta = self.detected.metadata
        issues: list[Issue] = [*self.detected.issues, *self._schema_issues,
                               *self._types.issues]
        meta_topics = {t.name: t for t in meta.topics} if meta else {}

        by_topic: dict[str, list[Any]] = {}
        for c in self._connections:
            by_topic.setdefault(c.topic, []).append(c)

        topics = []
        for name in sorted(by_topic):
            conns = by_topic[name]
            types = sorted({c.msgtype for c in conns})
            if len(types) > 1:
                issues.append(Issue(Severity.WARNING, "multiple_types_on_topic",
                                    f"Topic carries several types: {', '.join(types)}.", name))
            msgtype = types[0]
            res = self._types.resolutions[msgtype]
            count = sum(c.msgcount for c in conns)
            recorded_hash = next((c.digest for c in conns if c.digest), None)
            if not recorded_hash and name in meta_topics:
                recorded_hash = meta_topics[name].type_hash
            fmt = conns[0].msgdef.format.name.lower()
            topics.append(TopicInfo(
                name=name,
                message_type=" | ".join(types),
                message_count=count,
                serialization_format=self._topic_format.get(name),
                offered_qos_profiles=tuple(
                    q for c in conns for q in map(_format_qos, c.ext.offered_qos_profiles or ())
                    if q
                ),
                connection_count=len(conns),
                schema_source=res.source,
                definition_format=None if fmt == "none" else fmt,
                type_hash=recorded_hash,
            ))
            issues.extend(self._topic_issues(name, msgtype, count, recorded_hash, meta_topics))

        files = []
        per_file = {Path(f.path).name: f.message_count for f in meta.files} if meta else {}
        for p in self.detected.storage_files:
            try:
                size = p.stat().st_size
            except OSError:
                size = None
            files.append(StorageFile(p, size, per_file.get(p.name)))

        total = reader.message_count
        start = end = duration = None
        if total:
            start, end = reader.start_time, reader.end_time - 1  # rosbags end is exclusive
            duration = end - start
            if meta and meta.duration_ns is not None and meta.duration_ns != duration:
                issues.append(Issue(
                    Severity.INFO, "metadata_duration_differs",
                    f"metadata.yaml duration is {meta.duration_ns} ns; first-to-last message "
                    f"log time is {duration} ns.",
                ))
        if meta and meta.message_count is not None and meta.message_count != total:
            issues.append(Issue(
                Severity.WARNING, "metadata_count_mismatch",
                f"metadata.yaml reports {meta.message_count} messages; storage reports {total}.",
            ))

        p = self.detected.path
        return BagSummary(
            input_path=p,
            display_name=p.name if p.is_dir() else p.stem,
            input_kind=self.detected.kind,
            storage_format=self.detected.storage_format,
            metadata_version=meta.version if meta else None,
            ros_distro=(meta.ros_distro if meta else None) or getattr(reader, "ros_distro", None),
            start_time_ns=start,
            end_time_ns=end,
            duration_ns=duration,
            message_count=total,
            topics=tuple(topics),
            files=tuple(files),
            type_profile=self.profile,
            user_definition_types=(
                self.user_definitions.type_names if self.user_definitions else ()
            ),
            compression_format=meta.compression_format if meta else None,
            compression_mode=meta.compression_mode if meta else None,
            issues=tuple(issues),
        )

    def _topic_issues(
        self, topic: str, msgtype: str, count: int, recorded_hash: str | None,
        meta_topics: dict[str, Any],
    ) -> list[Issue]:
        res = self._types.resolutions[msgtype]
        out: list[Issue] = []
        if count == 0:
            out.append(Issue(Severity.WARNING, "empty_topic", "Topic has no messages.", topic))
        if res.source is SchemaSource.SCHEMALESS:
            out.append(Issue(
                Severity.WARNING, "schemaless_channel",
                "MCAP channel has no schema, so its message type is unknown; raw bytes, counts "
                "and timestamps are still available.", topic,
            ))
        elif res.source is SchemaSource.MISSING:
            dep = res.missing_dependency
            what = msgtype if dep == msgtype else f"{msgtype} (missing dependency {dep})"
            out.append(Issue(
                Severity.WARNING, "schema_missing",
                f"No definition for {what}; messages cannot be decoded. Counts, timestamps "
                "and raw bytes are still available. Supply the .msg/.idl files with "
                "--msg-defs, or choose another --ros-profile.", topic,
            ))
        elif (recorded_hash and recorded_hash.startswith(_RIHS) and res.computed_hash
              and res.computed_hash != recorded_hash):
            origin = {
                SchemaSource.PROFILE: f"Built-in '{self.profile.name}' definition",
                SchemaSource.USER: "User-supplied definition",
                SchemaSource.EMBEDDED: "Embedded definition",
            }[res.source]
            out.append(Issue(
                Severity.WARNING, "type_hash_mismatch",
                f"{origin} of {msgtype} does not match the type hash recorded in the bag; "
                "decoded values may be wrong. Supply the exact definition with --msg-defs.",
                topic,
            ))
        meta = meta_topics.get(topic)
        if meta and meta.message_count is not None and meta.message_count != count:
            out.append(Issue(
                Severity.WARNING, "metadata_count_mismatch",
                f"metadata.yaml reports {meta.message_count} messages; storage reports {count}.",
                topic,
            ))
        return out

    # -- streaming ------------------------------------------------------------------------
    def iter_records(
        self,
        topics: set[str] | None = None,
        start_ns: int | None = None,
        end_ns: int | None = None,
    ) -> Iterator[MessageRecord]:
        """Stream raw messages in log-time order. See :class:`BagReader`.

        Raises:
            InvalidInputError: If a requested topic is not in the bag.
            BagReadError: If the storage fails mid-stream.
        """
        reader = self._require_open()
        conns: list[Any] = []
        if topics is not None:
            unknown = sorted(set(topics) - set(self.topic_names))
            if unknown:
                raise InvalidInputError(
                    f"Topic(s) not in bag: {', '.join(unknown)}.",
                    hint=f"Available topics: {', '.join(self.topic_names)}",
                )
            conns = [c for c in self._connections if c.topic in topics]
            if not conns:
                return
        n = 0
        last_t: int | None = None
        try:
            check_cancelled()
            for conn, t_ns, raw in reader.messages(connections=conns, start=start_ns, stop=end_ns):
                n += 1
                if n & 255 == 0:
                    check_cancelled()
                last_t = t_ns
                yield MessageRecord(
                    topic=conn.topic,
                    message_type=conn.msgtype,
                    log_time_ns=t_ns,
                    publish_time_ns=None,  # not exposed by rosbags
                    sequence_number=None,  # not exposed by rosbags
                    raw_data=raw if isinstance(raw, bytes) else bytes(raw),
                )
        except (GeneratorExit, BagIntelError):  # incl. OperationCancelled
            raise
        except Exception as exc:
            raise BagReadError(
                f"Reading stopped after {n} message(s) (last log time {last_t}): "
                f"{type(exc).__name__}: {exc}"
            ) from exc

    def decode(self, record: MessageRecord) -> DecodedRecord:
        """Deserialize one record. Never raises for bad data; see ``decode_status``."""
        res = self._types.resolutions.get(record.message_type)
        if res is None or res.source in (SchemaSource.MISSING, SchemaSource.SCHEMALESS):
            why = "MCAP channel has no schema" if res and res.source is SchemaSource.SCHEMALESS \
                else f"no definition for {res.missing_dependency if res else record.message_type}"
            return DecodedRecord(record, None, DecodeStatus.SCHEMA_MISSING, why)
        fmt = self._topic_format.get(record.topic)
        if fmt and fmt != "cdr":
            return DecodedRecord(record, None, DecodeStatus.UNSUPPORTED,
                                 f"serialization format {fmt!r} is not supported")
        try:
            msg = self._types.typestore.deserialize_cdr(record.raw_data, record.message_type)
        except KeyError as exc:
            return DecodedRecord(record, None, DecodeStatus.SCHEMA_MISSING,
                                 f"no definition for {exc.args[0]}")
        except Exception as exc:  # noqa: BLE001 - reported per message
            return DecodedRecord(record, None, DecodeStatus.DECODE_ERROR,
                                 f"{type(exc).__name__}: {exc}")
        return DecodedRecord(record, msg, DecodeStatus.DECODED)

    def field_primitives(self, message_type: str) -> dict[str, str]:
        """See :meth:`BagReader.field_primitives`."""
        defs = self._types.typestore.fielddefs
        out: dict[str, str] = {}

        def walk(msgtype: str, prefix: str, depth: int) -> None:
            entry = defs.get(msgtype)
            if entry is None or depth > 32:
                return
            for name, (node, args) in entry[1]:
                path = f"{prefix}{name}"
                is_array = False
                while node.name in ("ARRAY", "SEQUENCE"):  # element type
                    node, args = args[0]
                    is_array = True
                if node.name == "BASE":
                    out[path] = args[0] + ("[]" if is_array else "")
                elif node.name == "NAME":
                    walk(args, f"{path}.", depth + 1)

        walk(message_type, "", 0)
        return out

    # -- header time ----------------------------------------------------------------------
    def _standard_header(self) -> bool:
        """True if Header/Time in this type store have the standard ROS 2 layout."""
        defs = self._types.typestore.fielddefs
        try:
            hdr = [(n, d[0].name, d[1]) for n, d in defs[_HEADER][1]]
            tim = [(n, d[0].name, d[1]) for n, d in defs[_TIME][1]]
        except (KeyError, AttributeError, IndexError):
            return False
        return (hdr == [("stamp", "NAME", _TIME), ("frame_id", "BASE", ("string", 0))]
                and tim == [("sec", "BASE", ("int32", 0)), ("nanosec", "BASE", ("uint32", 0))])

    def _header_mode(self, msgtype: str) -> tuple[str, str | None]:
        """How to get the header of ``msgtype``: ("fast"|"decode"|"none"|"missing", field)."""
        if msgtype in self._header_modes:
            return self._header_modes[msgtype]
        res = self._types.resolutions.get(msgtype)
        fields = self._types.typestore.fielddefs.get(msgtype)
        if res is None or res.source in (SchemaSource.MISSING, SchemaSource.SCHEMALESS) \
                or fields is None:
            mode: tuple[str, str | None] = ("missing", None)
        else:
            header_fields = [n for n, d in fields[1] if d[0].name == "NAME" and d[1] == _HEADER]
            if not header_fields:
                mode = ("none", None)
            elif fields[1][0][0] == header_fields[0] and self._standard_header():
                mode = ("fast", header_fields[0])
            else:
                mode = ("decode", header_fields[0])
        self._header_modes[msgtype] = mode
        return mode

    def header_stamp(self, record: MessageRecord) -> HeaderStamp:
        """Extract ``header.stamp`` in integer ns plus ``frame_id``.

        When ``std_msgs/Header`` is the first field (almost every stamped ROS type), the
        stamp is read directly from the CDR bytes without decoding the whole message, so
        large payloads such as images cost nothing. Otherwise the message is decoded.
        """
        mode, field_name = self._header_mode(record.message_type)
        if mode == "missing":
            return HeaderStamp(HeaderStatus.SCHEMA_MISSING,
                               error=f"no definition for {record.message_type}")
        if mode == "none":
            return HeaderStamp(HeaderStatus.NO_HEADER)
        if mode == "fast" and self._topic_format.get(record.topic) in (None, "cdr"):
            raw = record.raw_data
            endian = _CDR_ENDIAN.get(raw[:2])
            if endian is not None:
                try:
                    sec, nsec, n = struct.unpack_from(f"{endian}iII", raw, 4)
                    frame = raw[16:16 + n - 1] if n else b""
                    if n and len(raw) < 16 + n:
                        raise struct.error("frame_id runs past end of message")
                except struct.error as exc:
                    return HeaderStamp(HeaderStatus.DECODE_ERROR, error=f"header: {exc}")
                return self._stamp(sec, nsec, frame.decode("utf-8", "replace"))
        d = self.decode(record)
        if d.decode_status is not DecodeStatus.DECODED:
            status = (HeaderStatus.SCHEMA_MISSING
                      if d.decode_status is DecodeStatus.SCHEMA_MISSING
                      else HeaderStatus.DECODE_ERROR)
            return HeaderStamp(status, error=d.decode_error)
        hdr = getattr(d.decoded, field_name or "header")
        return self._stamp(int(hdr.stamp.sec), int(hdr.stamp.nanosec), str(hdr.frame_id))

    @staticmethod
    def _stamp(sec: int, nsec: int, frame: str) -> HeaderStamp:
        if not 0 <= nsec < _NS:
            return HeaderStamp(HeaderStatus.DECODE_ERROR, frame_id=frame,
                               error=f"header.stamp.nanosec out of range: {nsec}")
        ns = sec * _NS + nsec
        return HeaderStamp(HeaderStatus.ZERO if ns == 0 else HeaderStatus.OK, ns, frame)

    def check_decoding(self) -> dict[str, DecodeCheck]:
        """Decode the first message of every non-empty topic, in a single pass.

        The pass stops as soon as every topic has been seen, so it is usually fast;
        a topic whose first message comes late makes it read further.
        """
        pending = {
            c.topic for c in self._connections if c.msgcount
        }
        results: dict[str, DecodeCheck] = {}
        if not pending:
            return results
        for rec in self.iter_records():
            if rec.topic not in pending:
                continue
            d = self.decode(rec)
            results[rec.topic] = DecodeCheck(d.decode_status, rec.log_time_ns, d.decode_error)
            pending.discard(rec.topic)
            if not pending:
                break
        return results
