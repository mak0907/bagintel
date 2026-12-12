"""Type-specific summaries for common robotics messages.

Each analyzer receives ``(log_time_ns, decoded_message)`` for one topic. All units are
the message's own (SI per REP 103); nothing is converted between frames. Results are
frozen dataclasses with JSON-safe values (non-finite inputs are counted, never averaged).
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, ClassVar

import numpy as np

from bagintel.analysis.fields import (
    quaternion_norm,
    stamp_ns,
    wrap_angle,
    yaw_from_quaternion,
)
from bagintel.analysis.series import DEFAULT_MAX_POINTS, BoundedSeries
from bagintel.analysis.timestamps import GapRule, TimestampAccumulator
from bagintel.core.models import Issue, Severity

QUAT_TOLERANCE = 1e-3  # |norm - 1| above this counts as a non-unit quaternion


# -- small helpers ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Stats:
    """Summary of a scalar signal (finite samples only)."""

    count: int
    mean: float | None
    std: float | None
    min: float | None
    max: float | None


class Moments:
    """Welford mean/variance plus min/max; non-finite samples are counted separately."""

    __slots__ = ("m2", "max", "mean", "min", "n", "nonfinite")

    def __init__(self) -> None:
        self.n = 0
        self.mean = 0.0
        self.m2 = 0.0
        self.min = math.inf
        self.max = -math.inf
        self.nonfinite = 0

    def add(self, x: float) -> None:
        x = float(x)
        if not math.isfinite(x):
            self.nonfinite += 1
            return
        self.n += 1
        d = x - self.mean
        self.mean += d / self.n
        self.m2 += d * (x - self.mean)
        self.min = min(self.min, x)
        self.max = max(self.max, x)

    def stats(self) -> Stats:
        if not self.n:
            return Stats(0, None, None, None, None)
        return Stats(self.n, self.mean, math.sqrt(self.m2 / self.n), self.min, self.max)


def _vec(m: dict[str, Moments], v: Any) -> None:
    for axis in ("x", "y", "z"):
        m[axis].add(getattr(v, axis))


def _vstats(m: dict[str, Moments]) -> dict[str, Stats]:
    return {k: v.stats() for k, v in m.items()}


def _xyz() -> dict[str, Moments]:
    return {a: Moments() for a in ("x", "y", "z")}


@dataclass(frozen=True)
class Pose2D:
    x: float
    y: float
    z: float
    yaw_rad: float


@dataclass
class PlotData:
    """Bounded arrays for plotting; never serialized to JSON."""

    kind: str
    topic: str
    arrays: dict[str, np.ndarray] = field(default_factory=dict)
    scans: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


class Analyzer:
    """Base class: one instance per topic."""

    kind: ClassVar[str] = "generic"

    def __init__(self, topic: str, message_type: str, max_points: int = DEFAULT_MAX_POINTS):
        self.topic = topic
        self.message_type = message_type
        self.max_points = max_points
        self.messages = 0

    def add(self, log_ns: int, msg: Any) -> None:
        raise NotImplementedError

    def finalize(self) -> tuple[Any, list[Issue], PlotData | None]:
        raise NotImplementedError


# -- Odometry --------------------------------------------------------------------------------
@dataclass(frozen=True)
class OdometrySummary:
    kind: str
    topic: str
    messages: int
    frame_ids: dict[str, int]
    child_frame_ids: dict[str, int]
    start_pose: Pose2D | None
    end_pose: Pose2D | None
    displacement_odom_frame: dict[str, float] | None  # end - start, in the odom frame
    displacement_start_frame: dict[str, float] | None  # forward/left of the start pose
    net_yaw_change_rad: float | None  # unwrapped: +2pi for a full CCW turn
    total_abs_rotation_rad: float
    path_length_xy_m: float
    bbox_xy_m: dict[str, float] | None
    z: Stats
    linear_speed_xy: Stats  # |twist.linear.(x, y)|
    linear_x: Stats
    angular_z: Stats
    non_unit_quaternions: int
    max_quaternion_norm_error: float


class OdometryAnalyzer(Analyzer):
    kind = "odometry"

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.frames: Counter[str] = Counter()
        self.children: Counter[str] = Counter()
        self.start: Pose2D | None = None
        self.prev: Pose2D | None = None
        self.yaw_unwrapped = 0.0
        self.abs_rot = 0.0
        self.path = 0.0
        self.bbox = [math.inf, -math.inf, math.inf, -math.inf]
        self.z = Moments()
        self.speed = Moments()
        self.vx = Moments()
        self.wz = Moments()
        self.bad_q = 0
        self.max_q_err = 0.0
        self.series = BoundedSeries(("x", "y", "yaw", "vx", "wz"), self.max_points)

    def add(self, log_ns: int, msg: Any) -> None:
        self.messages += 1
        self.frames[str(msg.header.frame_id)] += 1
        self.children[str(msg.child_frame_id)] += 1
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        err = abs(quaternion_norm(q) - 1.0)
        if not math.isfinite(err) or err > QUAT_TOLERANCE:
            self.bad_q += 1
        if math.isfinite(err):
            self.max_q_err = max(self.max_q_err, err)
        values = (p.x, p.y, p.z, q.x, q.y, q.z, q.w)
        lin, ang = msg.twist.twist.linear, msg.twist.twist.angular
        self.vx.add(lin.x)
        self.wz.add(ang.z)
        self.speed.add(math.hypot(lin.x, lin.y))
        if not all(math.isfinite(v) for v in values):
            return
        pose = Pose2D(p.x, p.y, p.z, yaw_from_quaternion(q.x, q.y, q.z, q.w))
        self.z.add(p.z)
        if self.start is None:
            self.start = pose
        if self.prev is not None:
            dyaw = wrap_angle(pose.yaw_rad - self.prev.yaw_rad)
            self.yaw_unwrapped += dyaw
            self.abs_rot += abs(dyaw)
            self.path += math.hypot(pose.x - self.prev.x, pose.y - self.prev.y)
        self.prev = pose
        b = self.bbox
        b[0], b[1] = min(b[0], pose.x), max(b[1], pose.x)
        b[2], b[3] = min(b[2], pose.y), max(b[3], pose.y)
        self.series.add(log_ns, pose.x, pose.y, pose.yaw_rad, lin.x, ang.z)

    def finalize(self) -> tuple[OdometrySummary, list[Issue], PlotData | None]:
        s, e = self.start, self.prev
        disp = disp_start = bbox = None
        if s and e:
            dx, dy = e.x - s.x, e.y - s.y
            disp = {"dx_m": dx, "dy_m": dy, "dz_m": e.z - s.z}
            c, sn = math.cos(-s.yaw_rad), math.sin(-s.yaw_rad)
            disp_start = {"forward_m": c * dx - sn * dy, "left_m": sn * dx + c * dy,
                          "dyaw_rad": wrap_angle(e.yaw_rad - s.yaw_rad)}
            bbox = dict(zip(("x_min", "x_max", "y_min", "y_max"), self.bbox, strict=True))
        summary = OdometrySummary(
            self.kind, self.topic, self.messages, dict(self.frames), dict(self.children), s, e,
            disp, disp_start, self.yaw_unwrapped if s else None, self.abs_rot, self.path, bbox,
            self.z.stats(), self.speed.stats(), self.vx.stats(), self.wz.stats(), self.bad_q,
            self.max_q_err)
        issues = []
        if self.bad_q:
            issues.append(Issue(Severity.WARNING, "non_unit_quaternion",
                                f"{self.bad_q} pose orientation(s) are not unit quaternions "
                                f"(max |norm-1| = {self.max_q_err:.3g}).", self.topic))
        plot = PlotData(self.kind, self.topic, self.series.arrays(),
                        meta={"frame_id": next(iter(self.frames), "")})
        return summary, issues, plot


# -- IMU -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ImuSummary:
    kind: str
    topic: str
    messages: int
    angular_velocity: dict[str, Stats]
    linear_acceleration: dict[str, Stats]
    linear_acceleration_norm: Stats
    orientation_provided_messages: int  # orientation_covariance[0] != -1 (REP 145)
    non_unit_quaternions: int


class ImuAnalyzer(Analyzer):
    kind = "imu"

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.gyro = _xyz()
        self.acc = _xyz()
        self.acc_norm = Moments()
        self.orient = 0
        self.bad_q = 0
        self.series = BoundedSeries(("wx", "wy", "wz", "ax", "ay", "az"), self.max_points)

    def add(self, log_ns: int, msg: Any) -> None:
        self.messages += 1
        w, a = msg.angular_velocity, msg.linear_acceleration
        _vec(self.gyro, w)
        _vec(self.acc, a)
        self.acc_norm.add(math.sqrt(a.x * a.x + a.y * a.y + a.z * a.z))
        cov = msg.orientation_covariance
        if len(cov) and float(cov[0]) != -1.0:
            self.orient += 1
            err = abs(quaternion_norm(msg.orientation) - 1.0)
            if not math.isfinite(err) or err > QUAT_TOLERANCE:
                self.bad_q += 1
        self.series.add(log_ns, w.x, w.y, w.z, a.x, a.y, a.z)

    def finalize(self) -> tuple[ImuSummary, list[Issue], PlotData | None]:
        s = ImuSummary(self.kind, self.topic, self.messages, _vstats(self.gyro),
                       _vstats(self.acc), self.acc_norm.stats(), self.orient, self.bad_q)
        issues = []
        if self.bad_q:
            issues.append(Issue(Severity.WARNING, "non_unit_quaternion",
                                f"{self.bad_q} IMU orientation(s) are not unit quaternions.",
                                self.topic))
        return s, issues, PlotData(self.kind, self.topic, self.series.arrays())


# -- LaserScan -------------------------------------------------------------------------------
@dataclass(frozen=True)
class LaserScanSummary:
    kind: str
    topic: str
    messages: int
    angle_min_rad: float | None
    angle_max_rad: float | None
    angle_increment_rad: float | None
    range_min_m: float | None
    range_max_m: float | None
    scan_time_s: float | None
    geometry_changed_messages: int  # angle/range limits differ from the first scan
    beams_min: int | None
    beams_max: int | None
    expected_beams: int | None  # round((angle_max - angle_min) / increment) + 1
    beam_count_mismatch_messages: int
    intensities_length_mismatch_messages: int
    ranges_total: int
    ranges_valid: int  # finite and within [range_min, range_max]
    ranges_below_min: int
    ranges_above_max: int  # finite but > range_max
    ranges_pos_inf: int
    ranges_neg_inf: int
    ranges_nan: int
    valid_ratio: float | None
    valid_range_m: Stats


class LaserScanAnalyzer(Analyzer):
    kind = "laser_scan"
    _GEOM = ("angle_min", "angle_max", "angle_increment", "range_min", "range_max")

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.first: dict[str, float] | None = None
        self.scan_time: float | None = None
        self.changed = 0
        self.bmin: int | None = None
        self.bmax: int | None = None
        self.mismatch = 0
        self.int_mismatch = 0
        self.c = Counter()
        self.valid = Moments()
        self.first_scan: dict[str, Any] | None = None
        self.last_scan: dict[str, Any] | None = None

    def add(self, log_ns: int, msg: Any) -> None:
        self.messages += 1
        geom = {k: float(getattr(msg, k)) for k in self._GEOM}
        if self.first is None:
            self.first = geom
            self.scan_time = float(msg.scan_time)
        elif geom != self.first:
            self.changed += 1
        r = np.asarray(msg.ranges, dtype=np.float64)
        n = int(r.size)
        self.bmin = n if self.bmin is None else min(self.bmin, n)
        self.bmax = n if self.bmax is None else max(self.bmax, n)
        exp = _expected_beams(geom)
        if exp is not None and n != exp:
            self.mismatch += 1
        ni = len(msg.intensities)
        if ni not in (0, n):
            self.int_mismatch += 1
        finite = np.isfinite(r)
        lo, hi = geom["range_min"], geom["range_max"]
        below = finite & (r < lo)
        above = finite & (r > hi)
        ok = finite & ~below & ~above
        self.c.update(total=n, valid=int(ok.sum()), below=int(below.sum()),
                      above=int(above.sum()), pinf=int(np.isposinf(r).sum()),
                      ninf=int(np.isneginf(r).sum()), nan=int(np.isnan(r).sum()))
        if ok.any():
            v = r[ok]
            # merge batch statistics into the running moments
            _merge(self.valid, v)
        scan = {"log_ns": log_ns, "angle_min": geom["angle_min"],
                "angle_increment": geom["angle_increment"], "ranges": r.astype(np.float32),
                "range_min": lo, "range_max": hi}
        if self.first_scan is None:
            self.first_scan = scan
        self.last_scan = scan

    def finalize(self) -> tuple[LaserScanSummary, list[Issue], PlotData | None]:
        g = self.first or {}
        c = self.c
        total = c["total"]
        s = LaserScanSummary(
            self.kind, self.topic, self.messages, g.get("angle_min"), g.get("angle_max"),
            g.get("angle_increment"), g.get("range_min"), g.get("range_max"), self.scan_time,
            self.changed, self.bmin, self.bmax, _expected_beams(g) if g else None, self.mismatch,
            self.int_mismatch, total, c["valid"], c["below"], c["above"], c["pinf"], c["ninf"],
            c["nan"], c["valid"] / total if total else None, self.valid.stats())
        issues = []
        if self.mismatch:
            issues.append(Issue(Severity.WARNING, "scan_beam_count_mismatch",
                                f"{self.mismatch} scan(s) have a beam count different from the "
                                f"{s.expected_beams} implied by angle_min/max/increment.",
                                self.topic))
        if self.int_mismatch:
            issues.append(Issue(Severity.WARNING, "scan_intensities_length",
                                f"{self.int_mismatch} scan(s) have intensities whose length is "
                                "neither 0 nor the number of ranges.", self.topic))
        if self.changed:
            issues.append(Issue(Severity.INFO, "scan_geometry_changed",
                                f"{self.changed} scan(s) have angle/range limits different from "
                                "the first scan.", self.topic))
        if c["nan"]:
            issues.append(Issue(Severity.INFO, "scan_nan_ranges",
                                f"{c['nan']} range value(s) are NaN (invalid measurement).",
                                self.topic))
        scans = [x for x in (self.first_scan, self.last_scan) if x is not None]
        if len(scans) == 2 and scans[0] is scans[1]:
            scans = scans[:1]
        return s, issues, PlotData(self.kind, self.topic, scans=scans)


def _expected_beams(g: dict[str, float]) -> int | None:
    inc = g.get("angle_increment")
    if not inc or not math.isfinite(inc):
        return None
    span = g["angle_max"] - g["angle_min"]
    return round(span / inc) + 1 if math.isfinite(span) else None


def _merge(m: Moments, v: np.ndarray) -> None:
    """Chan's parallel update of Welford moments with a batch of finite values."""
    nb = int(v.size)
    mb = float(v.mean())
    m2b = float(((v - mb) ** 2).sum())
    n = m.n + nb
    d = mb - m.mean
    m.mean += d * nb / n
    m.m2 += m2b + d * d * m.n * nb / n
    m.n = n
    m.min = min(m.min, float(v.min()))
    m.max = max(m.max, float(v.max()))


