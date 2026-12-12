"""Write a large synthetic MCAP bag for performance and memory checks.

Usage::

    python scripts/make_large_bag.py OUT_DIR [--minutes 15]

Per minute of recording (about 260 MB and 23,400 messages): 3D lidar PointCloud2 at
10 Hz x 300 kB, CompressedImage at 30 Hz x 50 kB, IMU at 200 Hz, odometry at 50 Hz and
TF at 100 Hz. Payload bytes are zeros, so this measures reading cost, not compression.
Results for 15 minutes are in docs/compatibility.md.
"""

from __future__ import annotations

import argparse
import math
import shutil
import time
from pathlib import Path

import numpy as np
from rosbags.rosbag2 import StoragePlugin, Writer
from rosbags.typesys import Stores, get_typestore

BASE_NS = 1_700_000_000_000_000_000
STREAMS = (  # topic, period (ns), phase offset (ns)
    ("/lidar/points", 100_000_000, 101_000),
    ("/camera/image/compressed", 33_333_333, 202_000),
    ("/imu/data", 5_000_000, 303_000),
    ("/odom", 20_000_000, 404_000),
    ("/tf", 10_000_000, 505_000),
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--minutes", type=float, default=15.0)
    args = ap.parse_args()
    if args.out.exists():
        shutil.rmtree(args.out)

    ts = get_typestore(Stores.ROS2_JAZZY)
    T = ts.types
    V, Q = T["geometry_msgs/msg/Vector3"], T["geometry_msgs/msg/Quaternion"]
    F = T["sensor_msgs/msg/PointField"]
    cloud, jpeg = np.zeros(300_000, np.uint8), np.zeros(50_000, np.uint8)
    fields = [F(name=n, offset=o, datatype=7, count=1)
              for n, o in (("x", 0), ("y", 4), ("z", 8), ("intensity", 12))]

    def hdr(t: int, frame: str):
        stamp = T["builtin_interfaces/msg/Time"](sec=t // 10**9, nanosec=t % 10**9)
        return T["std_msgs/msg/Header"](stamp=stamp, frame_id=frame)

    def make(topic: str, t: int, k: int) -> tuple[str, object]:
        if topic == "/lidar/points":
            return "sensor_msgs/msg/PointCloud2", T["sensor_msgs/msg/PointCloud2"](
                header=hdr(t, "lidar"), height=1, width=18_750, fields=fields,
                is_bigendian=False, point_step=16, row_step=300_000, data=cloud, is_dense=True)
        if topic == "/camera/image/compressed":
            return "sensor_msgs/msg/CompressedImage", T["sensor_msgs/msg/CompressedImage"](
                header=hdr(t, "camera"), format="jpeg", data=jpeg)
        if topic == "/imu/data":
            return "sensor_msgs/msg/Imu", T["sensor_msgs/msg/Imu"](
                header=hdr(t, "imu"), orientation=Q(x=0.0, y=0.0, z=0.0, w=1.0),
                orientation_covariance=np.zeros(9),
                angular_velocity=V(x=0.0, y=0.0, z=0.1 * math.sin(k / 200)),
                angular_velocity_covariance=np.zeros(9),
                linear_acceleration=V(x=0.0, y=0.0, z=9.81),
                linear_acceleration_covariance=np.zeros(9))
        if topic == "/odom":
            a = k / 500
            yaw = a + math.pi / 2
            pose = T["geometry_msgs/msg/Pose"](
                position=T["geometry_msgs/msg/Point"](x=5 * math.cos(a), y=5 * math.sin(a),
                                                      z=0.0),
                orientation=Q(x=0.0, y=0.0, z=math.sin(yaw / 2), w=math.cos(yaw / 2)))
            twist = T["geometry_msgs/msg/Twist"](linear=V(x=0.5, y=0.0, z=0.0),
                                                  angular=V(x=0.0, y=0.0, z=0.1))
            return "nav_msgs/msg/Odometry", T["nav_msgs/msg/Odometry"](
                header=hdr(t, "odom"), child_frame_id="base_link",
                pose=T["geometry_msgs/msg/PoseWithCovariance"](pose=pose,
                                                               covariance=np.zeros(36)),
                twist=T["geometry_msgs/msg/TwistWithCovariance"](twist=twist,
                                                                 covariance=np.zeros(36)))
        tf = T["geometry_msgs/msg/TransformStamped"](
            header=hdr(t, "odom"), child_frame_id="base_link",
            transform=T["geometry_msgs/msg/Transform"](
                translation=V(x=0.0, y=0.0, z=0.0), rotation=Q(x=0.0, y=0.0, z=0.0, w=1.0)))
        return "tf2_msgs/msg/TFMessage", T["tf2_msgs/msg/TFMessage"](transforms=[tf])

    duration = int(args.minutes * 60e9)
    events = sorted((k * period + phase, topic, k) for topic, period, phase in STREAMS
                    for k in range(duration // period))
    t0 = time.time()
    with Writer(args.out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
        conns = {}
        for offset, topic, k in events:
            t = BASE_NS + offset
            msgtype, msg = make(topic, t, k)
            if topic not in conns:
                conns[topic] = w.add_connection(topic, msgtype, typestore=ts)
            w.write(conns[topic], t, ts.serialize_cdr(msg, msgtype))
    print(f"wrote {len(events):,} messages to {args.out} in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
