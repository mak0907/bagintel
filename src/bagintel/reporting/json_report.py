"""Machine-readable report: every computed value, integers kept exact."""

from __future__ import annotations

from typing import Any

from bagintel.core.models import to_jsonable
from bagintel.reporting.json_output import JSON_SCHEMA_VERSION
from bagintel.reporting.report_models import merge_issues


def report_to_json(rep: Any, plot_files: dict[str, list[str]] | None = None) -> dict:
    issues = merge_issues(rep.analysis.issues, rep.rates.issues,
                          rep.sync.issues if rep.sync else ())
    return {
        "schema_version": JSON_SCHEMA_VERSION,
        "kind": "report",
        "tool_version": rep.tool_version,
        "generated_at": rep.generated_at,
        "elapsed_s": rep.elapsed_s,
        "config": to_jsonable(rep.config),
        "summary": to_jsonable(rep.summary),
        "rates": to_jsonable(rep.rates),
        "analysis": to_jsonable(rep.analysis),
        "sync": to_jsonable(rep.sync) if rep.sync else None,
        "issues": to_jsonable(issues),
        "plots": plot_files or {},
    }