# -- JointState ------------------------------------------------------------------------------
@dataclass(frozen=True)
class JointStats:
    position: Stats
    velocity: Stats
    effort: Stats


@dataclass(frozen=True)
class JointStateSummary:
    kind: str
    topic: str
    messages: int
    joint_names: tuple[str, ...]  # order of the first message
    name_set_changes: int
    messages_with_position: int
    messages_with_velocity: int
    messages_with_effort: int
    length_mismatch: dict[str, int]  # field -> messages where len != len(name) (and != 0)
    duplicate_name_messages: int
    joints: dict[str, JointStats]


class JointStateAnalyzer(Analyzer):
    kind = "joint_state"
    MAX_JOINTS = 200

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.names: tuple[str, ...] | None = None
        self.changes = 0
        self.present = Counter()
        self.mismatch = Counter()
        self.dups = 0
        self.joints: dict[str, dict[str, Moments]] = {}

    def add(self, log_ns: int, msg: Any) -> None:
        self.messages += 1
        names = tuple(str(n) for n in msg.name)
        if self.names is None:
            self.names = names
        elif set(names) != set(self.names):
            self.changes += 1
        if len(set(names)) != len(names):
            self.dups += 1
        for fname in ("position", "velocity", "effort"):
            vals = getattr(msg, fname)
            n = len(vals)
            if n:
                self.present[fname] += 1
            if n not in (0, len(names)):
                self.mismatch[fname] += 1
                continue
            for name, v in zip(names, vals, strict=False):
                j = self.joints.get(name)
                if j is None:
                    if len(self.joints) >= self.MAX_JOINTS:
                        continue
                    j = self.joints[name] = {k: Moments() for k in ("position", "velocity",
                                                                    "effort")}
                j[fname].add(v)

    def finalize(self) -> tuple[JointStateSummary, list[Issue], PlotData | None]:
        s = JointStateSummary(
            self.kind, self.topic, self.messages, self.names or (), self.changes,
            self.present["position"], self.present["velocity"], self.present["effort"],
            dict(self.mismatch), self.dups,
            {n: JointStats(**{k: m.stats() for k, m in j.items()}) for n, j in self.joints.items()})
        issues = []
        if self.mismatch:
            detail = ", ".join(f"{k}: {v}" for k, v in sorted(self.mismatch.items()))
            issues.append(Issue(Severity.WARNING, "joint_state_length_mismatch",
                                "Arrays whose length is neither 0 nor len(name), by field: "
                                f"{detail} message(s).", self.topic))
        if self.dups:
            issues.append(Issue(Severity.WARNING, "joint_state_duplicate_names",
                                f"{self.dups} message(s) list a joint name twice.", self.topic))
        if self.changes:
            issues.append(Issue(Severity.INFO, "joint_state_names_changed",
                                f"{self.changes} message(s) carry a different set of joints "
                                "than the first message.", self.topic))
        return s, issues, None


