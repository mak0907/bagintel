# Changelog

All notable changes to bagintel. Versions follow [Semantic Versioning](https://semver.org).

## 0.1.0 (2026-12-12)

First release.

### Command line (`bagintel`)

- `inspect`, `topics`: bag summary, topic table, schema source, QoS and decode check for
  rosbag2 SQLite (`.db3`) and MCAP bags, split and zstd-compressed bags, bag directories
  or single storage files. Metadata versions 1-9, Foxy to Rolling.
- `rates`: publication rates, jitter, gaps, duplicate and backward timestamps, on log and
  header time separately.
- `analyze`: decodes every message: data quality (decode status, NaN/inf, frame IDs),
  odometry, IMU, LaserScan, JointState, image, point cloud and TF tree checks, plots.
- `sync`: timestamp alignment against a reference topic (nearest or one-to-one), offset
  statistics and histograms; never mixes header and log time silently.
- `export`: fields to CSV or Parquet with exact column types and a provenance sidecar;
  `--config` for several topics and `--all-topics` for every topic in one pass.
- `report`: everything above as one self-contained HTML report plus Markdown and JSON.
- `profiles`: built-in ROS 2 type profiles; `--msg-defs` for custom `.msg`/`.idl` types.

### Desktop GUI (`bagintel gui`, optional `[gui]` extra)

- Bag library, overview, searchable topic table, message preview, plot and sync
  workspaces, export and report dialogs, background tasks with progress and cancel.

### Guarantees

- No ROS installation needed; bags are opened read-only and never modified.
- Streaming: memory stays roughly flat for multi-GB bags.
- Undecodable messages and missing definitions are always reported, never hidden.
