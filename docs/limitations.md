# Limitations

What `bagintel` does not do, or does only partly, and what you can do about it. Tested
behaviour is listed in [`compatibility.md`](compatibility.md).

## Inputs

| Not supported | What happens | Workaround |
|---|---|---|
| ROS 1 `.bag` files | Refused: "only ROS 2 bags are supported" (exit 3) | Convert with `rosbags-convert` |
| Serialization other than CDR (any `serialization_format` except `cdr`) | Refused with a hint (exit 4) | None. CDR is the ROS 2 default |
| A single storage file of a **file-compressed** bag (`*.db3.zstd`, `*.mcap.zstd`) | Refused (exit 3) | Point at the bag directory with its `metadata.yaml` |
| A `.db3` from a split or compressed bag without `metadata.yaml` | Read as a single file | Point at the directory when you have it |
| Truncated MCAP (recording cut off before the footer) | Unreadable (exit 4) with a diagnosis | Recover with `mcap recover` (MCAP CLI), then read the result |
| Corrupt SQLite database | Refused (exit 3 or 4) | None |
| Other storage plugins (custom rosbag2 plugins) | Refused | Convert to MCAP or SQLite with ROS tools |

Compressed bags: message-mode bags are decompressed message by message. **File-mode bags
are decompressed to a temporary directory** by the reader. This needs free space equal to
the uncompressed size in `$TMPDIR` (default `/tmp`). Set `TMPDIR=/somewhere/with/space` if
`/tmp` is small.

## Message definitions

| Case | What happens | Workaround |
|---|---|---|
| Type not embedded, not in the profile, no `--msg-defs` | `schema_missing`: counts, timestamps and raw bytes only | Pass `--msg-defs DIR` with the `.msg`/`.idl` files |
| **Service and action event topics** (`*/_service_event`, `*/_action/*`; Iron+ service introspection) | Usually `schema_missing`: the recorder often stores no usable definition (MCAP encoding `unknown`, reported as `unsupported_schema_encoding`) | The `*_Event`, `*_FeedbackMessage` and similar types are generated from `.srv`/`.action` files. `--msg-defs` reads only `.msg` and `.idl`, so provide them as `.idl` |
| `.srv` / `.action` files in `--msg-defs` | Ignored | Convert to `.idl`, or provide the generated message types |
| Wrong user definition | Decode errors per message (`decode_error`), or a `type_hash_mismatch` warning when the bag records a type hash | Fix the definition |
| MCAP channel without schema | Type unknown (`__schemaless__`); raw bytes only | None |
| Several types on one topic | Warned (`multiple_types_on_topic`). Analysis handles each message by its type. `export` plans columns from the first message and fails cleanly if later messages differ | Export with a time window that holds one type |

## Analysis

- **Timestamps, not hardware timing.** Rates, gaps and sync offsets come from recorded
  timestamps: log time is when the recorder received a message, header time is when the
  publisher stamped it. They do not measure sensor latency or clock accuracy.
- **Header time is used as recorded.** A publisher with a wrong clock shows up as offsets
  and anomalies, not as corrected values. Header and log time are never mixed silently:
  `sync` refuses unless you pass `--allow-mixed`.
- **Period quantiles** are exact up to 2,000,000 periods per topic, then come from a
  histogram with 1% relative bins (labelled `log_histogram_1pct`).
- **Dedicated analyzers exist** for `nav_msgs/Odometry`, `sensor_msgs/Imu`, `LaserScan`,
  `JointState`, `Image`, `CompressedImage`, `PointCloud2`, `CameraInfo` and
  `tf2_msgs/TFMessage`. Every other type still gets rates, header checks, frame IDs and
  NaN/inf checks, but no type-specific summary. Point-cloud and image *content* is not
  analysed, only its size and layout consistency.
- **NaN/inf** are reported, except where the message definition gives them a meaning:
  LaserScan ranges and intensities, Range.range, and BatteryState unmeasured fields.
- **Odometry** values are the robot's own estimate, not ground truth.
- **Plots** show at most 20,000 evenly spaced points per series. The statistics use every
  message.
- **`sync`** keeps the timestamps of the selected topics in memory (8 bytes per message,
  about 16 MB per million). `--one-to-one` refuses more than 50 million candidate pairs;
  use a smaller tolerance or a time window.

## Export

- CSV holds scalar values only. Arrays need an index (`ranges[0]`) or Parquet. Lists of
  messages need an index and a field (`transforms[0].child_frame_id`).
- Image and point-cloud byte payloads are exported only to Parquet, and only with
  `--include-binary`.
- No unit or frame conversion. Header stamps are exported as `sec` and `nanosec`.
- Parquet column types follow the message definition: `float32` stays `float32` and
  `uint64` stays `uint64`. CSV writes `float32` values in their shortest form.
- An index missing from a message gives an empty cell, counted in the sidecar.

## Environment

- Tested on Linux with Python 3.12, 3.13 and 3.14. macOS and Windows are not tested.
- MCAP publish time and sequence numbers are not exposed by the underlying reader
  (rosbags), so they are not used.

## GUI

- Tested off-screen (Qt `offscreen` platform) on Linux; not tested on a desktop under
  Wayland/X11 by the automated tests, nor on macOS or Windows.
- One background task at a time. Opening another bag cancels the running task first.
- Cancel is checked every 256 messages, so very large messages (big images, point clouds)
  can take a moment to stop.
- The plot field list is read from the topic's first message in the window thread.
  That takes well under a second normally, but for a bag compressed as whole files
  (zstd file mode) the file is decompressed first and the window waits.
- Plots show at most 20,000 evenly spaced points per field. Zooming in does not load
  more detail; use a time window to see every message of a short period.
- The message preview shortens arrays to 32 values and byte payloads to their size.
