# Usage

All commands accept a **bag directory** (with `metadata.yaml`), a standalone **`.mcap`**
file or a rosbag2 **`.db3`** file. Format is detected from file content, not extension.
Source bags are opened read-only and never modified.

```bash
bagintel --help                       # every command also has --help
bagintel inspect  BAG                 # summary + issues
bagintel topics   BAG                 # topic table
bagintel rates    BAG                 # rates + timestamp quality per topic
bagintel analyze  BAG                 # decode everything: quality + sensor summaries
bagintel sync     BAG --reference /odom --topics /imu,/scan   # timestamp alignment
bagintel export   BAG --topic /odom --fields pose.pose.position.x --out odom.csv
bagintel report   BAG --out ./reports/my_bag            # HTML + Markdown + JSON
bagintel profiles                     # built-in type profiles for --ros-profile
bagintel gui      [BAG]               # desktop GUI (needs: pip install "bagintel[gui]")
```

## Common options

| Option | Meaning |
|---|---|
| `--json` | Machine-readable output on stdout (timestamps as integer ns plus ISO strings) |
| `--check-decode` | Decode the first message of each topic to prove the definitions work |
| `--ros-profile foxy` | Built-in type store for types the bag does not embed. Default: the bag's recorded distro if known, else `jazzy` |
| `--msg-defs DIR` | Custom definitions: `DIR/<package>/msg/<Type>.msg`, or `.idl` files anywhere below `DIR` (rosidl-generated `.idl` with `#include` works, so an install's `share/` folder can be used) |
| `topics --sort count\|name\|type`, `topics --qos` | Ordering, QoS column |
| `--log-level debug` (before the command) | JSON log lines on stderr |

## How a message type gets its definition

For each type the first available source wins:

1. **embedded**: stored in the bag (MCAP schema, or the v9 SQLite `message_definitions` table);
2. **user**: `--msg-defs`;
3. **profile**: the built-in store for `--ros-profile`.

If a user definition conflicts with an embedded one, the embedded one is used and a
`user_definition_ignored` warning is shown. If the bag records a type hash (RIHS01,
Iron and later) and the chosen definition does not match it, `type_hash_mismatch` is
reported: the decoded values may be wrong.

Topics without a definition are still listed with counts and timestamps (`schema_missing`).

## `rates`

```bash
bagintel rates BAG                                    # both time sources, all topics
bagintel rates BAG --topics /imu,/odom --timestamp-source header
bagintel rates BAG --gap-ms 100 --start 10 --end 60   # window: seconds after bag start
bagintel rates BAG --out ./reports/run10              # writes rates.json + rates.csv
```

One streaming pass. Every topic gets two **independent** series:

- **log time**: when the recorder stored the message. The reader returns messages
  sorted by log time, so log time never goes backward here;
- **header time**: `header.stamp`, taken in log-time order and *not* re-sorted, so a
  backward step means the publisher's clock or stamping went backward.
  Topics without a `std_msgs/Header` (e.g. `/tf`) have no header series. Messages
  with `stamp == 0` are counted (`header_zero_stamp`) and left out.

Definitions (integer nanoseconds internally):

| Term | Meaning |
|---|---|
| period | positive difference between consecutive timestamps |
| Dup / Back | zero / negative differences: counted, excluded from period statistics |
| Median Hz, Mean Hz | 1 / median period, 1 / mean period |
| `average_rate_over_span_hz` (JSON/CSV) | (count - 1) / (last - first): an average, not a publication rate |
| p50/p95/p99 | exact (linear interpolation) up to 2,000,000 periods per series, then a 1%-bin log histogram (`quantile_method` says which) |
| Std | population standard deviation of periods, exact |
| Gap | period above `--gap-ms`, or else above `--gap-factor` (default 3) x that series' median period |

Gaps are judged against each series' own median, so a topic whose timing is
naturally irregular (e.g. `/cmd_vel` from a script) can report many "gaps". Use
`--gap-ms` for a fixed threshold.

Comparing the two series helps. A long log-time gap that appears on **every** topic at
once, while header time stays regular, points at the recorder or transport (the
messages were stamped on time but stored late), not at the sensors.

`--out DIR` refuses to write inside the source bag directory and will not replace
existing files without `--overwrite`. `--json` prints the same document to stdout.

## `analyze`

```bash
bagintel analyze BAG                              # terminal summary
bagintel analyze BAG --out ./reports/run10        # + analysis.json and plots/*.png
bagintel analyze BAG --topics /odom,/scan --start 30 --end 90 --no-plots --json
```

Decodes every selected message once (about 17 s for a 3.9 GB, 15-minute bag with 351k messages).

**Every topic**: decode outcome counts (with the first error and its log time),
`header.frame_id` values, empty frame IDs, and NaN/inf values per field path. NaN/inf in
`LaserScan.ranges/intensities` and `Range.range` are legitimate (REP 117) and not counted.
An empty `frame_id` is a warning, except for `JointState` where it is conventional (info).

**By type** (units as in the message, no frame conversion):

| Type | Summary |
|---|---|
| `nav_msgs/Odometry` | start/end pose, path length (xy), net change in the odom frame **and in the start pose's frame** (forward/left/yaw), unwrapped net yaw, total rotation, bounding box, speed/angular-rate/z statistics, non-unit quaternions |
| `sensor_msgs/Imu` | angular velocity and linear acceleration per axis (mean, std, min, max), \|a\| statistics, messages with an orientation (covariance[0] != -1, REP 145), non-unit quaternions |
| `sensor_msgs/LaserScan` | angle/range limits, beam count vs `round((max - min) / increment) + 1`, ranges classified valid / < min / > max / +inf / -inf / NaN, valid ratio, intensities length, geometry changes |
| `sensor_msgs/JointState` | joints, which of position/velocity/effort are filled, length mismatches, duplicate names, name-set changes, per-joint statistics |
| `tf2_msgs/TFMessage` (all TF topics together) | parent -> child pairs with topic, static flag and header-stamp rate; roots; **children with more than one parent** in the observed data; self loops |
| `Image`, `CompressedImage`, `PointCloud2`, `CameraInfo` | metadata variants, payload sizes, size-field consistency, all-zero camera matrix. Pixels and points are not decoded |

Other types get the generic checks only. Plots (`--out`, needs the `report` extra):
odometry XY path and velocity, IMU components, first and last LaserScan. They use log time
since bag start and at most 20,000 evenly spaced points per series.

## `sync`

```bash
bagintel sync BAG --reference /odom --topics /imu,/scan                 # header time, ±20 ms
bagintel sync BAG --reference /odom --topics /imu --tolerance-ms 5 --one-to-one
bagintel sync BAG --reference /odom --topics /imu,/tf --timestamp-source auto --allow-mixed
bagintel sync BAG --reference /odom --topics /imu --out ./reports/sync   # sync.json + plots
```

**This is a recorded-timestamp alignment diagnostic.** It shows how close the stored
timestamps of two topics are, not how well the sensors were physically synchronized.

Timestamp source (`--timestamp-source`):

| Value | Meaning |
|---|---|
| `header` (default) | `header.stamp` for every topic. A topic without usable header stamps is an error unless `--allow-mixed`, which uses its log time and labels it a fallback |
| `log` | recorder log time for every topic |
| `auto` | header time where available, else log time; if that mixes clocks, `--allow-mixed` is required |

Header stamps of 0 or unreadable headers are left out and counted. Header times are sorted
before matching (backward steps are reported).

Matching, for every reference message (offset = target - reference; positive = target
stamped later):

- **nearest** (default): the nearest target by binary search; ties go to the earlier
  target; matched if `|offset| <= --tolerance-ms` (inclusive). One target may serve several
  references (`Reused`).
- **`--one-to-one`**: candidate pairs within tolerance are taken greedily by increasing
  `|offset|`; each target and reference is used at most once.

Reported per target: counts, matched, unmatched references and targets, reused targets,
`|offset|` median/mean/P95/max, signed mean/median/min/max, overlap window and a 40-bin
histogram over ±tolerance. Plots: offset histogram and offset over reference time.
`partial_matching` (< 90% of the possible pairs) and `systematic_offset` (|signed median| >
tolerance / 2) are information, not errors: topics at different rates or phases cannot all
match.

Memory: timestamps of the selected topics are kept in memory (8 bytes per message and
source; ~16 MB per million messages). Use `--start/--end` for very long recordings.

## `export`

```bash
bagintel export BAG --topic /odom --fields pose.pose.position.x,pose.pose.position.y \
    --format parquet --out ./exports/odom.parquet
bagintel export BAG --topic /scan --out scan.parquet                 # every field
bagintel export BAG --topic /scan --fields 'header.stamp,ranges[0],ranges[-1]' --out s.csv
bagintel export BAG --config examples/export_config.yaml --out-dir ./exports
bagintel export BAG --all-topics --out-dir ./exports                 # every topic, Parquet
bagintel export BAG --all-topics --format csv --out-dir ./exports    # every topic, CSV
```

`--all-topics` writes one file per topic into `--out-dir`, every field, in one pass.
File names come from the topic (`/robot1/odom` -> `robot1__odom.csv`; a numeric suffix
is added if two names clash). Topics that cannot give a file are listed as "left out"
with the reason, never dropped silently: no messages, no message definition, no message
in the `--start/--end` window, or no field the format can hold (e.g. `/tf`, which is only
a list of messages). If no topic can be exported, it is an error. `--fields` and `--out`
do not apply; use `--config` to choose fields per topic.

Field paths: dot-separated names with `[index]` (negative counts from the end). A path to
a nested message expands to all its leaf fields (`header.stamp` ->
`header.stamp.sec`, `header.stamp.nanosec`). Without `--fields`, every field is exported.

| | CSV | Parquet |
|---|---|---|
| Scalars (numbers, bool, string) | yes | yes |
| Arrays (`ranges`, `position`, ...) | only one element, `ranges[0]` | list columns |
| `uint8[]` payloads (images, clouds) | never | with `--include-binary` |
| Lists of messages (`transforms`) | index one element: `transforms[0].child_frame_id` | same |

- Every row starts with `topic` and `log_time_ns` (recorder log time, integer ns). Header
  stamps are exported as recorded (`sec`, `nanosec`). No unit or frame conversion.
- Fields skipped while exporting "every field" are listed in the output and the sidecar. A
  field that is named explicitly and cannot be exported is an error.
- An index missing in a message gives an empty cell (counted in the sidecar).
- Column types follow the message definition. In Parquet, `float32` stays float32 and
  `uint64` stays uint64. In CSV, `float32` values are written in their shortest form
  (`15.99`). NaN and infinity are written as `nan`, `inf` and `-inf`.
- A field missing from the first message (e.g. `response[0].sum` in a service request
  event) gets its column type from the message definition.
- All-or-nothing: an invalid path, an undecodable message (unless `--skip-undecodable`) or
  any other error leaves no output file. Files are written to a temporary name and renamed
  at the end. Existing files need `--overwrite`. Output inside the bag directory is
  refused.
- Writes are chunked (10,000 rows or 8 MB of array data per Parquet row group).
- Sidecar `<file>.meta.json`: source bag and file sizes and mtimes, topic, message type,
  schema source, type profile, requested fields, columns and kinds, skipped fields, missing
  values, skipped undecodable messages, time window, tool version and creation time.

## `report`

```bash
bagintel report BAG --out ./reports/my_bag                       # html, markdown, json
bagintel report BAG --out ./reports/my_bag --format html
bagintel report BAG --out ./reports/my_bag --sync-reference /odom --sync-topics /imu,/scan
```

Runs inspect, rates, analyze and (optionally) sync, then writes:

- `report.html`: self-contained. Plots are embedded, so the single file can be shared.
  It has a navigation sidebar.
- `report.md`: the same content; plots are linked from `plots/`.
- `report.json`: every computed value (summary, rates, analysis, sync, merged issues).
- `plots/*.png`: rate overview, odometry, IMU, scans, sync.

Sections: overview, topics, rates and timing, sensor summaries (with TF and NaN/inf),
timestamp alignment, issues, limitations and method, provenance. Options `--start/--end`,
`--gap-ms`, `--ros-profile` and `--msg-defs` apply as in the individual commands.

## `gui`

`bagintel gui [BAG]` (or `bagintel-gui [BAG]`) opens the desktop GUI; see the README for
a tour. It runs the same services as the commands above, so results are identical. Its
library and settings are stored with Qt's settings for application `bagintel`. On Linux
that is `~/.config/bagintel/bagintel.conf`. The GUI never writes anywhere else unless you
export or create a report.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success, possibly with warnings |
| 1 | Unexpected internal error (please report) |
| 2 | Command-line usage error |
| 3 | Invalid input: missing path, unsupported format, bad option or definitions |
| 4 | The bag was recognised but cannot be read (corrupt, truncated) |

## Compressed bags and temporary space

zstd message-mode bags are read directly. File-mode bags are decompressed by the reader
into a temporary directory, which needs free space equal to the uncompressed size. It
uses `$TMPDIR` (default `/tmp`): `TMPDIR=/data/tmp bagintel report BAG --out r`.

## Time

`inspect` reports **bag/log time** (when the recorder stored the message), never header
time. Duration is first-to-last message log time, like `metadata.yaml`. The topics
table's "Avg rate" is `count / bag duration`, an average over the whole bag, not the
publication rate.
