"""Generic per-topic data quality: decode outcomes, frame IDs and non-finite values."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from bagintel.analysis.fields import NONFINITE_ALLOWED, count_nonfinite, header_of
from bagintel.core.models import DecodeStatus, Issue, Severity

MAX_FRAME_IDS = 20
# Types whose header.frame_id is conventionally empty (no spatial frame).
FRAME_OPTIONAL_TYPES = frozenset({
    "sensor_msgs/msg/JointState",
    "sensor_msgs/msg/BatteryState",
    "sensor_msgs/msg/Joy",
    "sensor_msgs/msg/TimeReference",
    "diagnostic_msgs/msg/DiagnosticArray",
})


@dataclass(frozen=True)
class TopicQuality:
    """Quality observations for one topic."""

    topic: str
    message_type: str
    messages: int
    decode_counts: dict[str, int]
    first_decode_error: str | None
    first_decode_error_log_ns: int | None
    has_header: bool | None  # None: nothing decoded
    frame_ids: dict[str, int]  # up to MAX_FRAME_IDS distinct values
    other_frame_id_messages: int  # messages whose frame_id did not fit in frame_ids
    empty_frame_id_messages: int
    nonfinite_values: dict[str, int]  # field path -> count of NaN/inf values
    nonfinite_messages: int


class QualityAccumulator:
    """Per-topic generic checks. Call :meth:`add` for every message of the topic."""

    def __init__(self, topic: str, message_type: str) -> None:
        self.topic = topic
        self.message_type = message_type
        self.messages = 0
        self.decode: Counter[str] = Counter()
        self.first_err: tuple[int, str] | None = None
        self.has_header: bool | None = None
        self.frames: Counter[str] = Counter()
        self.other_frames = 0
        self.empty_frames = 0
        self.nonfinite: Counter[str] = Counter()
        self.nonfinite_msgs = 0
        self._skip = NONFINITE_ALLOWED.get(message_type, frozenset())

    def add(self, log_ns: int, status: DecodeStatus, msg: Any, error: str | None) -> None:
        self.messages += 1
        self.decode[status.value] += 1
        if status is not DecodeStatus.DECODED:
            if self.first_err is None and error:
                self.first_err = (log_ns, error)
            return
        hdr = header_of(msg)
        self.has_header = hdr is not None
        if hdr is not None:
            frame = str(hdr.frame_id)
            if not frame:
                self.empty_frames += 1
            if frame in self.frames or len(self.frames) < MAX_FRAME_IDS:
                self.frames[frame] += 1
            else:
                self.other_frames += 1
        bad = count_nonfinite(msg, self._skip)
        if bad:
            self.nonfinite.update(bad)
            self.nonfinite_msgs += 1

    def finalize(self) -> tuple[TopicQuality, list[Issue]]:
        q = TopicQuality(
            topic=self.topic,
            message_type=self.message_type,
            messages=self.messages,
            decode_counts=dict(sorted(self.decode.items())),
            first_decode_error=self.first_err[1] if self.first_err else None,
            first_decode_error_log_ns=self.first_err[0] if self.first_err else None,
            has_header=self.has_header,
            frame_ids=dict(self.frames.most_common()),
            other_frame_id_messages=self.other_frames,
            empty_frame_id_messages=self.empty_frames,
            nonfinite_values=dict(sorted(self.nonfinite.items())),
            nonfinite_messages=self.nonfinite_msgs,
        )
        issues: list[Issue] = []
        t = self.topic
        failed = self.decode.get(DecodeStatus.DECODE_ERROR.value, 0)
        if failed:
            issues.append(Issue(Severity.WARNING, "decode_error",
                                f"{failed} of {self.messages} message(s) failed to decode; first "
                                f"at log time {q.first_decode_error_log_ns}: "
                                f"{q.first_decode_error}", t))
        unsupported = self.decode.get(DecodeStatus.UNSUPPORTED.value, 0)
        if unsupported:
            issues.append(Issue(Severity.WARNING, "decode_unsupported",
                                f"{unsupported} message(s) not decodable: {q.first_decode_error}",
                                t))
        if self.empty_frames:
            sev = Severity.INFO if self.message_type in FRAME_OPTIONAL_TYPES else Severity.WARNING
            issues.append(Issue(sev, "empty_frame_id",
                                f"{self.empty_frames} of {self.messages} message(s) have an empty "
                                "header.frame_id.", t))
        named = [f for f in self.frames if f]
        if len(named) > 1 or self.other_frames:
            shown = ", ".join(named[:5]) + (" ..." if len(named) > 5 else "")
            issues.append(Issue(Severity.INFO, "multiple_frame_ids",
                                f"{len(named) + (1 if self.other_frames else 0)}+ distinct "
                                f"frame_ids on one topic: {shown}.", t))
        if self.nonfinite:
            fields = ", ".join(f"{k} ({v})" for k, v in sorted(self.nonfinite.items())[:5])
            issues.append(Issue(Severity.WARNING, "non_finite_values",
                                f"NaN/inf values in {self.nonfinite_msgs} message(s): {fields}.",
                                t))
        return q, issues
