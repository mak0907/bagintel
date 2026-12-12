"""Generate small, deterministic, redistributable ROS 2 bag fixtures.

The fixtures cover the Milestone 0 compatibility matrix:

* ``jazzy_sqlite``       rosbag2 v9 SQLite bag with embedded message definitions
* ``jazzy_mcap``         rosbag2 v9 MCAP bag with embedded ``ros2msg`` schemas
* ``foxy_sqlite``        rosbag2 v4 (Foxy-era) SQLite bag, no embedded definitions
* ``custom_sqlite``      Foxy-style bag with a custom message type and no definitions
* ``split_sqlite``       one logical bag stored in two ``.db3`` files
* ``mcap_no_schema``     standalone MCAP file whose channel has no schema
* ``truncated_mcap``     MCAP file cut off mid-stream
* ``mixed_mcap``         v9 MCAP: /odom embeds its definition, /battery (custom type) only
                         records its type hash. ``CUSTOM_MSG_DEFS_WRONG`` holds a definition
                         that does not match that hash.
* ``timing_mcap``        v9 MCAP with known timing defects for golden rate tests
* ``sensors_mcap``       v9 MCAP with known sensor content and defects for golden
                         Milestone 3 tests (see ``write_sensors_mcap``).
* ``sync_mcap``          v9 MCAP with known timestamp offsets for golden sync tests
                         (see ``sync_*`` functions).
* ``mcap_unknown_encoding.mcap``  single MCAP as written by the ROS 2 recorder for service
                         events: one schema with encoding "unknown"; plus /big
                         (std_msgs/UInt64 = 2**64 - 1) and /chatter (String).
* ``robot_ns_mcap``, ``robot_zstd_file_sqlite``, ``robot_zstd_message_sqlite``
                         a different "robot": namespaced topics, PointCloud2, BatteryState
                         (NaN = unmeasured), /rosout; plain and zstd-compressed
                         (see ``write_generic_robot``).

No ROS installation is needed: messages are serialized with ``rosbags``.

Usage::

    python scripts/generate_fixtures.py tests/fixtures/generated
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path

from mcap.writer import Writer as McapWriter
from rosbags.rosbag2 import CompressionFormat, CompressionMode, StoragePlugin, Writer
from rosbags.typesys import Stores, get_types_from_msg, get_typestore

BASE_NS = 1_700_000_000_000_000_000
ODOM_PERIOD_NS = 100_000_000  # 10 Hz
IMU_PERIOD_NS = 10_000_000  # 100 Hz
N_ODOM = 20
N_IMU = 200

CUSTOM_TYPE = "my_robot_msgs/msg/Battery"
CUSTOM_MSG_DEF = "std_msgs/Header header\nfloat32 voltage\nuint8 percent\n"


def _stamp(ts, t_ns: int):
    Time = ts.types["builtin_interfaces/msg/Time"]
    return Time(sec=t_ns // 1_000_000_000, nanosec=t_ns % 1_000_000_000)


def _header(ts, t_ns: int, frame: str):
    return ts.types["std_msgs/msg/Header"](stamp=_stamp(ts, t_ns), frame_id=frame)


def odom_messages(ts) -> Iterator[tuple[int, object]]:
    """Odometry moving along +x at 0.1 m/s; header time lags log time by 2 ms."""
    import numpy as np

    T = ts.types
    for i in range(N_ODOM):
        t = BASE_NS + i * ODOM_PERIOD_NS
        msg = T["nav_msgs/msg/Odometry"](
            header=_header(ts, t - 2_000_000, "odom"),
            child_frame_id="base_link",
            pose=T["geometry_msgs/msg/PoseWithCovariance"](
                pose=T["geometry_msgs/msg/Pose"](
                    position=T["geometry_msgs/msg/Point"](x=0.01 * i, y=0.0, z=0.0),
                    orientation=T["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=0.0, w=1.0),
                ),
                covariance=np.zeros(36, dtype=np.float64),
            ),
            twist=T["geometry_msgs/msg/TwistWithCovariance"](
                twist=T["geometry_msgs/msg/Twist"](
                    linear=T["geometry_msgs/msg/Vector3"](x=0.1, y=0.0, z=0.0),
                    angular=T["geometry_msgs/msg/Vector3"](x=0.0, y=0.0, z=0.0),
                ),
                covariance=np.zeros(36, dtype=np.float64),
            ),
        )
        yield t, msg


def imu_messages(ts) -> Iterator[tuple[int, object]]:
    import numpy as np

    T = ts.types
    V = T["geometry_msgs/msg/Vector3"]
    for i in range(N_IMU):
        t = BASE_NS + i * IMU_PERIOD_NS
        msg = T["sensor_msgs/msg/Imu"](
            header=_header(ts, t, "imu"),
            orientation=T["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=0.0, w=1.0),
            orientation_covariance=np.zeros(9, dtype=np.float64),
            angular_velocity=V(x=0.0, y=0.0, z=0.5),
            angular_velocity_covariance=np.zeros(9, dtype=np.float64),
            linear_acceleration=V(x=0.0, y=0.0, z=9.81),
            linear_acceleration_covariance=np.zeros(9, dtype=np.float64),
        )
        yield t, msg


def write_rosbag2(out: Path, plugin: StoragePlugin, store: Stores) -> None:
    """Write a modern (v9) bag with embedded definitions via the rosbags writer."""
    ts = get_typestore(store)
    with Writer(out, version=9, storage_plugin=plugin) as w:
        c_odom = w.add_connection("/odom", "nav_msgs/msg/Odometry", typestore=ts)
        c_imu = w.add_connection("/imu", "sensor_msgs/msg/Imu", typestore=ts)
        for t, m in odom_messages(ts):
            w.write(c_odom, t, ts.serialize_cdr(m, "nav_msgs/msg/Odometry"))
        for t, m in imu_messages(ts):
            w.write(c_imu, t, ts.serialize_cdr(m, "sensor_msgs/msg/Imu"))


FOXY_METADATA = """rosbag2_bagfile_information:
  version: 4
  storage_identifier: sqlite3
  relative_file_paths:
{files}
  duration:
    nanoseconds: {duration}
  starting_time:
    nanoseconds_since_epoch: {start}
  message_count: {count}
  topics_with_message_count:
{topics}
  compression_format: ""
  compression_mode: ""
