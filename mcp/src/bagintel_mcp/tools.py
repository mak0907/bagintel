"""The bag tools. Each one calls ``bagintel.api`` and returns its JSON document.

No analysis happens here: only argument conversion, path checks, and choosing how much
of a document to return (``shrink``). Tool docstrings are the descriptions the model
reads. Bag work runs through ``jobs.run_job``: in a worker thread, cancellable, with
progress where bagintel reports it.
"""

from __future__ import annotations

import dataclasses
from typing import Annotated, Any, Literal

from bagintel import api
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from bagintel_mcp import __version__
from bagintel_mcp.config import Config
from bagintel_mcp.errors import tool_errors
from bagintel_mcp.jobs import run_job
from bagintel_mcp.params import (
    BagPath,
    CheckDecode,
    DetailLevel,
    EndS,
    MsgDefs,
    RosProfile,
    StartS,
    Topic,
    Topics,
)
from bagintel_mcp.shrink import fit

READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

MAX_PREVIEW = 20


def _topic_set(topics: list[str] | None) -> set[str] | None:
    """``None`` or a non-empty set; an empty list means "all", like the CLI default."""
    cleaned = {t.strip() for t in topics or () if t.strip()}
    return cleaned or None


def compact(node: Any) -> Any:
    """A preview tree (``api.TopicPreview`` node) as plain nested JSON.

    Messages become objects keyed by field name, arrays of messages become lists, and
    leaves keep bagintel's display text (numbers as written, strings quoted, long
    arrays shortened with a count). Types are left out: list_fields has them. About
    a quarter of the size of the full tree.
    """
    kids = node.children
    if not kids:
        return node.value
    if kids[0].name.startswith("["):  # list of messages; may end with "... N more"
        return [compact(k) if k.name.startswith("[") else k.name for k in kids]
    return {k.name: compact(k) for k in kids}


def _no_progress(fn: Any) -> Any:
    """Adapt an api function without a ``progress`` parameter to ``run_job``."""
    return lambda *a, progress=None, **kw: fn(*a, **kw)


