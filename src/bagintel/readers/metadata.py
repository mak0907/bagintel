"""Parse rosbag2 ``metadata.yaml`` (versions 1-9) without ROS."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from bagintel.core.errors import InvalidInputError

METADATA_FILE = "metadata.yaml"


@dataclass(frozen=True)
class MetadataTopic:
    """Topic entry from ``topics_with_message_count``."""

    name: str
    message_type: str
    serialization_format: str | None
    message_count: int | None
    type_hash: str | None


@dataclass(frozen=True)
class MetadataFile:
    """Per-file entry from ``files`` (metadata v5+)."""

    path: str
    starting_time_ns: int | None
    duration_ns: int | None
    message_count: int | None


@dataclass(frozen=True)
class BagMetadata:
    """The parts of ``metadata.yaml`` the application uses."""

    version: int | None
    storage_identifier: str | None
    relative_file_paths: tuple[str, ...]
    starting_time_ns: int | None
    duration_ns: int | None
    message_count: int | None
    topics: tuple[MetadataTopic, ...]
    files: tuple[MetadataFile, ...]
    compression_format: str | None
    compression_mode: str | None
    ros_distro: str | None


def _int(value: Any) -> int | None:
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def _ns(node: Any, key: str) -> int | None:
    return _int(node.get(key)) if isinstance(node, dict) else None


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_metadata(path: Path) -> BagMetadata:
    """Read and validate ``metadata.yaml``.

    Args:
        path: Path to the ``metadata.yaml`` file.

    Raises:
        InvalidInputError: If the file is unreadable, not YAML or not rosbag2 metadata.
    """
    try:
        data = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise InvalidInputError(f"Cannot read {path}: {exc}") from exc
    except YAMLError as exc:
        raise InvalidInputError(f"{path} is not valid YAML: {exc}") from exc

    info = data.get("rosbag2_bagfile_information") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        raise InvalidInputError(
            f"{path} has no 'rosbag2_bagfile_information' section; it is not rosbag2 metadata."
        )

    topics = []
    for entry in info.get("topics_with_message_count") or []:
        meta = entry.get("topic_metadata") if isinstance(entry, dict) else None
        if not isinstance(meta, dict) or "name" not in meta:
            continue
        topics.append(
            MetadataTopic(
                name=str(meta["name"]),
                message_type=str(meta.get("type", "")),
                serialization_format=_str(meta.get("serialization_format")),
                message_count=_int(entry.get("message_count")),
                type_hash=_str(meta.get("type_description_hash")),
            )
        )

    files = []
    for entry in info.get("files") or []:
        if isinstance(entry, dict) and "path" in entry:
            files.append(
                MetadataFile(
                    path=str(entry["path"]),
                    starting_time_ns=_ns(entry.get("starting_time"), "nanoseconds_since_epoch"),
                    duration_ns=_ns(entry.get("duration"), "nanoseconds"),
                    message_count=_int(entry.get("message_count")),
                )
            )

    return BagMetadata(
        version=_int(info.get("version")),
        storage_identifier=_str(info.get("storage_identifier")),
        relative_file_paths=tuple(str(p) for p in info.get("relative_file_paths") or []),
        starting_time_ns=_ns(info.get("starting_time"), "nanoseconds_since_epoch"),
        duration_ns=_ns(info.get("duration"), "nanoseconds"),
        message_count=_int(info.get("message_count")),
        topics=tuple(topics),
        files=tuple(files),
        compression_format=_str(info.get("compression_format")),
        compression_mode=_str(info.get("compression_mode")),
        ros_distro=_str(info.get("ros_distro")),
    )