"""

FOXY_TOPIC = """    - topic_metadata:
        name: {name}
        type: {type}
        serialization_format: cdr
        offered_qos_profiles: ""
      message_count: {count}
"""

FOXY_SCHEMA = """
CREATE TABLE schema(schema_version INTEGER PRIMARY KEY, ros_distro TEXT NOT NULL);
CREATE TABLE topics(id INTEGER PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL,
                    serialization_format TEXT NOT NULL, offered_qos_profiles TEXT NOT NULL);
CREATE TABLE messages(id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL,
                      timestamp INTEGER NOT NULL, data BLOB NOT NULL);
CREATE INDEX timestamp_idx ON messages (timestamp ASC);
"""


def write_foxy_style(out: Path, streams: list[tuple[str, str, list[tuple[int, bytes]]]],
                     n_files: int = 1) -> None:
    """Hand-build a Foxy-era (metadata v4) SQLite bag without message definitions.

    ``streams`` is a list of ``(topic, msgtype, [(timestamp_ns, cdr_bytes), ...])``.
    With ``n_files > 1`` messages are split by time across several ``.db3`` files.
    """
    out.mkdir(parents=True)
    all_msgs = sorted(
        ((t, tid, data) for tid, (_, _, msgs) in enumerate(streams, start=1) for t, data in msgs)
    )
    chunk = -(-len(all_msgs) // n_files)
    names = []
    for k in range(n_files):
        name = f"{out.name}_{k}.db3"
        names.append(name)
        con = sqlite3.connect(out / name)
        con.executescript(FOXY_SCHEMA)
        con.execute("INSERT INTO schema VALUES (3, 'foxy')")
        for tid, (topic, msgtype, _) in enumerate(streams, start=1):
            con.execute("INSERT INTO topics VALUES (?, ?, ?, 'cdr', '')", (tid, topic, msgtype))
        con.executemany(
            "INSERT INTO messages(topic_id, timestamp, data) VALUES (?, ?, ?)",
            [(tid, t, d) for t, tid, d in all_msgs[k * chunk:(k + 1) * chunk]],
        )
        con.commit()
        con.close()
    start = all_msgs[0][0]
    (out / "metadata.yaml").write_text(FOXY_METADATA.format(
        files="".join(f"    - {n}\n" for n in names),
        duration=all_msgs[-1][0] - start,
        start=start,
        count=len(all_msgs),
        topics="".join(FOXY_TOPIC.format(name=tp, type=ty, count=len(m)) for tp, ty, m in streams),
    ))


def standard_streams(ts) -> list[tuple[str, str, list[tuple[int, bytes]]]]:
    return [
        ("/odom", "nav_msgs/msg/Odometry",
         [(t, bytes(ts.serialize_cdr(m, "nav_msgs/msg/Odometry"))) for t, m in odom_messages(ts)]),
        ("/imu", "sensor_msgs/msg/Imu",
         [(t, bytes(ts.serialize_cdr(m, "sensor_msgs/msg/Imu"))) for t, m in imu_messages(ts)]),
    ]


def custom_streams(ts) -> list[tuple[str, str, list[tuple[int, bytes]]]]:
    ts.register(get_types_from_msg(CUSTOM_MSG_DEF, CUSTOM_TYPE))
    Battery = ts.types[CUSTOM_TYPE]
    msgs = []
    for i in range(10):
        t = BASE_NS + i * 1_000_000_000
        m = Battery(header=_header(ts, t, "base_link"), voltage=16.0 - 0.01 * i, percent=90 - i)
        msgs.append((t, bytes(ts.serialize_cdr(m, CUSTOM_TYPE))))
    return [("/battery", CUSTOM_TYPE, msgs)]


def write_mixed_mcap(out: Path) -> None:
    """Embedded definition for /odom, none for the custom /battery type (hash only)."""
    ts = get_typestore(Stores.ROS2_JAZZY)
    (_, _, battery), = custom_streams(ts)
    with Writer(out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        c_odom = w.add_connection("/odom", "nav_msgs/msg/Odometry", typestore=ts)
        c_bat = w.add_connection("/battery", CUSTOM_TYPE, msgdef="",
                                 rihs01=ts.hash_rihs01(CUSTOM_TYPE))
        for t, m in odom_messages(ts):
            w.write(c_odom, t, ts.serialize_cdr(m, "nav_msgs/msg/Odometry"))
        for t, data in battery:
            w.write(c_bat, t, data)


MS = 1_000_000
LATE_HEADER_TYPE = "my_robot_msgs/msg/LateHeader"
LATE_HEADER_DEF = "uint8 id\nstd_msgs/Header header\n"


def timing_steady() -> list[tuple[int, int]]:
    """/steady: 50 msgs at exactly 10 Hz, header = log - 1 ms. Returns (log, header)."""
    return [(BASE_NS + i * 100 * MS, BASE_NS + i * 100 * MS - MS) for i in range(50)]


def timing_jitter_gap() -> list[tuple[int, int]]:
    """/jitter_gap: 40 msgs at 50 Hz; msg 10 is written twice (duplicate log time);
    +500 ms extra between msgs 29 and 30 (one 520 ms gap). header = log."""
    out = []
    for i in range(40):
        t = BASE_NS + i * 20 * MS + (500 * MS if i >= 30 else 0)
        out.append((t, t))
        if i == 10:
            out.append((t, t))
    return out


def timing_header_glitches() -> list[tuple[int, int]]:
    """/header_glitches: 20 msgs at 20 Hz log time. Header = log except:
    msg 5 repeats msg 4's stamp, msg 10 is 80 ms early (30 ms backward), msg 15 is 0."""
    out = []
    for i in range(20):
        log = BASE_NS + i * 50 * MS
        hdr = log
        if i == 5:
            hdr = BASE_NS + 4 * 50 * MS
        elif i == 10:
            hdr = log - 80 * MS
        elif i == 15:
            hdr = 0
        out.append((log, hdr))
    return out


