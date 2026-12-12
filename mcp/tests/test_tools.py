"""Every bag tool on the fixture bags: results match bagintel.api, errors are useful."""

from __future__ import annotations

from pathlib import Path

import pytest
from bagintel import api
from conftest import error_text

# Fields that differ between two runs of the same analysis.
VOLATILE = {"generated_at", "elapsed_s"}


def _stable(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k not in VOLATILE}


def _ok(result) -> dict:
    assert not result.is_error, result.content[0].text
    assert result.structured_content is not None
    return result.structured_content


def test_inspect_bag_matches_the_api(fx: Path, call) -> None:
    doc = _ok(call("inspect_bag", path=str(fx / "jazzy_mcap")))
    assert doc == api.summary_to_json(api.inspect_bag(fx / "jazzy_mcap"))
    assert doc["bag"]["storage_format"] == "mcap"


def test_inspect_bag_check_decode_and_profile(fx: Path, call) -> None:
    doc = _ok(call("inspect_bag", path=str(fx / "foxy_sqlite"), check_decode=True,
                   ros_profile="foxy"))
    topics = doc["bag"]["topics"]
    assert topics and all(t["decode_check"]["status"] == "decoded" for t in topics)


def test_list_topics_sorting(fx: Path, call) -> None:
    by_name = _ok(call("list_topics", path=str(fx / "sensors_mcap")))["topics"]
    by_count = _ok(call("list_topics", path=str(fx / "sensors_mcap"), sort="count"))["topics"]
    assert [t["name"] for t in by_name] == sorted(t["name"] for t in by_name)
    counts = [t["message_count"] for t in by_count]
    assert counts == sorted(counts, reverse=True)
    assert sorted(t["name"] for t in by_count) == [t["name"] for t in by_name]


def test_topic_rates_filters_and_sources(fx: Path, call) -> None:
    bag = fx / "timing_mcap"
    doc = _ok(call("topic_rates", path=str(bag), topics=["/steady"], timestamp_source="log"))
    expected = api.rates_to_json(api.analyze_rates(bag, topics={"/steady"}, header_time=False))
    assert _stable(doc) == _stable(expected)
    assert [t["topic"] for t in doc["topics"]] == ["/steady"]


def test_topic_rates_window(fx: Path, call) -> None:
    full = _ok(call("topic_rates", path=str(fx / "jazzy_mcap"), timestamp_source="log"))
    part = _ok(call("topic_rates", path=str(fx / "jazzy_mcap"), timestamp_source="log",
                    start_s=0.5, end_s=1.0))
    assert part["messages_scanned"] < full["messages_scanned"]


def test_empty_topic_list_means_all(fx: Path, call) -> None:
    every = _ok(call("topic_rates", path=str(fx / "jazzy_mcap"), timestamp_source="log"))
    empty = _ok(call("topic_rates", path=str(fx / "jazzy_mcap"), timestamp_source="log",
                     topics=[]))
    assert [t["topic"] for t in empty["topics"]] == [t["topic"] for t in every["topics"]]


def test_analyze_quality_matches_the_api(fx: Path, call) -> None:
    bag = fx / "sensors_mcap"
    doc = _ok(call("analyze_quality", path=str(bag), topics=["/scan"]))
    assert _stable(doc) == _stable(api.analysis_to_json(api.analyze_bag(bag, topics={"/scan"})))


def test_check_sync_matches_the_api(fx: Path, call) -> None:
    bag = fx / "sync_mcap"
    doc = _ok(call("check_sync", path=str(bag), reference="/ref",
                   targets=["/tgt_a", "/tgt_a"], tolerance_ms=20))
    expected = api.sync_to_json(api.analyze_sync(bag, reference="/ref", targets=["/tgt_a"]))
    assert _stable(doc) == _stable(expected)  # the duplicate target was dropped


def test_check_sync_needs_a_target(fx: Path, call) -> None:
    r = call("check_sync", path=str(fx / "sync_mcap"), reference="/ref", targets=[])
    assert r.is_error  # rejected by the input schema before the tool runs


