"""Reader contract that every bag backend implements."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from bagintel.core.models import (
    BagSummary,
    DecodeCheck,
    DecodedRecord,
    HeaderStamp,
    MessageRecord,
)


class BagReader(Protocol):
    """A read-only view of one logical bag.

    Implementations must stream messages (never materialise the bag), never modify
    the source, and convert parser exceptions into ``BagIntelError`` subclasses.
    """

    def inspect(self) -> BagSummary:
        """Metadata, topic inventory and validation issues, without reading messages."""
        ...

    def iter_records(
        self,
        topics: set[str] | None = None,
        start_ns: int | None = None,
        end_ns: int | None = None,
    ) -> Iterator[MessageRecord]:
        """Stream raw messages in log-time order, optionally filtered by topic/time.

        ``start_ns`` is inclusive and ``end_ns`` exclusive (bag/log time).
        """
        ...

    def decode(self, record: MessageRecord) -> DecodedRecord:
        """Deserialize one record; failures are reported in the result, not raised."""
        ...

    def header_stamp(self, record: MessageRecord) -> HeaderStamp:
        """Extract ``header.stamp`` (and ``frame_id``); failures are in the status."""
        ...

    def field_primitives(self, message_type: str) -> dict[str, str]:
        """Index-free field path -> ROS primitive type, ``[]`` appended for arrays.

        E.g. ``{"header.stamp.sec": "int32", "ranges": "float32[]"}``. Nested messages are
        expanded (also inside sequences: ``"transforms.child_frame_id": "string"``).
        Empty if the type is unknown.
        """
        ...

    def check_decoding(self) -> dict[str, DecodeCheck]:
        """Decode the first message of every non-empty topic."""
        ...

    def close(self) -> None:
        """Release file handles. Safe to call twice."""
        ...
