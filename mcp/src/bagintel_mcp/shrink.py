"""Keep results within a size budget, without hiding what was left out.

A model reads every character of a tool result, and clients cut or refuse very large
results (a bag with 60 topics gives ~100k characters of rates). ``fit`` works on the
JSON documents bagintel already produced; it computes nothing new.

* ``detail="full"``: the document unchanged.
* ``detail="summary"``: per topic, only the key numbers (see the projections below);
  every issue is kept, most severe first (at most ``MAX_ISSUES``).
* ``detail="auto"`` (default): full if it fits the budget, else the summary.

If a summary still does not fit, whole topics are left out: healthy ones first, so
topics with errors and warnings stay. Every reduced result carries an ``mcp_result``
object that says what was reduced, lists every omitted topic and says how to get the
rest (``topics=[...]`` with ``detail="full"``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

Detail = Literal["auto", "summary", "full"]
DEFAULT_BUDGET = 40_000  # characters, about 10k tokens
MAX_ISSUES = 100
SMALL_VALUE = 120  # sensor values longer than this (as JSON) are left out of summaries

_SEVERITY = {"error": 3, "warning": 2, "info": 1}

RATE_KEYS = ("count", "median_rate_hz", "mean_rate_hz", "std_period_ns", "max_period_ns",
             "p99_period_ns", "gap_count", "duplicate_count", "backward_count")
TOPIC_KEYS = ("name", "message_type", "message_count", "schema_source", "decode_check")


def size(doc: Any) -> int:
    return len(json.dumps(doc, separators=(",", ":")))


# ---- per-kind summaries: each takes one list item and returns a smaller copy -------

def _rates_topic(t: dict) -> dict:
    out = {k: t[k] for k in ("topic", "message_type", "message_count") if k in t}
    for src in ("log_time", "header_time"):
        if t.get(src) is not None:
            out[src] = {k: t[src][k] for k in RATE_KEYS if k in t[src]}
    for k in ("header_status_counts", "header_error_example"):
        if t.get(k):
            out[k] = t[k]
    return out


def _bag_topic(t: dict) -> dict:
    return {k: t[k] for k in TOPIC_KEYS if k in t}


def _small_values(item: dict) -> dict:
    """Keep short values; name the long ones (per-axis statistics, joint tables...)."""
    out = {k: v for k, v in item.items() if size(v) <= SMALL_VALUE}
    left_out = [k for k in item if k not in out]
    if left_out:
        out["omitted_fields"] = left_out
    return out


def _quality(q: dict) -> dict:
    """Identity and decode counts always; other fields only when they say something."""
    always = ("topic", "message_type", "messages", "decode_counts", "frame_ids")
    return {k: v for k, v in q.items() if k in always or v not in (None, 0, False, [], {})}


def _sensor(item: dict) -> dict:
    return _small_values({k: v for k, v in item.items() if v not in (None, [], {})})


def _sync_pair(p: dict) -> dict:
    return {k: v for k, v in p.items() if k != "histogram"}


# kind -> [(dotted path of a topic list, key naming the topic, summary of one item)]
TopicLists = list[tuple[str, str, Callable[[dict], dict] | None]]
LISTS: dict[str, TopicLists] = {
    "rates": [("topics", "topic", _rates_topic)],
    "analysis": [("quality", "topic", _quality), ("sensors", "topic", _sensor)],
    "sync": [("pairs", "target", _sync_pair), ("sources", "topic", None)],
    "summary": [("bag.topics", "name", _bag_topic)],
    "topics": [("topics", "name", _bag_topic)],
}
SUMMARIZED = {
    "rates": "per topic and time source: count, median/mean rate, std (jitter), max and "
             "p99 period, gap, duplicate and backward counts",
    "analysis": "per topic, fields that are zero, false, empty or null are left out "
                "(no NaN/inf, no empty frame IDs...); sensor values longer than a line "
                "(per-axis statistics, joint tables) are named in each sensor's "
                "omitted_fields",
    "sync": "offset histograms left out",
    "summary": "per topic: name, type, count, schema source, decode check",
    "topics": "per topic: name, type, count, schema source, decode check",
}
ISSUE_PATHS = {"summary": "bag.issues"}


def _get(doc: dict, path: str) -> Any:
    for part in path.split("."):
        doc = doc.get(part) if isinstance(doc, dict) else None
    return doc


def _set(doc: dict, path: str, value: Any) -> None:
    *parents, last = path.split(".")
    for part in parents:
        doc = doc[part]
    doc[last] = value


def _copy(doc: dict) -> dict:
    return json.loads(json.dumps(doc))


def _priority(kind: str, doc: dict) -> dict[str, tuple]:
    """Sort key per topic: lower sorts first and is kept longer (problems first)."""
    issues = _get(doc, ISSUE_PATHS.get(kind, "issues")) or []
    worst: dict[str, int] = {}
    for i in issues:
        if i.get("topic"):
            worst[i["topic"]] = max(worst.get(i["topic"], 0), _SEVERITY.get(i["severity"], 0))
    keys: dict[str, tuple] = {}
    for path, name, _ in LISTS[kind]:
        for item in _get(doc, path) or []:
            topic = item[name]
            extra = 0.0
            if kind == "sync":
                extra = item.get("match_ratio", 1.0) if path == "pairs" else 0.0
                if topic == _get(doc, "config.reference"):
                    keys[topic] = (-99, 0.0, topic)  # the reference topic always stays
                    continue
            elif kind == "rates":
                extra = -sum((item.get(s) or {}).get(k) or 0 for s in ("log_time", "header_time")
                             for k in ("gap_count", "duplicate_count", "backward_count"))
            keys[topic] = min(keys.get(topic, (9, 9.0, "")), (-worst.get(topic, 0), extra, topic))
    return keys


def _summarize(kind: str, doc: dict) -> tuple[dict, list[str]]:
    out, notes = _copy(doc), [SUMMARIZED[kind]]
    for path, _, item_summary in LISTS[kind]:
        items = _get(out, path)
        if item_summary and items:
            _set(out, path, [item_summary(i) for i in items])
    ipath = ISSUE_PATHS.get(kind, "issues")
    issues = _get(out, ipath)
    if issues and len(issues) > MAX_ISSUES:
        ranked = sorted(issues, key=lambda i: -_SEVERITY.get(i.get("severity"), 0))
        _set(out, ipath, ranked[:MAX_ISSUES])
        notes.append(f"{len(issues) - MAX_ISSUES} of {len(issues)} issues left out "
                     "(least severe first)")
    return out, notes


def _with_topics(kind: str, doc: dict, keep: set[str]) -> dict:
    out = _copy(doc)
    for path, name, _ in LISTS[kind]:
        items = _get(out, path)
        if items is not None:
            _set(out, path, [i for i in items if i[name] in keep])
    return out


def _topics(kind: str, doc: dict) -> list[str]:
    seen: dict[str, None] = {}
    for path, name, _ in LISTS[kind]:
        for item in _get(doc, path) or []:
            seen[item[name]] = None
    return list(seen)


def _drop_topics(kind: str, doc: dict, budget: int,
                 finish: Callable[[dict, list[str]], dict]) -> dict:
    """Leave out whole topics, healthy ones first, until the finished result fits.

    Topics are added in priority order and the real result (note included) is measured
    after each one; the first topic that does not fit ends the list, so a healthier
    topic never takes the place of one with problems.
    """
    all_topics = _topics(kind, doc)
    order = sorted(all_topics, key=_priority(kind, doc).__getitem__)
    keep: set[str] = set()

    def build(k: set[str]) -> dict:
        return finish(_with_topics(kind, doc, k), [t for t in all_topics if t not in k])

    best = build(keep)
    for topic in order:
        trial = build(keep | {topic})
        if size(trial) > budget:
            break
        keep.add(topic)
        best = trial
    return best


def fit(kind: str, doc: dict, detail: Detail = "auto", budget: int = DEFAULT_BUDGET) -> dict:
    """``doc`` as it is, summarized, or summarized with topics left out (see module doc)."""
    full = size(doc)
    if detail == "full" or (detail == "auto" and full <= budget):
        return doc
    summary, notes = _summarize(kind, doc)
    reason = ("requested" if detail == "summary" else
              f"the full result ({full:,} characters) exceeds the {budget:,}-character budget")

    def finish(out: dict, omitted: list[str]) -> dict:
        note: dict[str, Any] = {"detail": "summary", "reason": reason, "summarized": notes}
        if omitted:
            note["omitted_topics"] = omitted
            note["omitted_reason"] = ("left out to fit the budget; topics with errors and "
                                      "warnings were kept first")
        note["next"] = ("For complete numbers call again with topics=[...] (a few topics) "
                        "and detail=\"full\".")
        return {**out, "mcp_result": note}

    out = finish(summary, [])
    if size(out) > budget:
        out = _drop_topics(kind, summary, budget, finish)
    return out
