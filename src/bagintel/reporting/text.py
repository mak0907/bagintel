"""Plain-text formatting shared by the terminal, Markdown and HTML outputs."""

from __future__ import annotations

import math
from typing import Any


def fmt_float(v: float | None, fmt: str = "{:.2f}") -> str:
    return "-" if v is None else fmt.format(v)


def fmt_ms(ns: float | None) -> str:
    """Nanoseconds as milliseconds with two decimals."""
    return "-" if ns is None else f"{ns / 1e6:.2f}"


def fmt_stats(s: Any, unit: str = "", fmt: str = "{:.4g}") -> str:
    """``mean ± std [min, max]`` of a ``Stats``."""
    if s is None or not s.count:
        return "n/a"
    return (f"mean {fmt.format(s.mean)} ± {fmt.format(s.std)} "
            f"[{fmt.format(s.min)}, {fmt.format(s.max)}]{unit}")


_st = fmt_stats
_f = fmt_float


def sensor_lines(s: Any) -> list[str]:
    """Human-readable lines for one sensor summary (any ``kind``)."""
    lines: list[str] = []
    if s.kind == "odometry":
        d, ds = s.displacement_odom_frame, s.displacement_start_frame
        lines.append(f"frames: {', '.join(s.frame_ids)} -> {', '.join(s.child_frame_ids)}")
        if d and ds:
            lines.append(f"path length (xy): {s.path_length_xy_m:.3f} m; net change "
                         f"in start frame: forward {ds['forward_m'] * 100:+.1f} cm, left "
                         f"{ds['left_m'] * 100:+.1f} cm, yaw "
                         f"{math.degrees(ds['dyaw_rad']):+.2f}°")
            lines.append(f"net yaw (unwrapped) {math.degrees(s.net_yaw_change_rad):+.1f}°, "
                         f"total rotation {math.degrees(s.total_abs_rotation_rad):.1f}°; "
                         f"start ({s.start_pose.x:.3f}, {s.start_pose.y:.3f}) m, end "
                         f"({s.end_pose.x:.3f}, {s.end_pose.y:.3f}) m")
        lines.append(f"speed |v_xy|: {_st(s.linear_speed_xy, ' m/s')}")
        lines.append(f"angular.z: {_st(s.angular_z, ' rad/s')}")
        lines.append(f"z: {_st(s.z, ' m')}; non-unit quaternions: {s.non_unit_quaternions}")
    elif s.kind == "imu":
        for name, block in (("angular_velocity [rad/s]", s.angular_velocity),
                            ("linear_acceleration [m/s²]", s.linear_acceleration)):
            lines.append(f"{name}:")
            lines.extend(f"  {a}: {_st(v)}" for a, v in block.items())
        lines.append(f"|linear_acceleration|: {_st(s.linear_acceleration_norm, ' m/s²')}")
        lines.append(f"orientation provided in {s.orientation_provided_messages:,} of "
                     f"{s.messages:,} messages")
    elif s.kind == "laser_scan":
        if s.angle_min_rad is not None:
            lines.append(f"angles {math.degrees(s.angle_min_rad):.2f}° .. "
                         f"{math.degrees(s.angle_max_rad):.2f}° step "
                         f"{math.degrees(s.angle_increment_rad):.4f}°; range "
                         f"{s.range_min_m:g} .. {s.range_max_m:g} m")
        lines.append(f"beams {s.beams_min}..{s.beams_max} (expected {s.expected_beams}); "
                     f"valid {_f(100 * s.valid_ratio if s.valid_ratio is not None else None)}"
                     f"% of {s.ranges_total:,} ranges")
        lines.append(f"+inf {s.ranges_pos_inf:,}  -inf {s.ranges_neg_inf:,}  NaN "
                     f"{s.ranges_nan:,}  <min {s.ranges_below_min:,}  >max "
                     f"{s.ranges_above_max:,}")
        lines.append(f"valid range: {_st(s.valid_range_m, ' m')}")
    elif s.kind == "joint_state":
        lines.append(f"joints: {', '.join(s.joint_names) or 'none'}")
        lines.append(f"messages with position {s.messages_with_position:,}, velocity "
                     f"{s.messages_with_velocity:,}, effort {s.messages_with_effort:,} "
                     f"(of {s.messages:,})")
        for name, j in list(s.joints.items())[:8]:
            lines.append(f"  {name}: position {_st(j.position)}")
    elif s.kind == "payload":
        lines.append(f"{s.message_type}: " + "; ".join(
            f"{k} ({v:,})" for k, v in list(s.variants.items())[:4]))
        if s.payload_bytes.count:
            lines.append(f"payload bytes: {_st(s.payload_bytes, '', '{:.0f}')}")
        if s.inconsistent_messages:
            lines.append(f"inconsistent: {s.inconsistent_messages:,} ({s.inconsistency})")
    return lines


def tf_lines(tf: Any, max_dynamic: int = 12) -> list[str]:
    """Summary of a ``TfSummary``: counts, roots, dynamic pairs, multiple parents."""
    head = (f"{tf.transforms:,} transforms on {', '.join(tf.topics)}; {len(tf.edges)} "
            f"parent->child pairs, {len(tf.frames)} frames; root(s): "
            f"{', '.join(tf.roots) or 'none'}")
    lines = [head]
    dynamic = sorted((e for e in tf.edges if not e.static), key=lambda e: (e.parent, e.child))
    statics = sorted((e for e in tf.edges if e.static), key=lambda e: (e.parent, e.child))
    if statics:
        lines.append("static: " + ", ".join(f"{e.parent} -> {e.child}" for e in statics))
    for e in dynamic[:max_dynamic]:
        rate = "n/a" if e.median_rate_hz is None else f"{e.median_rate_hz:.2f} Hz"
        lines.append(f"dynamic: {e.parent} -> {e.child}: {rate} ({', '.join(e.topics)})")
    if len(dynamic) > max_dynamic:
        lines.append(f"... {len(dynamic) - max_dynamic} more dynamic pairs")
    for child, parents in tf.children_with_multiple_parents.items():
        lines.append(f"multiple parents: {child} <- {', '.join(parents)}")
    return lines
