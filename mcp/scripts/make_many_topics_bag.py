"""Write a 60-topic MCAP test bag: 20 IMU, 20 odometry, 10 JointState, 10 String, 10 s at 50 Hz.

Usage: python make_many_topics_bag.py OUT_DIR
"""
import sys
from pathlib import Path

import numpy as np
from rosbags.rosbag2 import StoragePlugin, Writer
from rosbags.typesys import Stores, get_typestore

out = Path(sys.argv[1])
ts = get_typestore(Stores.ROS2_JAZZY); T = ts.types
Time, Header = T["builtin_interfaces/msg/Time"], T["std_msgs/msg/Header"]
V3, Q = T["geometry_msgs/msg/Vector3"], T["geometry_msgs/msg/Quaternion"]
def hdr(t, f): return Header(stamp=Time(sec=t // 10**9, nanosec=t % 10**9), frame_id=f)
def imu(t, f): return T["sensor_msgs/msg/Imu"](header=hdr(t, f), orientation=Q(x=0., y=0., z=0., w=1.),
    orientation_covariance=np.zeros(9), angular_velocity=V3(x=0., y=0., z=.1), angular_velocity_covariance=np.zeros(9),
    linear_acceleration=V3(x=0., y=0., z=9.8), linear_acceleration_covariance=np.zeros(9))
def odom(t, f):
    P, PC, Po, Tw, TC = (T[k] for k in ["geometry_msgs/msg/Pose", "geometry_msgs/msg/PoseWithCovariance",
        "geometry_msgs/msg/Point", "geometry_msgs/msg/Twist", "geometry_msgs/msg/TwistWithCovariance"])
    x = (t % 10**10) / 1e9
    return T["nav_msgs/msg/Odometry"](header=hdr(t, "odom"), child_frame_id=f,
        pose=PC(pose=P(position=Po(x=x, y=0., z=0.), orientation=Q(x=0., y=0., z=0., w=1.)), covariance=np.zeros(36)),
        twist=TC(twist=Tw(linear=V3(x=1., y=0., z=0.), angular=V3(x=0., y=0., z=0.)), covariance=np.zeros(36)))
def js(t, f): return T["sensor_msgs/msg/JointState"](header=hdr(t, f), name=[f"j{i}" for i in range(6)],
    position=np.zeros(6), velocity=np.zeros(6), effort=np.zeros(6))
def txt(t, f): return T["std_msgs/msg/String"](data="hello")
kinds = [("imu", "sensor_msgs/msg/Imu", imu, 20), ("odom", "nav_msgs/msg/Odometry", odom, 20),
         ("joints", "sensor_msgs/msg/JointState", js, 10), ("status", "std_msgs/msg/String", txt, 10)]
with Writer(out, version=9, storage_plugin=StoragePlugin.MCAP) as w:
    conns = [(w.add_connection(f"/robot{i}/{k}", typ, typestore=ts), fn, f"robot{i}")
             for k, typ, fn, n in kinds for i in range(n)]
    t0 = 1_700_000_000 * 10**9
    for step in range(500):
        t = t0 + step * 20_000_000
        for c, fn, frame in conns:
            jitter = 3_000_000 if step % 97 == 0 else 0   # an occasional late message
            w.write(c, t + jitter, ts.serialize_cdr(fn(t, frame), c.msgtype))
print("wrote", out)
