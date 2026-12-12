# ROS 2 Bag Intelligence (`bagintel`)

Inspect, check and analyze **ROS 2 bags** from the command line or a desktop GUI,
**without installing ROS**.
Works with any robot: analysis is chosen by message type, never by topic name.

- **Formats:** rosbag2 SQLite (`.db3`) and MCAP, split bags, zstd-compressed bags, a bag
  directory or a single storage file. Bags from Foxy (2020) up to Rolling.
- **Read-only:** source bags are never modified, and outputs are never written into the
  bag directory.
- **Streams:** messages are processed one at a time. Memory stays roughly flat (about
  100-250 MB) even for multi-GB bags.
- **Honest:** every result says which timestamps it used, what was skipped and why. A
  missing definition or an undecodable message is reported, never hidden.

| Command | What it gives you |
|---|---|
| `inspect` | Bag summary (format, distro, time range, counts, sizes) plus issues |
| `topics` | Topic table: type, count, average rate, schema source, QoS, decode check |
| `rates` | Real publication rates, jitter, gaps, duplicate and backward timestamps (log and header time) |
| `analyze` | Decodes everything. Data quality (NaN/inf, frames), odometry path, IMU, LaserScan, JointState, image and point-cloud consistency, TF tree, plots |
| `sync` | Timestamp alignment of topics against a reference topic (matched/unmatched, offset statistics, plots) |
| `export` | Selected fields to CSV or Parquet, with a provenance sidecar |
| `report` | All of the above as one self-contained HTML report, plus Markdown and JSON |
| `profiles` | Built-in ROS type profiles (Foxy ... Rolling) |
| `gui` | Desktop GUI: bag library, topic browser, message preview, plots, sync, export, report |

## Install

Needs Python **3.12 or newer** on Linux. No ROS.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install "bagintel[all]"     # CLI with Parquet export, plots and the HTML report
pip install "bagintel[gui]"     # the same plus the desktop GUI (PySide6, ~250 MB)
```

Smaller installs: `pip install bagintel` (core only: inspect, topics, rates, analyze,
sync, CSV export, JSON/Markdown reports). Add `[export]` for Parquet and `[report]` for
plots and HTML. A command that needs a missing extra tells you which one, before it
starts reading.

From source:

```bash
git clone https://github.com/mak0907/bagintel.git && cd bagintel
pip install ".[gui]"
```

For an exactly pinned environment: `pip install -r requirements-lock.txt` then
`pip install --no-deps ".[gui]"` (the lock includes the GUI packages).

Check it: `bagintel --version`.

## Quick start

`BAG` is a bag directory (containing `metadata.yaml`), a `.mcap` file or a `.db3` file.

```bash
bagintel inspect BAG                         # what is in it, and is anything wrong?
bagintel topics  BAG --check-decode          # can every topic be decoded?
bagintel rates   BAG                         # real rates, gaps, timestamp problems
bagintel report  BAG --out reports/my_bag    # open reports/my_bag/report.html
```

More:

```bash
bagintel analyze BAG --out reports/my_bag --start 10 --end 70   # 60 s window, with plots
bagintel sync    BAG --reference /odom --topics /imu,/scan --tolerance-ms 20
bagintel export  BAG --topic /odom --fields header.stamp,pose.pose.position.x --out odom.csv
bagintel export  BAG --config examples/export_config.yaml --out-dir exports
bagintel export  BAG --all-topics --format csv --out-dir exports  # every topic, one file each
bagintel inspect old_bag/ --ros-profile foxy --msg-defs ./my_interfaces   # custom types
```

Every command has `--help`, and most have `--json` for scripting. Exit codes: 0 ok,
2 usage error, 3 invalid input, 4 bag unreadable, 1 internal error (please report it).

## Desktop GUI

```bash
bagintel gui            # or: bagintel gui BAG     (also installed as bagintel-gui)
```

- **Library** (left): bags you opened, or every bag found below a folder (*Add folder*).
  Remembered between sessions; removing an entry never touches the bag.
- **Overview**: the bag summary and all issues, worst first.
- **Topics**: sortable, searchable table (rates, gaps, schema, issues per topic). The side
  panel shows a topic's timing, content checks and issues, and *Messages* decodes the
  first N messages from any point in the bag as a field tree with ROS types.
- **Plot**: numeric fields over log or header time, with zoom and pan. Array elements by
  name (`ranges[0]`). Long topics are evenly downsampled, and the status line says so.
- **Sync**: align topics against a reference and inspect the offset histogram per pair.
- **Export…** and **Report…**: the same engine and outputs as the CLI commands.

Opening a bag reads its summary and computes rates. *Analyze content* decodes every
message. Long tasks run in the background with progress and **Cancel**. A cancelled
export or report leaves no partial files. *Settings* sets the type profile and a
definitions folder (like `--ros-profile` / `--msg-defs`).

## Custom message types

Bags recorded with Iron or later (MCAP, or SQLite with metadata v9) usually embed their
message definitions. Older bags do not, so standard types come from a built-in profile
(`--ros-profile`, default: the bag's recorded distro, else `jazzy`). For your own types,
point `--msg-defs` at a folder laid out like ROS packages:

```
my_interfaces/
  my_robot_msgs/msg/Battery.msg
  other_pkg/msg/Status.idl
```

Topics whose type has no definition are still listed with counts and timestamps, and are
reported as `schema_missing`.

## Documentation

- [`docs/usage.md`](https://github.com/mak0907/bagintel/blob/main/docs/usage.md): every command and option, time sources, output files.
- [`docs/limitations.md`](https://github.com/mak0907/bagintel/blob/main/docs/limitations.md): what is not supported, with workarounds.
- [`docs/compatibility.md`](https://github.com/mak0907/bagintel/blob/main/docs/compatibility.md): what was tested, with results.
- [`docs/architecture.md`](https://github.com/mak0907/bagintel/blob/main/docs/architecture.md): design and code layout.
- [`mcp/`](https://github.com/mak0907/bagintel/tree/main/mcp): `bagintel-mcp`, an MCP server so coding agents (Claude Code, Cursor, Codex...) can use bagintel.
- [`docs/api.md`](https://github.com/mak0907/bagintel/blob/main/docs/api.md): the public Python API (`bagintel.api`) and its versioning rules.

## Development

```bash
.venv/bin/pip install -e ".[gui,dev]"
.venv/bin/python -m pytest              # generates its own test bags; no data needed
.venv/bin/ruff check src tests scripts
```

The tests build about 20 synthetic bags (`scripts/generate_fixtures.py`) covering Foxy-
to Jazzy-style SQLite and MCAP, split and compressed bags, custom and missing types, and
known timing and sensor defects with exact expected results.

## License

MIT. See [`LICENSE`](https://github.com/mak0907/bagintel/blob/main/LICENSE). Dependencies keep their own licenses; the optional GUI
uses PySide6 (Qt for Python), which is available under the LGPL-3.0.