# -- payload / metadata types ----------------------------------------------------------------
@dataclass(frozen=True)
class PayloadSummary:
    """Image, CompressedImage, PointCloud2 and CameraInfo metadata (payloads not decoded)."""

    kind: str
    topic: str
    message_type: str
    messages: int
    variants: dict[str, int]  # e.g. "640x480 rgb8", "jpeg", "x,y,z,intensity 16B"
    payload_bytes: Stats
    empty_payload_messages: int
    inconsistent_messages: int  # size fields disagree with the payload length
    inconsistency: str | None  # description of the first inconsistency


class PayloadAnalyzer(Analyzer):
    kind = "payload"
    MAX_VARIANTS = 20

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.variants: Counter[str] = Counter()
        self.size = Moments()
        self.empty = 0
        self.bad = 0
        self.first_bad: str | None = None

    def _variant(self, v: str) -> None:
        if v in self.variants or len(self.variants) < self.MAX_VARIANTS:
            self.variants[v] += 1

    def _inconsistent(self, why: str) -> None:
        self.bad += 1
        self.first_bad = self.first_bad or why

    def add(self, log_ns: int, msg: Any) -> None:
        self.messages += 1
        t = self.message_type
        if t == "sensor_msgs/msg/CameraInfo":
            self._variant(f"{msg.width}x{msg.height} {msg.distortion_model or 'no-model'} "
                          f"D={len(msg.d)}")
            if not np.any(np.asarray(msg.k)):
                self._inconsistent("camera matrix K is all zeros (uncalibrated)")
            return
        n = len(msg.data)
        self.size.add(n)
        if n == 0:
            self.empty += 1
        if t == "sensor_msgs/msg/Image":
            self._variant(f"{msg.width}x{msg.height} {msg.encoding}")
            if n != msg.step * msg.height:
                self._inconsistent(f"step*height = {msg.step * msg.height} != len(data) = {n}")
        elif t == "sensor_msgs/msg/CompressedImage":
            self._variant(str(msg.format))
        elif t == "sensor_msgs/msg/PointCloud2":
            fields = ",".join(str(f.name) for f in msg.fields)
            self._variant(f"{fields} {msg.point_step}B dense={bool(msg.is_dense)}")
            if n != msg.row_step * msg.height:
                self._inconsistent(f"row_step*height = {msg.row_step * msg.height} != "
                                   f"len(data) = {n}")
            elif msg.point_step * msg.width > msg.row_step:
                self._inconsistent(f"point_step*width = {msg.point_step * msg.width} > "
                                   f"row_step = {msg.row_step}")

    def finalize(self) -> tuple[PayloadSummary, list[Issue], PlotData | None]:
        s = PayloadSummary(self.kind, self.topic, self.message_type, self.messages,
                           dict(self.variants.most_common()), self.size.stats(), self.empty,
                           self.bad, self.first_bad)
        issues = []
        if self.bad:
            issues.append(Issue(Severity.WARNING, "payload_inconsistent",
                                f"{self.bad} message(s) inconsistent: {self.first_bad}.",
                                self.topic))
        if self.empty:
            issues.append(Issue(Severity.WARNING, "empty_payload",
                                f"{self.empty} message(s) carry no data.", self.topic))
        return s, issues, None


