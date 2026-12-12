"""Exports from fixtures: rows, columns, sidecars, overwrite, failure leaves nothing."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bagintel.cli.app import app
from bagintel.core.errors import InvalidInputError
from bagintel.services.export import ExportSpec, export_topics, load_export_config

runner = CliRunner()
ODOM_FIELDS = ("header.stamp", "pose.pose.position.x", "twist.twist.angular.z")


def read_csv(p: Path) -> list[dict[str, str]]:
    with p.open(newline="") as f:
        return list(csv.DictReader(f))


def test_csv_golden(fx: Path, gen, tmp_path: Path) -> None:
    out = tmp_path / "odom.csv"
    (res,) = export_topics(fx / "jazzy_mcap", [ExportSpec("/odom", out, "csv", ODOM_FIELDS)])
    rows = read_csv(out)
    assert res.rows == len(rows) == gen.N_ODOM
    assert list(rows[0]) == ["topic", "log_time_ns", "header.stamp.sec", "header.stamp.nanosec",
                             "pose.pose.position.x", "twist.twist.angular.z"]
    for i, r in enumerate(rows):
        log = gen.BASE_NS + i * gen.ODOM_PERIOD_NS
        assert r["topic"] == "/odom" and int(r["log_time_ns"]) == log
        hdr = log - 2 * gen.MS
        assert int(r["header.stamp.sec"]) * 10**9 + int(r["header.stamp.nanosec"]) == hdr
        assert float(r["pose.pose.position.x"]) == 0.01 * i
    meta = json.loads(out.with_name("odom.csv.meta.json").read_text())
    assert meta["rows"] == gen.N_ODOM and meta["topic"] == "/odom"
    assert meta["message_type"] == "nav_msgs/msg/Odometry"
    assert meta["requested_fields"] == list(ODOM_FIELDS)
    assert [c["name"] for c in meta["columns"]][:2] == ["topic", "log_time_ns"]
    assert meta["source"]["files"][0]["size_bytes"] > 0 and meta["tool_version"]
    assert "log time" in meta["time"]["log_time_ns"]


def test_parquet_lists_and_nonfinite(fx: Path, tmp_path: Path) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    out = tmp_path / "scan.parquet"
    export_topics(fx / "sensors_mcap", [ExportSpec("/scan", out, "parquet")])
    t = pq.read_table(out)
    assert t.num_rows == 3 and str(t.schema.field("ranges").type) == "list<element: float>"
    assert str(t.schema.field("range_max").type) == "float"  # float32 kept at its width
    r = t.column("ranges").to_pylist()
    assert r[0][:3] == [1.0, 2.0, float("inf")] and r[0][3] != r[0][3]  # NaN kept
    assert t.column("intensities").to_pylist()[1] == [1.0, 2.0, 3.0]
    assert t.column("log_time_ns").type.bit_width == 64


def test_missing_index_is_empty_cell(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "j.csv"
    (res,) = export_topics(fx / "sensors_mcap", [ExportSpec("/joint_states", out, "csv",
                                                             ("position[2]", "name[0]"))])
    rows = read_csv(out)
    assert [r["position[2]"] for r in rows] == ["", "", "", "0.9"]
    assert res.missing_values == {"position[2]": 3}


def test_one_pass_several_exports_and_config(fx: Path, tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("exports:\n"
                   "  - topic: /odom\n    fields: [pose.pose.position.x]\n    format: csv\n"
                   "  - topic: /imu\n    out: sub/imu.csv\n"
                   "  - topic: /odom\n    out: odom_all.parquet\n")
    specs = load_export_config(cfg, tmp_path / "o")
    assert [s.out.name for s in specs] == ["odom.csv", "imu.csv", "odom_all.parquet"]
    res = export_topics(fx / "jazzy_mcap", specs)
    assert [r.rows for r in res] == [20, 200, 20]
    assert all(s.sidecar.exists() for s in specs)


def test_overwrite_protection(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "o.csv"
    spec = [ExportSpec("/odom", out, "csv", ("pose.pose.position.x",))]
    export_topics(fx / "jazzy_mcap", spec)
    with pytest.raises(InvalidInputError, match="already exists"):
        export_topics(fx / "jazzy_mcap", spec)
    export_topics(fx / "jazzy_mcap", spec, overwrite=True)


@pytest.mark.parametrize(("topic", "fields", "fmt", "match"), [
    ("/odom", ("pose.pose.positon.x",), "csv", "no field"),
    ("/odom", ("pose.covariance",), "csv", "cannot be exported"),
    ("/nope", None, "csv", "not in the bag"),
])
def test_invalid_leaves_no_output(fx: Path, tmp_path: Path, topic, fields, fmt, match) -> None:
    specs = [ExportSpec("/imu", tmp_path / "imu.csv", "csv"),
             ExportSpec(topic, tmp_path / "x.csv", fmt, fields)]
    with pytest.raises(InvalidInputError, match=match):
        export_topics(fx / "jazzy_mcap", specs)
    assert list(tmp_path.iterdir()) == []


def test_undecodable(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "b.csv"
    spec = [ExportSpec("/battery", out, "csv")]
    with pytest.raises(InvalidInputError, match="no message definition"):
        export_topics(fx / "custom_sqlite", spec)
    wrong = fx / "CUSTOM_MSG_DEFS_WRONG"
    with pytest.raises(InvalidInputError, match="could not be decoded") as ei:
        export_topics(fx / "custom_sqlite", spec, msg_defs=wrong)
    assert "--skip-undecodable" in ei.value.hint
    with pytest.raises(InvalidInputError, match="nothing was exported"):
        export_topics(fx / "custom_sqlite", spec, msg_defs=wrong, skip_undecodable=True)
    assert list(tmp_path.iterdir()) == []
    (res,) = export_topics(fx / "custom_sqlite", spec, msg_defs=fx / "CUSTOM_MSG_DEFS")
    assert res.rows == 10 and read_csv(out)[0]["percent"] == "90"


def test_exact_types_uint64_and_float32(fx: Path, gen, tmp_path: Path) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    out = tmp_path / "big.parquet"
    (res,) = export_topics(fx / "mcap_unknown_encoding.mcap", [ExportSpec("/big", out)])
    t = pq.read_table(out)
    assert str(t.schema.field("data").type) == "uint64"
    assert t.column("data").to_pylist()[0] == gen.UINT64_MAX
    assert {c["name"]: c["ros_type"] for c in res.columns}["data"] == "uint64"
    csv_out = tmp_path / "bat.csv"
    export_topics(fx / "robot_ns_mcap", [ExportSpec("/robot1/battery_state", csv_out, "csv",
                                                    ("voltage", "percentage", "temperature"))])
    row = read_csv(csv_out)[0]
    assert (row["voltage"], row["percentage"], row["temperature"]) == ("12.0", "0.5", "nan")
    out2 = tmp_path / "cust.csv"
    export_topics(fx / "custom_sqlite", [ExportSpec("/battery", out2, "csv", ("voltage",))],
                  msg_defs=fx / "CUSTOM_MSG_DEFS")
    assert read_csv(out2)[1]["voltage"] == "15.99"  # float32 shortest form


def test_refuses_bag_dir(fx: Path, tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="source bag"):
        export_topics(fx / "jazzy_mcap", [ExportSpec("/odom", fx / "jazzy_mcap" / "o.csv",
                                                     "csv")])


def test_window(fx: Path, tmp_path: Path) -> None:
    (res,) = export_topics(fx / "jazzy_mcap", [ExportSpec("/odom", tmp_path / "o.csv", "csv")],
                           start_s="0.5", end_s="1.0")
    assert res.rows == 5


def test_cli_export(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "o.parquet"
    r = runner.invoke(app, ["export", str(fx / "jazzy_mcap"), "--topic", "/odom", "--fields",
                            "pose.pose.position.x,pose.pose.position.y", "--out", str(out)])
    assert r.exit_code == 0, r.output
    # rich wraps at the terminal width, and the tmp path is long: compare without line breaks
    assert "20 rows" in " ".join(r.output.split()) and out.exists()
    r = runner.invoke(app, ["export", str(fx / "jazzy_mcap"), "--topic", "/odom"])
    assert r.exit_code == 3 and "--out" in r.output
    r = runner.invoke(app, ["export", str(fx / "jazzy_mcap"), "--topic", "/odom", "--fields",
                            "pose..x", "--out", str(tmp_path / "b.csv")])
    assert r.exit_code == 3 and "[index]" in r.output
    r = runner.invoke(app, ["export", str(fx / "jazzy_mcap"), "--topic", "/odom", "--json",
                            "--out", str(tmp_path / "j.csv")])
    assert r.exit_code == 0 and json.loads(r.stdout)["exports"][0]["rows"] == 20


# -- --all-topics ----------------------------------------------------------------------------
def test_all_topics_parquet_leaves_out_unexportable(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "all"
    r = runner.invoke(app, ["export", str(fx / "sensors_mcap"), "--all-topics", "--out-dir",
                            str(out), "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    done = {e["spec"]["topic"] for e in data["exports"]}
    assert {"/odom", "/imu", "/scan", "/image", "/cloud"} <= done
    # TF messages are only a list of messages: no column without an index
    assert set(data["left_out"]) == {"/tf", "/tf_static"}
    assert "list of messages" in data["left_out"]["/tf"]
    files = {p.name for p in out.iterdir()}
    assert "odom.parquet" in files and "odom.parquet.meta.json" in files
    assert not any(f.startswith("tf") for f in files)


def test_all_topics_csv_namespaces_and_missing_definition(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "robot"
    r = runner.invoke(app, ["export", str(fx / "robot_ns_mcap"), "--all-topics", "--format",
                            "csv", "--out-dir", str(out), "--no-progress"])
    assert r.exit_code == 0, r.output
    assert (out / "robot1__odometry__filtered.csv").is_file()
    assert (out / "robot1__lidar__points.csv").is_file()

    out2 = tmp_path / "mixed"
    r = runner.invoke(app, ["export", str(fx / "mixed_mcap"), "--all-topics", "--format",
                            "csv", "--out-dir", str(out2), "--no-progress"])
    assert r.exit_code == 0, r.output
    assert "left out /battery: no message definition" in " ".join(r.output.split())
    assert sorted(p.name for p in out2.iterdir()) == ["odom.csv", "odom.csv.meta.json"]


def test_all_topics_errors_leave_nothing(fx: Path, tmp_path: Path) -> None:
    out = tmp_path / "x"
    bag = str(fx / "sensors_mcap")
    for args in (["--all-topics"],                                       # no --out-dir
                 ["--all-topics", "--out-dir", str(out), "--fields", "header"],
                 ["--all-topics", "--out-dir", str(out), "--topic", "/odom"],
                 ["--all-topics", "--out-dir", str(out), "--start", "100"],  # empty window
                 ):
        r = runner.invoke(app, ["export", bag, *args, "--no-progress"])
        assert r.exit_code == 3, (args, r.output)
    assert not out.exists() or not any(out.iterdir())
    r = runner.invoke(app, ["export", str(fx / "mcap_no_schema.mcap"), "--all-topics",
                            "--out-dir", str(out)])
    assert r.exit_code == 3 and "No topic can be exported" in r.output


def test_all_topic_specs_unique_file_names(tmp_path: Path) -> None:
    from types import SimpleNamespace as NS

    from bagintel.core.models import SchemaSource
    from bagintel.services.export import all_topic_specs, topic_file_stem

    assert topic_file_stem("/robot1/odom") == "robot1__odom"
    assert topic_file_stem("/a b/c:d") == "a_b__c_d"
    assert topic_file_stem("/") == "topic"

    def t(name, count=5, src=SchemaSource.EMBEDDED):
        return NS(name=name, message_count=count, schema_source=src, message_type="x/msg/Y")

    summary = NS(topics=[t("/a/b"), t("/a__b"), t("/A/B"), t("/empty", 0),
                         t("/raw", src=SchemaSource.SCHEMALESS)])
    specs, skipped = all_topic_specs(summary, tmp_path, "csv")
    assert [s.out.name for s in specs] == ["a__b.csv", "a__b_2.csv", "A__B_3.csv"]
    assert skipped == {"/empty": "no messages",
                       "/raw": "no message definition for x/msg/Y"}