def register(server: MCPServer, config: Config) -> None:
    """Add every read-only tool to ``server``."""

    def bag_args(path: str, msg_defs: str | None) -> tuple[str, str | None]:
        """Check the bag and definitions paths against the allowed roots."""
        return (config.check_path(path, "bag"),
                config.check_path(msg_defs, "msg_defs folder") if msg_defs else None)

    def shrink(kind: str, doc: dict, detail: str) -> dict:
        return fit(kind, doc, detail, config.max_result_chars)  # type: ignore[arg-type]

    @server.tool(title="List ROS 2 type profiles", annotations=READ_ONLY)
    @tool_errors
    def list_profiles() -> dict[str, Any]:
        """List the built-in ROS 2 message-type profiles (one per ROS 2 distro, e.g. humble).

        A profile supplies message definitions for bags that do not embed them (common
        in older SQLite bags). The bag tools take a ros_profile argument; by default
        they use the bag's recorded distro, else the "default" profile listed here.
        Also returns the bagintel and bagintel-mcp versions, and the folders this
        server may read (empty = any).
        """
        doc = api.profiles_to_json(api.available_profiles(), api.DEFAULT_PROFILE)
        return {**doc, "bagintel_version": api.__version__, "server_version": __version__,
                "allowed_roots": [str(r) for r in config.roots],
                "max_result_chars": config.max_result_chars}

    @server.tool(title="Inspect a bag", annotations=READ_ONLY)
    @tool_errors
    async def inspect_bag(path: BagPath, ctx: Context, check_decode: CheckDecode = False,
                          detail: DetailLevel = "auto", ros_profile: RosProfile = None,
                          msg_defs: MsgDefs = None) -> dict[str, Any]:
        """Start here. Summarize a ROS 2 bag and report anything wrong with it.

        Returns the storage format (SQLite/MCAP), ROS distro, time range (log time, ns
        and ISO), duration, message counts, file sizes and compression, every topic
        with type, count, schema source and QoS, and a list of issues (missing
        definitions, undecodable topics, metadata problems) with severity. Fast: reads
        metadata and indexes only, unless check_decode is true.
        """
        path, msg_defs = bag_args(path, msg_defs)
        summary = await run_job(ctx, _no_progress(api.inspect_bag), path,
                                ros_profile=ros_profile, msg_defs=msg_defs,
                                check_decode=check_decode)
        return shrink("summary", api.summary_to_json(summary), detail)

    @server.tool(title="List topics", annotations=READ_ONLY)
    @tool_errors
    async def list_topics(
        path: BagPath,
        ctx: Context,
        sort: Annotated[Literal["name", "count", "type"], Field(
            description="Order: by topic name, by message count (largest first), or by "
            "message type.")] = "name",
        check_decode: CheckDecode = False,
        detail: DetailLevel = "auto",
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """List a bag's topics: message type, message count, schema source (embedded,
        user definitions, built-in profile, or missing), type hash, offered QoS and,
        with check_decode, whether the first message decodes. Plus the bag's issues.
        For real publication rates use topic_rates.
        """
        path, msg_defs = bag_args(path, msg_defs)
        s = await run_job(ctx, _no_progress(api.inspect_bag), path, ros_profile=ros_profile,
                          msg_defs=msg_defs, check_decode=check_decode)
        key = {
            "name": lambda t: t.name,
            "count": lambda t: (-(t.message_count or 0), t.name),
            "type": lambda t: (t.message_type, t.name),
        }[sort]
        doc = api.topics_to_json(dataclasses.replace(s, topics=tuple(sorted(s.topics, key=key))))
        return shrink("topics", doc, detail)

    @server.tool(title="Publication rates and timestamp problems", annotations=READ_ONLY)
    @tool_errors
    async def topic_rates(
        path: BagPath,
        ctx: Context,
        topics: Topics = None,
        timestamp_source: Annotated[Literal["both", "log", "header"], Field(
            description="log = recorder receive time, header = header.stamp, both = each "
            "analyzed separately (differences between them reveal clock or latency "
            "problems).")] = "both",
        gap_factor: Annotated[float, Field(
            gt=1, description="A gap is a period longer than this multiple of the topic's "
            "median period. Ignored when gap_ms is given.")] = 3.0,
        gap_ms: Annotated[float | None, Field(
            gt=0, description="Absolute gap threshold in milliseconds, for all topics.")] = None,
        start_s: StartS = None,
        end_s: EndS = None,
        detail: DetailLevel = "auto",
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """Measure real publication rates and timestamp health per topic.

        For each topic and time source: message count, median/mean rate (Hz), period
        statistics (mean, median, std = jitter, min, max, p95, p99, in ns), gaps (count,
        threshold and the largest gaps with their times), duplicate timestamps and
        backward jumps, plus issues. Reads every message once (header time needs
        decoding); narrow with topics or a window on big bags.
        """
        path, msg_defs = bag_args(path, msg_defs)
        report = await run_job(
            ctx, api.analyze_rates, path, topics=_topic_set(topics),
            log_time=timestamp_source != "header", header_time=timestamp_source != "log",
            gap_ms=gap_ms, gap_factor=gap_factor, start_s=start_s, end_s=end_s,
            ros_profile=ros_profile, msg_defs=msg_defs, progress_message="rates:")
        return shrink("rates", api.rates_to_json(report), detail)

    @server.tool(title="Data quality and sensor checks", annotations=READ_ONLY)
    @tool_errors
    async def analyze_quality(path: BagPath, ctx: Context, topics: Topics = None,
                              start_s: StartS = None, end_s: EndS = None,
                              detail: DetailLevel = "auto", ros_profile: RosProfile = None,
                              msg_defs: MsgDefs = None) -> dict[str, Any]:
        """Decode every message and check data quality and sensor content.

        Per topic: decode counts (ok, missing schema, decode error), frame IDs, NaN/inf
        values by field path. Per sensor type, chosen by message type (never by topic
        name): odometry path length, displacement and bounding box; IMU statistics;
        LaserScan range validity; JointState consistency; image and point-cloud format
        variants; the TF tree (frames, parents, conflicts). Plus issues. Slowest tool:
        it decodes everything, so narrow with topics or a window on big bags.
        """
        path, msg_defs = bag_args(path, msg_defs)
        report = await run_job(ctx, api.analyze_bag, path, topics=_topic_set(topics),
                               start_s=start_s, end_s=end_s, ros_profile=ros_profile,
                               msg_defs=msg_defs, progress_message="analyze:")
        return shrink("analysis", api.analysis_to_json(report), detail)

    @server.tool(title="Timestamp alignment between topics", annotations=READ_ONLY)
    @tool_errors
    async def check_sync(
        path: BagPath,
        ctx: Context,
        reference: Annotated[str, Field(
            description="Reference topic every target is aligned to, e.g. /odom.")],
        targets: Annotated[list[str], Field(
            min_length=1, description="Target topics to compare with the reference, "
            "e.g. [\"/imu\", \"/scan\"].")],
        tolerance_ms: Annotated[float, Field(
            gt=0, description="A target message matches when |offset| <= this many "
            "milliseconds.")] = 20.0,
        timestamp_source: Annotated[Literal["header", "log", "auto"], Field(
            description="header = header.stamp (sensor time, the usual choice), log = "
            "recorder time, auto = header where available, else log.")] = "header",
        one_to_one: Annotated[bool, Field(
            description="Use each target message at most once (stricter pairing).")] = False,
        allow_mixed: Annotated[bool, Field(
            description="Allow comparing header time with log time when a topic has no "
            "usable header; the fallback is reported. Never mixed silently.")] = False,
        start_s: StartS = None,
        end_s: EndS = None,
        detail: DetailLevel = "auto",
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """Check how well target topics line up in time with a reference topic.

        For each target: which timestamps each side used, matched and unmatched counts
        (reference and target side), match ratio, time overlap, offset statistics of
        the matches (signed min/mean/median/max and absolute mean/median/p95/max, in
        ns; positive = target later), an offset histogram, excluded stamps (zero or
        missing headers) and issues. Use it to verify sensor synchronization before
        fusing or training on the data.
        """
        path, msg_defs = bag_args(path, msg_defs)
        report = await run_job(
            ctx, api.analyze_sync, path, reference=reference,
            targets=list(dict.fromkeys(targets)), timestamp_source=timestamp_source,
            tolerance_ms=tolerance_ms, one_to_one=one_to_one, allow_mixed=allow_mixed,
            start_s=start_s, end_s=end_s, ros_profile=ros_profile, msg_defs=msg_defs,
            progress_message="sync:")
        return shrink("sync", api.sync_to_json(report), detail)

    @server.tool(title="Preview messages", annotations=READ_ONLY)
    @tool_errors
    async def preview_messages(
        path: BagPath,
        topic: Topic,
        ctx: Context,
        limit: Annotated[int, Field(
            ge=1, le=MAX_PREVIEW, description="How many messages, from the window start "
            f"(at most {MAX_PREVIEW}).")] = 3,
        start_s: StartS = None,
        ros_profile: RosProfile = None,
        msg_defs: MsgDefs = None,
    ) -> dict[str, Any]:
        """Show the first messages of one topic with their field values.

        Each message has its index (within the window), log time and header time (ns),
        decode status (with the error if it failed) and "data": the message as nested
        JSON, field name -> value. Values are display text: numbers as written, strings
        quoted, arrays longer than 32 items shortened with their length, large byte
        arrays (images, point clouds) as "<N bytes>". Use list_fields for field types.
        """
        path, msg_defs = bag_args(path, msg_defs)
        preview = await run_job(ctx, _no_progress(api.preview_messages), path, topic,
                                limit=limit, start_s=start_s, ros_profile=ros_profile,
                                msg_defs=msg_defs)
        return {
            "topic": preview.topic,
            "message_type": preview.message_type,
            "bag_start_ns": preview.bag_start_ns,
            "messages": [{
                "index": m.index, "log_time_ns": m.log_time_ns,
                "header_time_ns": m.header_time_ns, "status": m.status, "error": m.error,
                "data": compact(m.root) if m.root is not None else None,
            } for m in preview.messages],
        }

    @server.tool(title="List message fields", annotations=READ_ONLY)
    @tool_errors
    async def list_fields(path: BagPath, topic: Topic, ctx: Context,
                          ros_profile: RosProfile = None,
                          msg_defs: MsgDefs = None) -> dict[str, Any]:
        """List every field path of a topic's message type, e.g. pose.pose.position.x.

        Each field has its path, column kind, ROS type, and whether it is numeric (can
        be plotted or summarized) or an array (address one element as path[i]). Use
        the paths when asking for exports or plots.
        """
        path, msg_defs = bag_args(path, msg_defs)
        msg_type, fields = await run_job(ctx, _no_progress(api.list_fields), path, topic,
                                         ros_profile=ros_profile, msg_defs=msg_defs)
        return {"topic": topic, "message_type": msg_type, "fields": api.to_jsonable(fields)}