# -- TF (one analyzer shared by all TFMessage topics) ----------------------------------------
@dataclass(frozen=True)
class TfEdge:
    parent: str
    child: str
    topics: tuple[str, ...]
    transforms: int
    static: bool  # published only on *tf_static topics
    first_stamp_ns: int | None
    last_stamp_ns: int | None
    median_rate_hz: float | None  # from header stamps, in log-time order
    max_period_ns: int | None


@dataclass(frozen=True)
class TfSummary:
    kind: str
    topics: tuple[str, ...]
    messages: int
    transforms: int
    frames: tuple[str, ...]
    roots: tuple[str, ...]  # frames that are never a child
    edges: tuple[TfEdge, ...]
    children_with_multiple_parents: dict[str, tuple[str, ...]]
    self_loops: int
    empty_frame_ids: int
    non_unit_quaternions: int


class TfAnalyzer:
    """Collect parent->child pairs from every TFMessage topic."""

    kind = "tf"

    def __init__(self) -> None:
        self.messages = 0
        self.transforms = 0
        self.topics: set[str] = set()
        self.edges: dict[tuple[str, str], dict[str, Any]] = {}
        self.self_loops = 0
        self.empty = 0
        self.bad_q = 0

    def add(self, topic: str, log_ns: int, msg: Any) -> None:
        self.messages += 1
        self.topics.add(topic)
        for tr in msg.transforms:
            self.transforms += 1
            parent, child = str(tr.header.frame_id), str(tr.child_frame_id)
            if not parent or not child:
                self.empty += 1
            if parent == child:
                self.self_loops += 1
            err = abs(quaternion_norm(tr.transform.rotation) - 1.0)
            if not math.isfinite(err) or err > QUAT_TOLERANCE:
                self.bad_q += 1
            e = self.edges.get((parent, child))
            if e is None:
                e = self.edges[(parent, child)] = {
                    "topics": set(), "n": 0,
                    "acc": TimestampAccumulator("header_time", "log-time order")}
            e["topics"].add(topic)
            e["n"] += 1
            st = stamp_ns(tr.header.stamp)
            if st:
                e["acc"].add(st)

    def finalize(self) -> tuple[TfSummary | None, list[Issue]]:
        if not self.messages:
            return None, []
        edges = []
        parents: dict[str, set[str]] = {}
        for (p, c), e in sorted(self.edges.items()):
            st = e["acc"].finalize(GapRule(factor=None))
            static = all(t.rstrip("/").endswith("tf_static") for t in e["topics"])
            edges.append(TfEdge(p, c, tuple(sorted(e["topics"])), e["n"], static, st.first_ns,
                                st.last_ns, None if static else st.median_rate_hz,
                                None if static else st.max_period_ns))
            parents.setdefault(c, set()).add(p)
        multi = {c: tuple(sorted(ps)) for c, ps in sorted(parents.items()) if len(ps) > 1}
        frames = sorted({f for pc in self.edges for f in pc})
        roots = tuple(f for f in frames if f not in parents)
        s = TfSummary(self.kind, tuple(sorted(self.topics)), self.messages, self.transforms,
                      tuple(frames), roots, tuple(edges), multi, self.self_loops, self.empty,
                      self.bad_q)
        issues = []
        for child, ps in multi.items():
            issues.append(Issue(Severity.WARNING, "tf_multiple_parents",
                                f"Frame {child!r} has several parents in the observed data: "
                                f"{', '.join(ps)}.", None))
        if len(roots) > 1:
            issues.append(Issue(Severity.INFO, "tf_multiple_roots",
                                f"The observed TF data forms {len(roots)} trees (roots: "
                                f"{', '.join(roots)}).", None))
        if self.self_loops:
            issues.append(Issue(Severity.WARNING, "tf_self_loop",
                                f"{self.self_loops} transform(s) have parent == child.", None))
        if self.empty:
            issues.append(Issue(Severity.WARNING, "tf_empty_frame_id",
                                f"{self.empty} transform(s) have an empty frame id.", None))
        if self.bad_q:
            issues.append(Issue(Severity.WARNING, "non_unit_quaternion",
                                f"{self.bad_q} TF rotation(s) are not unit quaternions.", None))
        return s, issues


ANALYZERS: dict[str, type[Analyzer]] = {
    "nav_msgs/msg/Odometry": OdometryAnalyzer,
    "sensor_msgs/msg/Imu": ImuAnalyzer,
    "sensor_msgs/msg/LaserScan": LaserScanAnalyzer,
    "sensor_msgs/msg/JointState": JointStateAnalyzer,
    "sensor_msgs/msg/Image": PayloadAnalyzer,
    "sensor_msgs/msg/CompressedImage": PayloadAnalyzer,
    "sensor_msgs/msg/PointCloud2": PayloadAnalyzer,
    "sensor_msgs/msg/CameraInfo": PayloadAnalyzer,
}
TF_TYPES = frozenset({"tf2_msgs/msg/TFMessage"})

