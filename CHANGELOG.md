# Changelog

All notable changes to bagintel. Versions follow [Semantic Versioning](https://semver.org).

## 0.2.0 (2026-12-12)

Adds a public Python API for external tools. The CLI and its JSON output are unchanged,
apart from the fixes below (message constants no longer appear as fields or export
columns).
Used by the new MCP server, [bagintel-mcp](https://github.com/mak0907/bagintel/tree/main/mcp).

### Python API

- New public module `bagintel.api`: the operations, writers, JSON builders, result
  types, progress and cancellation helpers and errors that external tools may use.
  It is covered by Semantic Versioning; every other module is internal. See
  `docs/api.md`.
- Errors carry a stable machine-readable `code` (`invalid_input`, `unsupported_format`,
  `schema_definition`, `field_path`, `bag_unreadable`, `cancelled`).
- The JSON documents of `inspect`, `topics`, `export` and `profiles` are now built in
  the library (`summary_to_json`, `topics_to_json`, `export_to_json`,
  `profiles_to_json`) instead of the CLI. Output is unchanged.
- `api.require`: fail fast, with an install hint, when an optional package (pyarrow,
  matplotlib, jinja2) is missing.
- `JSON_SCHEMA_VERSION` is defined once (`reporting/json_output.py`); still 1.

### Fixed

- Message constants (e.g. `NavSatStatus.STATUS_FIX`, `PointField.INT8`) were treated as
  fields: they appeared in message previews, in `list_fields` and as export columns.
  rosbags declares them as `ClassVar` with string annotations, which `dataclasses`
  reports as fields.
- `preview_messages`, `list_fields` and `extract_series` now give the "Available
  topics" hint for an unknown topic, like the other commands.

### Tests

- Contract tests for the public API and the JSON document shapes, against golden files
  in `tests/golden/`.
- Library code may not write to stdout, and `import bagintel.api` may not load the CLI,
  GUI or optional packages.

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
