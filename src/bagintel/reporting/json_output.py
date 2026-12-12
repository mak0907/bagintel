"""JSON documents shared by every front end (CLI ``--json``, GUI, external tools).

``JSON_SCHEMA_VERSION`` is defined here and only here. Increase it when a field is
removed, renamed or changes meaning; adding a field does not need a new version.
"""

from __future__ import annotations

from typing import Any

from bagintel import __version__
from bagintel.core.models import BagSummary, to_jsonable
from bagintel.core.timefmt import iso_utc

JSON_SCHEMA_VERSION = 1


def summary_to_json(s: BagSummary) -> dict[str, Any]:
    """Bag summary (``inspect --json``)."""
    data = to_jsonable(s)
    data["start_time_iso"] = iso_utc(s.start_time_ns)
    data["end_time_iso"] = iso_utc(s.end_time_ns)
    data["total_size_bytes"] = s.total_size_bytes
    data["time_basis"] = "log_time"
    return {"schema_version": JSON_SCHEMA_VERSION, "tool_version": __version__, "bag": data}


def topics_to_json(s: BagSummary) -> dict[str, Any]:
    """Topic table and issues (``topics --json``), in the order of ``s.topics``."""
    return {"schema_version": JSON_SCHEMA_VERSION, "tool_version": __version__,
            "bag": str(s.input_path), "topics": to_jsonable(s.topics),
            "issues": to_jsonable(s.issues)}


def export_to_json(results: Any, left_out: dict[str, str] | None = None) -> dict[str, Any]:
    """Export results (``export --json``); ``left_out`` maps topic -> reason it was skipped."""
    return {"schema_version": JSON_SCHEMA_VERSION, "kind": "export",
            "exports": to_jsonable(results), "left_out": dict(left_out or {})}


def profiles_to_json(names: tuple[str, ...] | list[str], default: str) -> dict[str, Any]:
    """Built-in type profiles (``profiles --json``)."""
    return {"profiles": list(names), "default": default}
