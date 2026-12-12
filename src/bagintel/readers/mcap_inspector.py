"""Low-level MCAP diagnostics with the ``mcap`` library.

Used to explain why a file failed to open (e.g. truncation), not to decode messages.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from bagintel.readers.detector import MCAP_MAGIC


@dataclass(frozen=True)
class McapDiagnosis:
    """What can be learned about an MCAP file without the full reader."""

    path: Path
    size_bytes: int
    header_magic_ok: bool
    footer_magic_ok: bool
    profile: str | None
    library: str | None
    readable_messages: int  # complete Message records reachable by streaming from the start
    stream_error: str | None

    def explain(self) -> str:
        """One-sentence human explanation."""
        if not self.header_magic_ok:
            return f"{self.path.name} does not start with the MCAP magic bytes."
        if not self.footer_magic_ok:
            return (
                f"{self.path.name} has no MCAP footer: it was truncated or is still being "
                f"written. {self.readable_messages} complete message(s) are reachable by "
                "streaming from the start."
            )
        if self.stream_error:
            return f"{self.path.name} is damaged: {self.stream_error}"
        return f"{self.path.name} has a valid MCAP structure."


def diagnose(path: Path) -> McapDiagnosis:
    """Inspect an MCAP file's framing and count the messages that can be streamed."""
    from mcap.records import Header, Message
    from mcap.stream_reader import StreamReader

    size = path.stat().st_size
    with path.open("rb") as f:
        head_ok = f.read(len(MCAP_MAGIC)) == MCAP_MAGIC
        f.seek(max(0, size - len(MCAP_MAGIC)))
        foot_ok = size >= 2 * len(MCAP_MAGIC) and f.read() == MCAP_MAGIC
    profile = library = None
    count = 0
    error: str | None = None
    if head_ok:
        with path.open("rb") as f:
            try:
                for rec in StreamReader(f, skip_magic=False, emit_chunks=False).records:
                    if isinstance(rec, Header):
                        profile, library = rec.profile, rec.library
                    elif isinstance(rec, Message):
                        count += 1
            except Exception as exc:  # noqa: BLE001 - diagnosis must report, not raise
                error = f"{type(exc).__name__}: {exc}".rstrip(": ")
    return McapDiagnosis(path, size, head_ok, foot_ok, profile, library, count, error)
