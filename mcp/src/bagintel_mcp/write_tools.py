"""Tools that write files (exports, reports), their outputs as resources, and prompts.

Writing rules, on top of bagintel's own (never into the bag directory, no overwrite
unless asked, partial outputs rolled back on failure):

* Output paths must be absolute, and inside the allowed folders when the server has
  any (``--root``).
* Optional packages are checked before the bag is read (``api.require``).
* Every file written is listed in the result. Small files become MCP resources
  (``bagintel://outputs/<n>/<name>``) the agent can read without file access; only
  files this server wrote are ever exposed, never arbitrary paths.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from bagintel import api
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resources import FileResource
from mcp.types import ToolAnnotations
from pydantic import Field

from bagintel_mcp.config import Config
from bagintel_mcp.errors import format_error, tool_errors
from bagintel_mcp.jobs import run_job
from bagintel_mcp.params import BagPath, EndS, MsgDefs, RosProfile, StartS, Topic, Topics

WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                         open_world_hint=False)
MAX_RESOURCE_BYTES = 5_000_000
MAX_ISSUES = 50
RESOURCE_TYPES = {".md": "text/markdown", ".json": "application/json", ".csv": "text/csv",
                  ".html": "text/html", ".png": "image/png"}

Overwrite = Annotated[bool, Field(
    description="Replace existing output files. Without it, existing files are never "
    "touched and the call fails with a hint.")]
IncludeBinary = Annotated[bool, Field(
    description="Also export byte arrays (image data, point clouds) as hex text. Large.")]
SkipUndecodable = Annotated[bool, Field(
    description="Leave out messages that cannot be decoded (counted in the result) "
    "instead of failing.")]
ExportFormat = Annotated[Literal["csv", "parquet"], Field(
    description="csv (readable anywhere) or parquet (typed columns, much smaller).")]


class Outputs:
    """Files written in this session, published as MCP resources."""

    def __init__(self, server: MCPServer) -> None:
        self._server = server
        self._uris: dict[Path, str] = {}

    def publish(self, path: Path) -> str | None:
        """The resource URI for ``path``, or None if the file is not exposed (type/size)."""
        path = path.resolve()
        mime = RESOURCE_TYPES.get(path.suffix.lower())
        if mime is None or not path.is_file() or path.stat().st_size > MAX_RESOURCE_BYTES:
            return None
        if path not in self._uris:
            uri = f"bagintel://outputs/{len(self._uris) + 1}/{path.name}"
            self._server.add_resource(FileResource(
                uri=uri, name=path.name, path=path, mime_type=mime,
                description=f"Written by bagintel-mcp: {path}"))
            self._uris[path] = uri
        return self._uris[path]

    def describe(self, paths: list[Path]) -> list[dict[str, Any]]:
        out = []
        for p in paths:
            entry: dict[str, Any] = {"path": str(p), "bytes": p.stat().st_size if p.is_file()
                                     else None}
            uri = self.publish(p)
            if uri:
                entry["resource_uri"] = uri
            out.append(entry)
        return out


def _absolute(value: str, what: str) -> Path:
    p = Path(value).expanduser()
    if not p.is_absolute():
        raise ToolError(format_error(
            "invalid_input", f"{what} must be an absolute path, got {value!r}.",
            "Outputs are written by the server process, whose working directory may not "
            "be yours: give the full path."))
    return p


def _issues(issues: list[dict]) -> dict[str, Any]:
    """Issues, most severe first, at most MAX_ISSUES, with counts per severity."""
    rank = {"error": 0, "warning": 1, "info": 2}
    ordered = sorted(issues, key=lambda i: rank.get(i.get("severity"), 3))
    counts: dict[str, int] = {}
    for i in issues:
        counts[i["severity"]] = counts.get(i["severity"], 0) + 1
    out: dict[str, Any] = {"issue_counts": counts, "issues": ordered[:MAX_ISSUES]}
    if len(issues) > MAX_ISSUES:
        out["issues_left_out"] = len(issues) - MAX_ISSUES
    return out


def register(server: MCPServer, config: Config) -> None:
    """Add the writing tools and the prompts to ``server``."""
    outputs = Outputs(server)

    def out_path(value: str, what: str) -> Path:
        return Path(config.check_path(str(_absolute(value, what)), what))

    def bag_args(path: str, msg_defs: str | None) -> tuple[str, str | None]:
        return (config.check_path(path, "bag"),
                config.check_path(msg_defs, "msg_defs folder") if msg_defs else None)

    def export_result(results: list, left_out: dict[str, str] | None, ctx_paths: list[Path]
                      ) -> dict[str, Any]:
        doc = api.export_to_json(results, left_out)
        doc["written"] = outputs.describe(ctx_paths)
        return doc

    @server.tool(title="Export topic fields to CSV or Parquet", annotations=WRITES)
    @tool_errors
    async def export_fields(
        path: BagPath,
        topic: Topic,
        out: Annotated[str, Field(
            description="Absolute output file path ending in .csv or .parquet. A "
            "<out>.meta.json provenance sidecar is written next to it.")],
        ctx: Context,
        fields: Annotated[list[str] | None, Field(
            description="Field paths to export, e.g. [\"header.stamp\", "
            "\"pose.pose.position.x\", \"ranges[0]\"] (see list_fields). Default: every "
            "exportable field.")] = None,
        format: Annotated[Literal["csv", "parquet"] | None, Field(
            description="Default: from the file extension.")] = None,
        start_s: StartS = None,
        end_s: EndS = None,
        include_binary: IncludeBinary = False,
        skip_undecodable: SkipUndecodable = False,
        overwrite: Overwrite = False,
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """Export one topic's fields to a CSV or Parquet file, one row per message.

        Every row has the message's log time; header.stamp and any other field paths
        can be chosen. Column types follow the ROS types exactly. Returns rows, columns,
        skipped fields and messages, and the files written (the CSV and its sidecar are
        readable as resources when small). Writes files: needs an absolute path.
        """
        path, msg_defs = bag_args(path, msg_defs)
        target = out_path(out, "out")
        fmt = api.infer_format(target, format)
        if fmt == "parquet":
            api.require("pyarrow", "Parquet export", "use format=\"csv\"")
        clean = tuple(f.strip() for f in fields or () if f.strip()) or None
        spec = api.ExportSpec(topic, target, fmt, clean, include_binary)
        results = await run_job(ctx, api.export_topics, path, [spec], start_s=start_s,
                                end_s=end_s, ros_profile=ros_profile, msg_defs=msg_defs,
                                overwrite=overwrite, skip_undecodable=skip_undecodable,
                                progress_message="export:")
        return export_result(results, None, [spec.out, spec.sidecar])

    @server.tool(title="Export every topic", annotations=WRITES)
    @tool_errors
    async def export_all_topics(
        path: BagPath,
        out_dir: Annotated[str, Field(
            description="Absolute output folder; one file per topic is written there, "
            "named after the topic, each with a .meta.json sidecar.")],
        ctx: Context,
        format: ExportFormat = "csv",
        topics: Topics = None,
        start_s: StartS = None,
        end_s: EndS = None,
        include_binary: IncludeBinary = False,
        skip_undecodable: SkipUndecodable = False,
        overwrite: Overwrite = False,
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """Export every exportable topic (or the given topics) in one pass over the bag,
        all fields, one file per topic.

        Topics that cannot be exported (no definition, nothing decodable) are listed in
        left_out with the reason instead of failing the call. Writes files: needs an
        absolute folder.
        """
        path, msg_defs = bag_args(path, msg_defs)
        target = out_path(out_dir, "out_dir")
        if format == "parquet":
            api.require("pyarrow", "Parquet export", "use format=\"csv\"")

        def work(progress: Any) -> tuple[list, dict[str, str]]:
            summary = api.inspect_bag(path, ros_profile=ros_profile, msg_defs=msg_defs)
            wanted = {t.strip() for t in topics or () if t.strip()}
            unknown = sorted(wanted - {t.name for t in summary.topics})
            if unknown:
                raise api.InvalidInputError(
                    f"Topic(s) not in bag: {', '.join(unknown)}.",
                    hint=f"Available topics: {', '.join(t.name for t in summary.topics)}")
            specs, left_out = api.all_topic_specs(summary, target, format, include_binary)
            if wanted:
                specs = [s for s in specs if s.topic in wanted]
                left_out = {t: r for t, r in left_out.items() if t in wanted}
            if not specs:
                why = "; ".join(f"{t} ({r})" for t, r in left_out.items()) or "no topics"
                raise api.InvalidInputError(f"No topic can be exported: {why}.")
            results = api.export_topics(path, specs, start_s=start_s, end_s=end_s,
                                        ros_profile=ros_profile, msg_defs=msg_defs,
                                        overwrite=overwrite,
                                        skip_undecodable=skip_undecodable,
                                        progress=progress, left_out=left_out)
            return results, left_out

        results, left_out = await run_job(ctx, work, progress_message="export:")
        files = [p for r in results for p in (r.spec.out, r.spec.sidecar)]
        return export_result(results, left_out, files)

    @server.tool(title="Write a full report", annotations=WRITES)
    @tool_errors
    async def build_report(
        path: BagPath,
        out_dir: Annotated[str, Field(
            description="Absolute folder for report.html / report.md / report.json and "
            "plots/.")],
        ctx: Context,
        formats: Annotated[list[Literal["html", "markdown", "json"]], Field(
            min_length=1, description="Which files to write. html is self-contained "
            "(plots embedded); markdown links plots/*.png; json has every number.")] = [  # noqa: B006
                "html", "markdown", "json"],
        plots: Annotated[bool, Field(
            description="Render plots (rates, odometry path, IMU, sync offsets...).")] = True,
        start_s: StartS = None,
        end_s: EndS = None,
        gap_ms: Annotated[float | None, Field(
            gt=0, description="Absolute gap threshold in ms for the rates section. "
            "Default: 3x each topic's median period.")] = None,
        sync_reference: Annotated[str | None, Field(
            description="Add a sync section: the reference topic (needs "
            "sync_targets).")] = None,
        sync_targets: Annotated[list[str] | None, Field(
            description="Topics to align with sync_reference.")] = None,
        sync_tolerance_ms: Annotated[float, Field(gt=0)] = 20.0,
        sync_timestamp_source: Annotated[Literal["header", "log", "auto"], Field(
            description="Time source for the sync section.")] = "header",
        overwrite: Overwrite = False,
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """Analyze everything (inventory, rates, data quality, sensors, TF, optional sync)
        and write a report for people: self-contained HTML, Markdown and/or JSON.

        Returns the files written (report.md and report.json are readable as
        resources when small), the issue counts and the most severe issues. Use the
        read-only tools instead when you only need the numbers. Writes files: needs an
        absolute folder.
        """
        path, msg_defs = bag_args(path, msg_defs)
        target = out_path(out_dir, "out_dir")
        targets = [t.strip() for t in sync_targets or () if t.strip()]
        if bool(sync_reference) != bool(targets):
            raise api.InvalidInputError("sync_reference and sync_targets go together.")
        if plots:
            api.require("matplotlib", "Plotting", "pass plots=false")
        if "html" in formats:
            api.require("jinja2", "The HTML report", "use formats [\"markdown\", \"json\"]")
        fmts = tuple(dict.fromkeys(formats))

        def work(progress: Any) -> tuple[Any, list[Path]]:
            rep = api.build_report(path, start_s=start_s, end_s=end_s, gap_ms=gap_ms,
                                   sync_reference=sync_reference, sync_topics=targets,
                                   sync_source=sync_timestamp_source,
                                   sync_tolerance_ms=sync_tolerance_ms,
                                   ros_profile=ros_profile, msg_defs=msg_defs,
                                   progress=progress)
            return rep, api.write_report(rep, target, formats=fmts, plots=plots,
                                         overwrite=overwrite)

        rep, written = await run_job(ctx, work, progress_message="report:")
        main = [p for p in written if p.suffix != ".png"]
        doc = api.report_to_json(rep)
        return {
            "bag": doc["summary"]["input_path"],
            "elapsed_s": rep.elapsed_s,
            "written": outputs.describe(main),
            "plots": [str(p) for p in written if p.suffix == ".png"],
            **_issues(doc["issues"]),
        }

    @server.prompt(title="Diagnose a ROS 2 bag")
    def diagnose_bag(path: str) -> str:
        """Check a bag end to end and explain what is wrong with it, if anything."""
        return (
            f"Diagnose the ROS 2 bag at {path} with the bagintel tools, then report.\n\n"
            "1. inspect_bag: format, distro, duration, topics, and the issues found. If "
            "definitions are missing, retry with ros_profile (see list_profiles) or "
            "msg_defs.\n"
            "2. topic_rates: real rates, gaps, duplicate and backward timestamps.\n"
            "3. analyze_quality: decode failures, NaN/inf values, frame IDs, sensor and TF "
            "checks.\n"
            "4. If there are several sensors with header stamps, check_sync against the "
            "main odometry or pose topic.\n\n"
            "Then write a short report: first a one-line verdict (usable / usable with "
            "caveats / not usable), then each problem with its topic, the evidence "
            "(numbers from the results) and what it means for using the data, most "
            "severe first. Say which time source each finding is based on. Do not "
            "guess: if a result was summarized (mcp_result), say what was left out or "
            "call again with detail=\"full\" for the topics that matter.")
