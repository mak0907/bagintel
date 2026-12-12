"""Application exceptions. Parser errors are converted to these at the adapter boundary."""

from __future__ import annotations


class BagIntelError(Exception):
    """Base class for expected, user-actionable failures.

    Attributes:
        code: Stable, machine-readable error class name for programs and agents
            (part of the public API: never renamed within a major version).
        exit_code: Process exit code the CLI uses for this failure class.
        hint: Optional suggestion for how the user can resolve the problem.
    """

    code: str = "error"
    exit_code: int = 1

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class InvalidInputError(BagIntelError):
    """The input path or an option value is wrong (missing file, bad layout, unknown topic)."""

    code = "invalid_input"
    exit_code = 3


class UnsupportedFormatError(InvalidInputError):
    """The input exists but is not a supported ROS 2 bag format."""

    code = "unsupported_format"


class SchemaDefinitionError(InvalidInputError):
    """User-supplied message definitions could not be loaded."""

    code = "schema_definition"


class BagReadError(BagIntelError):
    """The bag was recognised but could not be read (corrupt, truncated, parser failure)."""

    code = "bag_unreadable"
    exit_code = 4
