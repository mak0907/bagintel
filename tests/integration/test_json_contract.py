"""The JSON documents are a public contract (``schema_version``): their shape must not
change by accident.

A shape keeps keys and value types, not values. Fields may be added; removing or
renaming a field, or changing its type, needs a new ``JSON_SCHEMA_VERSION`` and a
regenerated golden file (``BAGINTEL_UPDATE_GOLDEN=1``). See docs/api.md.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from golden import load_or_update

from bagintel import api

# Objects whose keys are data (frame names, joint names, status values...), not field
# names: their shape is one entry, "<key>", holding the merged shape of the values.
MAP_FIELDS = {
    "decode_counts", "frame_ids", "child_frame_ids", "nonfinite_values",
    "header_status_counts", "joints", "length_mismatch", "variants",
    "children_with_multiple_parents", "excluded_stamps", "missing_values",
    "skipped_messages", "issue_counts", "left_out", "plots",
}


def shape(value: Any, key: str | None = None) -> Any:
    """Keys and JSON types of a document; list items are merged into one shape."""
    if isinstance(value, dict) and key in MAP_FIELDS:
        merged: Any = None
        for v in value.values():
            merged = _merge(merged, shape(v))
        return {"<key>": merged} if value else {}
    if isinstance(value, dict):
        return {k: shape(v, k) for k, v in value.items()}
    if isinstance(value, list):
        merged = None
        for item in value:
            merged = _merge(merged, shape(item, key))
        return [merged] if value else []
    return _type(value)


def _type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    raise TypeError(f"not a JSON value: {value!r}")


def _merge(a: Any, b: Any) -> Any:
    if a is None:
        return b
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: _merge(a.get(k), b.get(k)) if k in a and k in b else a.get(k, b.get(k))
                for k in {**a, **b}}
    if isinstance(a, list) and isinstance(b, list):
        return [_merge(a[0] if a else None, b[0] if b else None)] if a or b else []
    if a == b:
        return a
    kinds = set(a.split("|")) if isinstance(a, str) else {"object" if isinstance(a, dict)
                                                          else "array"}
    kinds |= set(b.split("|")) if isinstance(b, str) else {"object" if isinstance(b, dict)
                                                           else "array"}
    return "|".join(sorted(kinds))


def breaking_changes(old: Any, new: Any, path: str = "$") -> list[str]:
    """What a reader of ``old`` would miss in ``new`` (added fields are fine)."""
    if isinstance(old, dict):
        if not isinstance(new, dict):
            return [f"{path}: object became {new!r}"]
        out = []
        if "<key>" in new and "<key>" not in old:
            return [f"{path}: object became a map"] if old else []
        for k, v in old.items():
            if k not in new:
                out.append(f"{path}.{k}: removed")
            else:
                out += breaking_changes(v, new[k], f"{path}.{k}")
        return out
    if isinstance(old, list):
        if not isinstance(new, list):
            return [f"{path}: array became {new!r}"]
        if old and new:
            return breaking_changes(old[0], new[0], f"{path}[]")
        return []
    if not isinstance(new, str):
        return [f"{path}: {old} became {'object' if isinstance(new, dict) else 'array'}"]
    if not set(new.split("|")) <= set(old.split("|")):
        return [f"{path}: type {old} became {new}"]
    return []


def _documents(fx: Path, tmp: Path) -> dict[str, dict]:
    bag = fx / "jazzy_mcap"
    summary = api.inspect_bag(bag, check_decode=True)
    out = tmp / "odom.csv"
    exports = api.export_topics(
        bag, [api.ExportSpec("/odom", out, "csv", ("header.stamp", "pose.pose.position.x"))])
    return {
        "summary": api.summary_to_json(summary),
        "topics": api.topics_to_json(summary),
        "rates": api.rates_to_json(api.analyze_rates(fx / "timing_mcap")),
        "analysis": api.analysis_to_json(api.analyze_bag(fx / "sensors_mcap")),
        "sync": api.sync_to_json(api.analyze_sync(fx / "sync_mcap", reference="/ref",
                                                  targets=["/tgt_a"])),
        "report": api.report_to_json(api.build_report(bag)),
        "export": api.export_to_json(exports, {"/opaque": "no definition"}),
        "profiles": api.profiles_to_json(api.available_profiles(), api.DEFAULT_PROFILE),
    }


@pytest.fixture(scope="module")
def documents(fx: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    return _documents(fx, tmp_path_factory.mktemp("json_contract"))


@pytest.mark.parametrize("kind", ["summary", "topics", "rates", "analysis", "sync", "report",
                                  "export", "profiles"])
def test_json_shape_has_no_breaking_change(documents: dict[str, dict], kind: str) -> None:
    doc = documents[kind]
    json.dumps(doc, allow_nan=False)  # strict JSON, as the CLI writes it
    if kind != "profiles":
        assert doc["schema_version"] == api.JSON_SCHEMA_VERSION
    current = shape(doc)
    golden = load_or_update(f"json_{kind}.json", current)
    assert breaking_changes(golden, current) == []


def test_breaking_change_detection() -> None:
    old = {"a": "number", "b": [{"c": "string"}], "d": "number|null"}
    assert breaking_changes(old, {**old, "new": "bool"}) == []
    assert breaking_changes(old, {**old, "d": "number"}) == []
    assert breaking_changes(old, {"b": [{"c": "string"}], "d": "null"}) == ["$.a: removed"]
    assert breaking_changes(old, {**old, "a": "string"}) == ["$.a: type number became string"]
    assert breaking_changes(old, {**old, "b": [{}]}) == ["$.b[].c: removed"]