def write_timing_mcap(out: Path) -> None:
    ts = get_typestore(Stores.ROS2_JAZZY)
    ts.register(get_types_from_msg(LATE_HEADER_DEF, LATE_HEADER_TYPE))
    T = ts.types
    point = "geometry_msgs/msg/PointStamped"

    def pt(hdr_ns: int, frame: str):
        return T[point](header=_header(ts, hdr_ns, frame), point=T["geometry_msgs/msg/Point"](
            x=0.0, y=0.0, z=0.0))

    msgs: list[tuple[int, str, str, object]] = []
    for name, rows in (("/steady", timing_steady()), ("/jitter_gap", timing_jitter_gap()),
                       ("/header_glitches", timing_header_glitches())):
        msgs += [(log, name, point, pt(hdr, "map")) for log, hdr in rows]
    msgs += [(BASE_NS + i * 1_000 * MS, "/no_header", "std_msgs/msg/String",
              T["std_msgs/msg/String"](data=f"m{i}")) for i in range(10)]
    msgs += [(BASE_NS, "/single", point, pt(BASE_NS, "map"))]
    msgs += [(BASE_NS + i * 1_000 * MS, "/late_header", LATE_HEADER_TYPE,
              T[LATE_HEADER_TYPE](id=i, header=_header(ts, BASE_NS + i * 1_000 * MS, "base")))
             for i in range(5)]
    with Writer(out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        conns = {}
        for _, topic, msgtype, _ in msgs:
            if topic not in conns:
                conns[topic] = w.add_connection(topic, msgtype, typestore=ts)
        for log, topic, msgtype, m in sorted(msgs, key=lambda x: x[0]):
            w.write(conns[topic], log, ts.serialize_cdr(m, msgtype))


def _quat_yaw(T, yaw: float):
    import math

    return T["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=math.sin(yaw / 2),
                                             w=math.cos(yaw / 2))


def write_sensors_mcap(out: Path) -> None:
    """Known content (all expected values are asserted in tests/integration/test_analyze.py).

    /odom   30 msgs @10 Hz: start (1, 2) facing +y (yaw 90 deg); 20 steps of 5 cm along +y
            at 0.5 m/s, then 9 steps of +10 deg in place at (1, 3). End yaw 180 deg.
    /imu    10 msgs: gyro (0, 0, 0.5); accel (0, 0, 9.81) but msg 3 accel.x = NaN;
            orientation provided (cov[0] != -1) in msgs 5..9; msg 7 quaternion norm 0.9.
    /scan   3 scans over -90..+90 deg step 45 deg (5 beams expected), range 0.1..10 m.
    /joint_states 4 msgs with a length mismatch, a duplicated name and a changed name set.
    /tf, /tf_static  frame 'base' has two parents (odom and world).
    /image  2 msgs, the second with len(data) != step * height.
    /cloud  1 consistent PointCloud2.  /camera_info 1 msg with K all zero.
    /empty_frame  PointStamped with empty frame_id.  /nan_point  PointStamped with x = NaN.
    """
    import math

    import numpy as np

    ts = get_typestore(Stores.ROS2_JAZZY)
    T = ts.types
    V = T["geometry_msgs/msg/Vector3"]
    msgs: list[tuple[int, str, str, object]] = []

    def add(t: int, topic: str, msgtype: str, m: object) -> None:
        msgs.append((t, topic, msgtype, m))

    for i in range(30):
        t = BASE_NS + i * 100 * MS
        if i <= 20:
            x, y, yaw, vx, wz = 1.0, 2.0 + 0.05 * i, math.pi / 2, 0.5, 0.0
        else:
            x, y, yaw, vx, wz = 1.0, 3.0, math.radians(90 + 10 * (i - 20)), 0.0, math.radians(100)
        add(t, "/odom", "nav_msgs/msg/Odometry", T["nav_msgs/msg/Odometry"](
            header=_header(ts, t, "odom"), child_frame_id="base",
            pose=T["geometry_msgs/msg/PoseWithCovariance"](
                pose=T["geometry_msgs/msg/Pose"](
                    position=T["geometry_msgs/msg/Point"](x=x, y=y, z=0.0),
                    orientation=_quat_yaw(T, yaw)),
                covariance=np.zeros(36)),
            twist=T["geometry_msgs/msg/TwistWithCovariance"](
                twist=T["geometry_msgs/msg/Twist"](linear=V(x=vx, y=0.0, z=0.0),
                                                   angular=V(x=0.0, y=0.0, z=wz)),
                covariance=np.zeros(36))))

    for i in range(10):
        t = BASE_NS + i * 10 * MS
        cov = np.zeros(9)
        if i < 5:
            cov[0] = -1.0
        q = T["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=0.0, w=0.9 if i == 7 else 1.0)
        add(t, "/imu", "sensor_msgs/msg/Imu", T["sensor_msgs/msg/Imu"](
            header=_header(ts, t, "imu"), orientation=q, orientation_covariance=cov,
            angular_velocity=V(x=0.0, y=0.0, z=0.5), angular_velocity_covariance=np.zeros(9),
            linear_acceleration=V(x=math.nan if i == 3 else 0.0, y=0.0, z=9.81),
            linear_acceleration_covariance=np.zeros(9)))

    inf, nan = math.inf, math.nan
    scans = [([1.0, 2.0, inf, nan, 0.05], []),
             ([1.0, 1.0, 1.0, 1.0, 1.0], [1.0, 2.0, 3.0]),
             ([-inf, 20.0, 3.0, 3.0], [])]
    for i, (ranges, inten) in enumerate(scans):
        t = BASE_NS + i * 125 * MS
        add(t, "/scan", "sensor_msgs/msg/LaserScan", T["sensor_msgs/msg/LaserScan"](
            header=_header(ts, t, "laser"), angle_min=-math.pi / 2, angle_max=math.pi / 2,
            angle_increment=math.pi / 4, time_increment=0.0, scan_time=0.125, range_min=0.1,
            range_max=10.0, ranges=np.array(ranges, dtype=np.float32),
            intensities=np.array(inten, dtype=np.float32)))

    joints = [(["a", "b"], [0.1, 0.2], []), (["a", "b"], [0.3, 0.4], [1.0]),
              (["a", "a"], [0.5, 0.6], []), (["a", "b", "c"], [0.7, 0.8, 0.9], [])]
    for i, (names, pos, vel) in enumerate(joints):
        t = BASE_NS + i * 100 * MS
        add(t, "/joint_states", "sensor_msgs/msg/JointState", T["sensor_msgs/msg/JointState"](
            header=_header(ts, t, ""), name=names, position=np.array(pos),
            velocity=np.array(vel), effort=np.array([], dtype=np.float64)))

    def tfs(t: int, pairs: list[tuple[str, str]]):
        return T["tf2_msgs/msg/TFMessage"](transforms=[
            T["geometry_msgs/msg/TransformStamped"](
                header=_header(ts, t, p), child_frame_id=c,
                transform=T["geometry_msgs/msg/Transform"](
                    translation=V(x=0.0, y=0.0, z=0.0),
                    rotation=T["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=0.0, w=1.0)))
            for p, c in pairs])

    for i in range(3):
        t = BASE_NS + i * 100 * MS
        pairs = [("map", "odom"), ("odom", "base")] + ([("world", "base")] if i == 2 else [])
        add(t, "/tf", "tf2_msgs/msg/TFMessage", tfs(t, pairs))
    add(BASE_NS, "/tf_static", "tf2_msgs/msg/TFMessage", tfs(BASE_NS, [("base", "laser")]))

    for i, n in enumerate((8, 6)):
        t = BASE_NS + i * 100 * MS
        add(t, "/image", "sensor_msgs/msg/Image", T["sensor_msgs/msg/Image"](
            header=_header(ts, t, "cam"), height=2, width=4, encoding="mono8", is_bigendian=0,
            step=4, data=np.zeros(n, dtype=np.uint8)))
    F = T["sensor_msgs/msg/PointField"]
    add(BASE_NS, "/cloud", "sensor_msgs/msg/PointCloud2", T["sensor_msgs/msg/PointCloud2"](
        header=_header(ts, BASE_NS, "laser"), height=1, width=2,
        fields=[F(name=k, offset=4 * j, datatype=7, count=1) for j, k in enumerate("xyz")],
        is_bigendian=False, point_step=12, row_step=24, data=np.zeros(24, dtype=np.uint8),
        is_dense=True))
    add(BASE_NS, "/camera_info", "sensor_msgs/msg/CameraInfo", T["sensor_msgs/msg/CameraInfo"](
        header=_header(ts, BASE_NS, "cam"), height=2, width=4, distortion_model="plumb_bob",
        d=np.zeros(5), k=np.zeros(9), r=np.zeros(9), p=np.zeros(12), binning_x=0, binning_y=0,
        roi=T["sensor_msgs/msg/RegionOfInterest"](x_offset=0, y_offset=0, height=0, width=0,
                                                   do_rectify=False)))
    point = "geometry_msgs/msg/PointStamped"
    P = T["geometry_msgs/msg/Point"]
    add(BASE_NS, "/empty_frame", point, T[point](header=_header(ts, BASE_NS, ""),
                                                  point=P(x=1.0, y=2.0, z=3.0)))
    add(BASE_NS, "/nan_point", point, T[point](header=_header(ts, BASE_NS, "map"),
                                                point=P(x=math.nan, y=0.0, z=0.0)))

    with Writer(out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        conns = {}
        for _, topic, msgtype, _ in msgs:
            if topic not in conns:
                conns[topic] = w.add_connection(topic, msgtype, typestore=ts)
        for t, topic, msgtype, m in sorted(msgs, key=lambda x: (x[0], x[1])):
            w.write(conns[topic], t, ts.serialize_cdr(m, msgtype))


SYNC_LATENCY_NS = 2 * MS  # /tgt_a log time = header time + 2 ms


def sync_ref() -> list[tuple[int, int]]:
    """/ref: 20 msgs at 10 Hz; (log, header) with header = log."""
    return [(BASE_NS + k * 100 * MS,) * 2 for k in range(20)]


def sync_tgt_a() -> list[tuple[int, int]]:
    """/tgt_a: one message per reference k; header = ref + 5 ms (k even) or - 7 ms (k odd),
    except k = 10 missing and k = 15 at + 30 ms. log = header + 2 ms."""
    out = []
    for k in range(20):
        if k == 10:
            continue
        off = 30 if k == 15 else (5 if k % 2 == 0 else -7)
        hdr = BASE_NS + k * 100 * MS + off * MS
        out.append((hdr + SYNC_LATENCY_NS, hdr))
    return out


def sync_tgt_slow() -> list[tuple[int, int]]:
    """/tgt_slow: 10 msgs at 5 Hz, at 50 ms after every even reference; header = log."""
    return [(BASE_NS + k * 200 * MS + 50 * MS,) * 2 for k in range(10)]


def sync_zero_hdr() -> list[tuple[int, int]]:
    """/zero_hdr: 10 Hz, header = log except k = 3, 6 -> 0 and k = 8 -> 150 ms early."""
    out = []
    for k in range(10):
        log = BASE_NS + k * 100 * MS
        hdr = 0 if k in (3, 6) else (log - 150 * MS if k == 8 else log)
        out.append((log, hdr))
    return out


def write_sync_mcap(out: Path) -> None:
    ts = get_typestore(Stores.ROS2_JAZZY)
    T = ts.types
    point = "geometry_msgs/msg/PointStamped"
    P = T["geometry_msgs/msg/Point"]
    msgs = []
    for topic, rows in (("/ref", sync_ref()), ("/tgt_a", sync_tgt_a()),
                        ("/tgt_slow", sync_tgt_slow()), ("/zero_hdr", sync_zero_hdr())):
        msgs += [(log, topic, point, T[point](header=_header(ts, hdr, "map"),
                                              point=P(x=0.0, y=0.0, z=0.0)))
                 for log, hdr in rows]
    msgs += [(BASE_NS + k * 100 * MS + MS, "/no_hdr", "std_msgs/msg/String",
              T["std_msgs/msg/String"](data=str(k))) for k in range(20)]
    with Writer(out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        conns = {}
        for _, topic, msgtype, _ in msgs:
            if topic not in conns:
                conns[topic] = w.add_connection(topic, msgtype, typestore=ts)
        for t, topic, msgtype, m in sorted(msgs, key=lambda x: (x[0], x[1])):
            w.write(conns[topic], t, ts.serialize_cdr(m, msgtype))


def write_mcap_no_schema(out: Path) -> None:
    with out.open("wb") as f:
        w = McapWriter(f)
        w.start(profile="ros2", library="bagintel-fixtures")
        ch = w.register_channel("/opaque", message_encoding="cdr", schema_id=0)
        for i in range(5):
            t = BASE_NS + i * ODOM_PERIOD_NS
            w.add_message(ch, log_time=t, publish_time=t, data=b"\x00\x01\x00\x00" + bytes([i]) * 4)
        w.finish()


UINT64_MAX = 2**64 - 1


def write_mcap_unknown_encoding(out: Path) -> None:
    ts = get_typestore(Stores.ROS2_JAZZY)
    T = ts.types
    with out.open("wb") as f:
        w = McapWriter(f)
        w.start(profile="ros2", library="bagintel-fixtures")
        s_str = w.register_schema("std_msgs/msg/String", "ros2msg", b"string data")
        s_u64 = w.register_schema("std_msgs/msg/UInt64", "ros2msg", b"uint64 data")
        s_evt = w.register_schema("example_interfaces/srv/AddTwoInts_Event", "unknown", b"")
        c_str = w.register_channel("/chatter", "cdr", s_str)
        c_u64 = w.register_channel("/big", "cdr", s_u64)
        c_evt = w.register_channel("/add/_service_event", "cdr", s_evt)
        for i in range(5):
            t = BASE_NS + i * ODOM_PERIOD_NS
            w.add_message(c_str, log_time=t, publish_time=t, data=bytes(ts.serialize_cdr(
                T["std_msgs/msg/String"](data=f"hi {i}"), "std_msgs/msg/String")))
            w.add_message(c_u64, log_time=t + 1, publish_time=t + 1, data=bytes(
                ts.serialize_cdr(T["std_msgs/msg/UInt64"](data=UINT64_MAX - i),
                                 "std_msgs/msg/UInt64")))
            w.add_message(c_evt, log_time=t + 2, publish_time=t + 2,
                          data=b"\x00\x01\x00\x00" + bytes(8))
        w.finish()


N_ROBOT = 50
ROBOT_ODOM = "/robot1/odometry/filtered"


def generic_robot_messages(ts) -> list[tuple[int, str, str, object]]:
    """50 x 20 Hz: circular odometry, a 4-point cloud, a battery with unmeasured fields."""
    import math

    import numpy as np

    T = ts.types
    out = []
    for i in range(N_ROBOT):
        t = BASE_NS + i * 50 * MS
        a = i / 10
        out.append((t, ROBOT_ODOM, "nav_msgs/msg/Odometry", T["nav_msgs/msg/Odometry"](
            header=_header(ts, t, "robot1/odom"), child_frame_id="robot1/base_link",
            pose=T["geometry_msgs/msg/PoseWithCovariance"](pose=T["geometry_msgs/msg/Pose"](
                position=T["geometry_msgs/msg/Point"](x=math.cos(a), y=math.sin(a), z=0.0),
                orientation=T["geometry_msgs/msg/Quaternion"](x=0.0, y=0.0, z=0.0, w=1.0)),
                covariance=np.zeros(36)),
            twist=T["geometry_msgs/msg/TwistWithCovariance"](twist=T["geometry_msgs/msg/Twist"](
                linear=T["geometry_msgs/msg/Vector3"](x=0.1, y=0.0, z=0.0),
                angular=T["geometry_msgs/msg/Vector3"](x=0.0, y=0.0, z=0.1)),
                covariance=np.zeros(36)))))
        F = T["sensor_msgs/msg/PointField"]
        out.append((t + MS, "/robot1/lidar/points", "sensor_msgs/msg/PointCloud2",
                    T["sensor_msgs/msg/PointCloud2"](
                        header=_header(ts, t, "robot1/lidar"), height=1, width=4,
                        fields=[F(name=n, offset=o, datatype=7, count=1)
                                for n, o in (("x", 0), ("y", 4), ("z", 8), ("intensity", 12))],
                        is_bigendian=False, point_step=16, row_step=64,
                        data=np.zeros(64, dtype=np.uint8), is_dense=True)))
        out.append((t + 2 * MS, "/robot1/battery_state", "sensor_msgs/msg/BatteryState",
                    T["sensor_msgs/msg/BatteryState"](
                        header=_header(ts, t, ""), voltage=12.0, temperature=math.nan,
                        current=math.nan, charge=math.nan, capacity=math.nan,
                        design_capacity=2.0, percentage=0.5, power_supply_status=0,
                        power_supply_health=0, power_supply_technology=0, present=True,
                        cell_voltage=np.array([4.0, math.nan, 4.0], np.float32),
                        cell_temperature=np.array([], np.float32), location="slot0",
                        serial_number="")))
        out.append((t + 3 * MS, "/rosout", "rcl_interfaces/msg/Log", T["rcl_interfaces/msg/Log"](
            stamp=_stamp(ts, t), level=20, name="node", msg=f"tick {i}", file="f.cpp",
            function="fn", line=1)))
    return out


def write_generic_robot(out: Path, plugin: StoragePlugin,
                        compression: CompressionMode | None = None) -> None:
    ts = get_typestore(Stores.ROS2_JAZZY)
    w = Writer(out, version=9, storage_plugin=plugin)
    if compression is not None:
        w.set_compression(compression, CompressionFormat.ZSTD)
    with w:
        conns = {}
        for t, topic, msgtype, m in generic_robot_messages(ts):
            if topic not in conns:
                conns[topic] = w.add_connection(topic, msgtype, typestore=ts)
            w.write(conns[topic], t, ts.serialize_cdr(m, msgtype))


def main(dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    write_rosbag2(dest / "jazzy_sqlite", StoragePlugin.SQLITE3, Stores.ROS2_JAZZY)
    write_rosbag2(dest / "jazzy_mcap", StoragePlugin.MCAP, Stores.ROS2_JAZZY)
    foxy = get_typestore(Stores.ROS2_FOXY)
    write_foxy_style(dest / "foxy_sqlite", standard_streams(foxy))
    write_foxy_style(dest / "custom_sqlite", custom_streams(get_typestore(Stores.ROS2_FOXY)))
    write_foxy_style(dest / "split_sqlite", standard_streams(foxy), n_files=2)
    write_mcap_no_schema(dest / "mcap_no_schema.mcap")
    write_mcap_unknown_encoding(dest / "mcap_unknown_encoding.mcap")
    good = next((dest / "jazzy_mcap").glob("*.mcap")).read_bytes()
    (dest / "truncated_mcap.mcap").write_bytes(good[: len(good) // 2])
    write_mixed_mcap(dest / "mixed_mcap")
    write_timing_mcap(dest / "timing_mcap")
    write_sensors_mcap(dest / "sensors_mcap")
    write_sync_mcap(dest / "sync_mcap")
    write_generic_robot(dest / "robot_ns_mcap", StoragePlugin.MCAP)
    write_generic_robot(dest / "robot_zstd_file_sqlite", StoragePlugin.SQLITE3,
                        CompressionMode.FILE)
    write_generic_robot(dest / "robot_zstd_message_sqlite", StoragePlugin.SQLITE3,
                        CompressionMode.MESSAGE)
    pkg_dir = dest / "CUSTOM_MSG_DEFS" / "my_robot_msgs" / "msg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "Battery.msg").write_text(CUSTOM_MSG_DEF)
    wrong_dir = dest / "CUSTOM_MSG_DEFS_WRONG" / "my_robot_msgs" / "msg"
    wrong_dir.mkdir(parents=True)
    (wrong_dir / "Battery.msg").write_text(CUSTOM_MSG_DEF.replace("float32", "float64"))
    for p in sorted(dest.iterdir()):
        print(p.relative_to(dest))


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/generated"))