def test_preview_messages(fx: Path, call) -> None:
    doc = _ok(call("preview_messages", path=str(fx / "jazzy_mcap"), topic="/odom", limit=2))
    assert doc["message_type"] == "nav_msgs/msg/Odometry"
    assert [m["index"] for m in doc["messages"]] == [0, 1]
    for m in doc["messages"]:
        assert m["status"] == "decoded" and m["error"] is None
        assert m["data"]["header"]["frame_id"] == "'odom'"
        assert set(m["data"]["pose"]["pose"]["position"]) == {"x", "y", "z"}


def test_preview_limit_is_capped(fx: Path, call) -> None:
    r = call("preview_messages", path=str(fx / "jazzy_mcap"), topic="/odom", limit=500)
    assert r.is_error and "limit" in r.content[0].text


def test_preview_reports_undecodable_messages(fx: Path, call) -> None:
    doc = _ok(call("preview_messages", path=str(fx / "mcap_no_schema.mcap"),
                   topic="/opaque", limit=1))
    (msg,) = doc["messages"]
    assert msg["status"] == "schema_missing" and msg["data"] is None and msg["error"]


def test_preview_arrays_of_messages_become_lists(fx: Path, call) -> None:
    doc = _ok(call("preview_messages", path=str(fx / "sensors_mcap"), topic="/tf", limit=1))
    transforms = doc["messages"][0]["data"]["transforms"]
    assert isinstance(transforms, list) and transforms
    assert {"header", "child_frame_id", "transform"} <= set(transforms[0])


def test_preview_is_much_smaller_than_the_display_tree(fx: Path, call) -> None:
    import json

    doc = _ok(call("preview_messages", path=str(fx / "sensors_mcap"), topic="/scan", limit=3))
    tree = api.to_jsonable(api.preview_messages(fx / "sensors_mcap", "/scan", limit=3))
    assert len(json.dumps(doc)) < len(json.dumps(tree)) / 2


def test_list_fields(fx: Path, call) -> None:
    doc = _ok(call("list_fields", path=str(fx / "jazzy_mcap"), topic="/odom"))
    paths = {f["path"]: f for f in doc["fields"]}
    assert doc["message_type"] == "nav_msgs/msg/Odometry"
    assert paths["pose.pose.position.x"]["numeric"] is True


# ---- errors: what the model sees -------------------------------------------------------

def test_missing_path(call) -> None:
    text = error_text(call("inspect_bag", path="/no/such/bag"))
    assert text.startswith("[invalid_input]") and "/no/such/bag" in text


def test_unknown_topic_lists_the_available_ones(fx: Path, call) -> None:
    text = error_text(call("topic_rates", path=str(fx / "jazzy_mcap"), topics=["/missing"]))
    assert text.startswith("[invalid_input]") and "/missing" in text
    assert "hint:" in text and "/odom" in text


def test_truncated_bag(fx: Path, call) -> None:
    text = error_text(call("inspect_bag", path=str(fx / "truncated_mcap.mcap")))
    assert text.startswith("[bag_unreadable]") and "hint:" in text


def test_hints_use_tool_terms_not_cli_flags(fx: Path, call) -> None:
    text = error_text(call("list_fields", path=str(fx / "mcap_no_schema.mcap"), topic="/opaque"))
    assert "list_topics check_decode=true" in text and "msg_defs" in text
    assert "--" not in text and "bagintel topics" not in text


@pytest.mark.parametrize("tool, args", [
    ("inspect_bag", {}),
    ("list_topics", {}),
    ("topic_rates", {}),
    ("analyze_quality", {}),
    ("check_sync", {"reference": "/ref", "targets": ["/tgt_a"]}),
    ("preview_messages", {"topic": "/ref"}),
    ("list_fields", {"topic": "/ref"}),
])
def test_every_bag_tool_takes_path_and_reports_bad_paths(call, tool: str, args: dict) -> None:
    text = error_text(call(tool, path="/no/such/bag", **args))
    assert text.startswith("[invalid_input]")


@pytest.mark.parametrize("tool", ["preview_messages", "list_fields"])
def test_unknown_topic_in_single_topic_tools(fx: Path, call, tool: str) -> None:
    text = error_text(call(tool, path=str(fx / "jazzy_mcap"), topic="/nope"))
    assert text == "[invalid_input] Topic /nope is not in the bag.\nhint: Available topics: /imu, /odom"
