# Architecture

This file records the main design decisions.

## Decisions

| Topic | Decision | Reason |
|---|---|---|
| Layout | `src/bagintel/`, repo root = this folder | src-layout keeps tests running against the installed package |
| Environment | stdlib `venv` + pip, exact pins in `requirements-lock.txt` | `uv` is not installed; venv needs nothing new |
| Reader | `rosbags.rosbag2.Reader` (SQLite3 + MCAP, split bags) with our own type store | `AnyReader` drops the fallback type store for bags that mix embedded and missing definitions (see compatibility.md) |
| MCAP low level | `mcap` for diagnostics only | Not needed on the normal path |
| Type stores | Per type: embedded > user `--msg-defs` > built-in profile (`--ros-profile`; default the bag's distro, else `jazzy`) | The recorded definition is the truth; user files fill gaps; profiles are the last resort |
| Metadata | Parse `metadata.yaml` directly with ruamel.yaml | rosbags does not expose the version; no new dependency |
| Core deps | rosbags, mcap, ruamel.yaml, typer, rich, numpy | Everything else is an extra: `[export]` polars/pyarrow, `[report]` matplotlib/jinja2, `[dev]` pytest/ruff |

## Module boundaries

`cli | gui | external tools -> api -> application services -> analysis / extraction / reporting -> reader interface`

The GUI is a second front end over the same services: it holds no analysis logic.
External tools (such as `bagintel-mcp`) import only `bagintel.api`, the public and
versioned surface described in [api.md](api.md). Everything else is internal.
`bagintel-mcp`, the MCP server for coding agents, lives in `mcp/` as a separate package
with its own `pyproject.toml`, tests and release tags (`mcp-vX.Y.Z`); see `mcp/README.md`.

Only `readers/` and `schemas/` import `rosbags` or `mcap`. Analysis takes
normalized `MessageRecord` / `DecodedRecord` objects with integer-nanosecond log
time and, separately, header time.

## Package map

| Module | Role |
|---|---|
| `api.py` | The public Python API: re-exports the operations, writers, JSON builders, result types and errors (see api.md) |
| `core/models.py` | Frozen dataclasses: `BagSummary`, `TopicInfo`, `MessageRecord`, `DecodedRecord`, `Issue`... `to_jsonable` and `ProgressFn` |
| `core/errors.py` | `BagIntelError` hierarchy with stable `code`s, CLI exit codes and hints |
| `core/paths.py`, `core/timefmt.py`, `core/logging.py` | Safe path joins, ns-precise display formatting, JSON-lines logging |
| `readers/detector.py` | Content-based detection; `metadata.yaml` is the source of truth for split bags |
| `readers/metadata.py` | `metadata.yaml` parser (v1-v9) |
| `readers/rosbags_reader.py` | The adapter: inventory, streaming, decoding with explicit status |
| `readers/mcap_inspector.py` | `mcap`-based diagnosis of broken MCAP files |
| `readers/base.py` | `BagReader` protocol |
| `schemas/` | Built-in profiles, user `.msg`/`.idl` loading, type-store assembly and precedence |
| `inventory/scanner.py` | Application services `open_bag` / `inspect_bag` (what CLI and GUI call) |
| `services/rates.py` | `analyze_rates`: one streaming pass, reader -> `RatesAnalyzer` |
| `analysis/timestamps.py`, `analysis/quantiles.py` | Per-series accumulator (exact integer sums, bounded quantile sketch, top-K gaps) |
| `analysis/topic_stats.py` | Per-topic log-time and header-time series and their issues |
| `analysis/fields.py` | Attribute-based helpers on decoded dataclasses: NaN/inf walker, quaternion/yaw |
| `analysis/quality.py` | Per-topic decode accounting, frame IDs, non-finite values |
| `analysis/sensors.py` | Odometry, IMU, LaserScan, JointState, payload and TF analyzers (`ANALYZERS` registry) |
| `analysis/series.py` | Bounded, evenly downsampled plot series |
| `services/analyze.py` | `analyze_bag`: one decoding pass feeding quality + analyzers |
| `analysis/synchronization.py` | Source resolution (no silent clock mixing), nearest and one-to-one matching, offset statistics |
| `services/sync.py`, `reporting/sync_output.py` | `analyze_sync` (one pass, per-topic timestamp arrays) and `sync.json` + plots |
| `extraction/field_paths.py` | Field-path parsing, column planning per format, value extraction (decoded messages only) |
| `extraction/export.py` | Chunked CSV/Parquet sinks; temporary file + rename |
| `services/export.py` | `export_topics`: one pass, several exports, all-or-nothing, sidecars; YAML config |
| `services/report.py` | `build_report`: inspect + rates + analyze (+ sync) |
| `reporting/report_models.py` | Shared presentation model (sections, tables, figures, limitations) |
| `reporting/{json,markdown,html}_report.py`, `report_output.py` | Renderers and the report writer (HTML embeds plots) |
| `reporting/text.py` | Text lines for sensors and TF used by the terminal, Markdown and HTML outputs |
| `core/optional.py` | Fail-fast checks for optional dependencies (pyarrow, matplotlib, jinja2) |
| `reporting/json_output.py` | `JSON_SCHEMA_VERSION` (defined only here) and the summary, topics, export and profiles JSON documents |
| `reporting/io.py` | Output-location checks, overwrite protection, atomic writes, strict JSON |
| `reporting/plots.py`, `reporting/analysis_output.py` | matplotlib PNGs (Agg) and `analysis.json` |
| `reporting/rates_output.py` | `rates.json` / `rates.csv`, atomic writes, overwrite and source-folder protection |
| `services/explore.py` | Message preview tree, field listing and field time series (used by the GUI, Qt-free) |
| `inventory/discovery.py` | Find bags below a folder (names only) |
| `core/cancel.py` | Cooperative cancellation: a context token the reader checks while streaming |
| `cli/` | Typer app and rich rendering; no bag logic |
| `gui/` | PySide6 front end: `main_window`, panels, dialogs, item models; `tasks.py` runs services in a worker thread with progress and cancellation |

`tests/unit/test_import_boundaries.py` enforces that no module imports ROS, that
only `readers/` and `schemas/` import `rosbags`/`mcap`, that only `gui/` imports Qt
(the CLI never loads it), that only `cli/` and `gui/` write to stdout, and that
`bagintel.api` loads no front-end or optional package. `tests/unit/test_api_contract.py`
and `tests/integration/test_json_contract.py` guard the public API and JSON shapes
against `tests/golden/`.

Cancellation: the GUI runs each task under `cancellable(token)`. The reader calls
`check_cancelled()` every 256 messages and raises `OperationCancelled`, which the services
treat like any other error (exports and reports roll back). A task that finished before
the cancel reached it reports its result normally.

## Adapter rules

Workarounds for rosbags limitations live only in `readers/` and `schemas/`:

- `readers/rosbags_reader.py` makes rosbags treat unknown MCAP schema encodings as
  "no definition" instead of refusing the file. This is a patch of
  `rosbags.rosbag2.storage_mcap.get_msgdef`, installed once and valid for the pinned
  rosbags 0.11.
- `RosbagsReader.field_primitives()` exposes declared ROS field types, so export can pick
  exact column types without importing rosbags.
- `schemas/custom_definitions.py` strips `#include` lines from `.idl` files.


- Build the type store per bag; never rely on `AnyReader`'s fallback.
- `KeyError` from deserialization means `schema_missing`. Any other exception is a
  `decode_error`, returned in the `DecodedRecord`, never raised.
- Errors from the storage layer become `BagReadError` (exit code 4), with an `mcap`
  diagnosis for MCAP inputs.
- Open bags read-only. Never write next to the source bag.
- Header time comes from `BagReader.header_stamp()`: the analysis layer only sees
  `HeaderStamp(status, stamp_ns, frame_id)`, never decoded message objects.
- Analyzers receive decoded messages as plain dataclasses and use attribute access only;
  adding a type means adding an `Analyzer` subclass and one `ANALYZERS` entry.
- Summaries are JSON-safe (non-finite inputs are counted, never averaged); plot arrays
  live in `AnalysisReport.plots`, which is excluded from JSON.
