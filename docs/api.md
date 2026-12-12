# Python API

`bagintel.api` is the public Python interface. It is what the CLI and the GUI use, and
what external tools such as `bagintel-mcp` should import. Every other module is
internal and may change in any release.

```python
from bagintel import api

summary = api.inspect_bag("my_bag/", check_decode=True)
print(api.summary_to_json(summary)["bag"]["message_count"])

rates = api.analyze_rates("my_bag/", topics={"/odom", "/imu"}, start_s=10, end_s=70)
doc = api.rates_to_json(rates)          # same document as `bagintel rates --json`
```

## What is in it

| Group | Names |
|---|---|
| Read-only operations | `inspect_bag`, `analyze_rates`, `analyze_bag`, `analyze_sync`, `build_report`, `preview_messages`, `list_fields`, `extract_series`, `available_profiles`, `DEFAULT_PROFILE` |
| Export (writes files) | `export_topics`, `ExportSpec`, `ExportResult`, `all_topic_specs`, `infer_format`, `load_export_config` |
| Writers (write into an output directory) | `write_rates`, `write_analysis`, `write_sync`, `write_report` |
| JSON documents | `summary_to_json`, `topics_to_json`, `rates_to_json`, `rates_to_csv`, `analysis_to_json`, `sync_to_json`, `report_to_json`, `export_to_json`, `profiles_to_json`, `to_jsonable`, `JSON_SCHEMA_VERSION` |
| Result types | `BagSummary`, `TopicInfo`, `Issue`, `Severity`, `RatesReport`, `AnalysisReport`, `SyncReport`, `FullReport`, `TopicPreview`, `PreviewMessage`, `FieldInfo`, `Series` |
| Progress and cancellation | `ProgressFn`, `CancelToken`, `cancellable` |
| Optional packages | `require(module, purpose, alternative)`: raises `InvalidInputError` with an install hint if `pyarrow`, `matplotlib` or `jinja2` is missing; call it before a long read |
| Errors | `BagIntelError`, `InvalidInputError`, `UnsupportedFormatError`, `SchemaDefinitionError`, `FieldPathError`, `BagReadError`, `OperationCancelled` |

## Guarantees

- **Read-only.** Operations never modify a bag. Only the `write_*` functions and
  `export_topics` write files, only into the output location given, never into the bag
  directory, and they refuse to overwrite unless `overwrite=True`.
- **Silent on stdout.** Nothing in the API prints. This keeps `--json` pipelines and the
  MCP stdio transport clean (enforced by `tests/unit/test_import_boundaries.py`).
- **Light to import.** `import bagintel.api` loads no CLI, GUI or optional packages
  (typer, rich, PySide6, matplotlib, pyarrow, jinja2). A function that needs an optional
  extra says so when it is called.
- **Time windows** (`start_s`, `end_s`) are seconds after the bag start, on log time.
- **Progress:** long operations take `progress=`, a `ProgressFn` called as
  `progress(messages_done, total_or_None)`.
- **Cancellation:** run the call under `with cancellable(token):` and call
  `token.cancel()` from another thread; the call raises `OperationCancelled` and rolls
  back partial outputs.

## Errors

Expected failures raise a `BagIntelError` subclass with:

| Attribute | Meaning |
|---|---|
| `message` | What went wrong, for people |
| `hint` | How to fix it, or `None` |
| `code` | Stable machine-readable class name (below) |
| `exit_code` | The exit code the CLI uses |

| Class | `code` | CLI exit code |
|---|---|---|
| `BagIntelError` | `error` | 1 |
| `InvalidInputError` | `invalid_input` | 3 |
| `UnsupportedFormatError` | `unsupported_format` | 3 |
| `SchemaDefinitionError` | `schema_definition` | 3 |
| `FieldPathError` | `field_path` | 3 |
| `BagReadError` | `bag_unreadable` | 4 |
| `OperationCancelled` | `cancelled` | 130 |

Any other exception is a bug in bagintel.

## Versioning rules

Two separate version numbers:

1. **Package version** (Semantic Versioning) covers everything in `bagintel.api`:
   names, parameters, result-type fields and error codes.
   - While the version is 0.x, a **minor** release (0.1 -> 0.2) may change the API and a
     **patch** release (0.1.0 -> 0.1.1) never does. From 1.0, only a major release may.
   - Adding a name, an optional parameter or a field is not a breaking change.
   - Before removing or renaming something, keep the old name working for one minor
     release with a `DeprecationWarning`, and list it in `CHANGELOG.md`.
2. **`JSON_SCHEMA_VERSION`** (in every `*_to_json` document as `schema_version`) covers
   the shape of the JSON documents, which are also what `--json` prints.
   - Increase it when a field is removed or renamed, or changes type or meaning.
   - Adding a field does not change it. Readers must ignore fields they do not know.

Downstream packages should depend on one minor series, e.g. `bagintel>=0.2,<0.3`.

## How the contract is tested

| Test | Fails when |
|---|---|
| `tests/unit/test_api_contract.py` | A public name, parameter or default is removed or changed, a new required parameter appears, or an error code changes |
| `tests/integration/test_json_contract.py` | A JSON field is removed, or its type changes, in any of the documents (run on the fixture bags) |
| `tests/unit/test_import_boundaries.py` | Library code writes to stdout, or `bagintel.api` loads a front-end or optional package |

The expected values are in `tests/golden/`. After an **intended** change, regenerate
them and review the diff before committing:

```bash
BAGINTEL_UPDATE_GOLDEN=1 python -m pytest tests/unit/test_api_contract.py tests/integration/test_json_contract.py
git diff tests/golden/
```

A removed or retyped JSON field also needs a new `JSON_SCHEMA_VERSION` (in
`src/bagintel/reporting/json_output.py`) and a `CHANGELOG.md` entry.
