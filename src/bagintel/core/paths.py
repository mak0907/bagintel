"""Safe path helpers."""

from __future__ import annotations

from pathlib import Path

from bagintel.core.errors import InvalidInputError


def safe_join(base: Path, relative: str) -> Path:
    """Resolve ``relative`` inside ``base`` and refuse anything that escapes it.

    Args:
        base: Directory that must contain the result.
        relative: Path taken from untrusted input such as ``metadata.yaml``.

    Raises:
        InvalidInputError: If the path is absolute or resolves outside ``base``.
    """
    base = base.resolve()
    if Path(relative).is_absolute():
        raise InvalidInputError(f"Storage path {relative!r} in bag metadata is absolute.")
    candidate = (base / relative).resolve()
    if not candidate.is_relative_to(base):
        raise InvalidInputError(
            f"Storage path {relative!r} in bag metadata points outside the bag directory {base}."
        )
    return candidate
