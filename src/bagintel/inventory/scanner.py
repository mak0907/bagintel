"""Application services: open and inspect bags.

The CLI and the future GUI call these functions; they never use readers directly.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from bagintel.core.logging import get_logger
from bagintel.core.models import BagSummary, DecodeStatus, Issue, Severity
from bagintel.readers.base import BagReader
from bagintel.readers.detector import detect
from bagintel.readers.rosbags_reader import RosbagsReader
from bagintel.schemas.builtin_profiles import resolve_profile
from bagintel.schemas.custom_definitions import load_definitions

log = get_logger("inventory")


@contextmanager
def open_bag(
    path: Path | str,
    *,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
) -> Iterator[BagReader]:
    """Detect, validate and open a bag read-only.

    Args:
        path: Bag directory, ``.mcap`` file or rosbag2 ``.db3`` file.
        ros_profile: Built-in type profile (e.g. ``"foxy"``); default: the bag's distro
            if known, else ``jazzy``.
        msg_defs: Folder of user ``.msg``/``.idl`` definitions.

    Raises:
        BagIntelError: For invalid input, unsupported formats or unreadable bags.
    """
    detected = detect(path)
    distro = detected.metadata.ros_distro if detected.metadata else None
    profile = resolve_profile(ros_profile, distro)
    user = load_definitions(Path(msg_defs)) if msg_defs else None
    log.info("opening bag", extra={"ctx": {"input_path": detected.path,
                                            "storage": detected.storage_format,
                                            "profile": profile.name}})
    reader = RosbagsReader(detected, profile, user)
    try:
        yield reader
    finally:
        reader.close()


def inspect_bag(
    path: Path | str,
    *,
    ros_profile: str | None = None,
    msg_defs: Path | str | None = None,
    check_decode: bool = False,
) -> BagSummary:
    """Return the bag summary; with ``check_decode`` also decode each topic's first message.

    Decode failures are added as issues and never raise.
    """
    with open_bag(path, ros_profile=ros_profile, msg_defs=msg_defs) as reader:
        summary = reader.inspect()
        if not check_decode:
            return summary
        checks = reader.check_decoding()
    topics = tuple(dataclasses.replace(t, decode_check=checks.get(t.name)) for t in summary.topics)
    extra = [
        Issue(Severity.WARNING, "decode_failed",
              f"First message failed to decode ({c.status.value}): {c.error}", name)
        for name, c in sorted(checks.items())
        if c.status is not DecodeStatus.DECODED
        and not any(i.topic == name and i.code in ("schema_missing", "schemaless_channel")
                    for i in summary.issues)
    ]
    return dataclasses.replace(summary, topics=topics, issues=summary.issues + tuple(extra))
