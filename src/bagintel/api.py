"""The public Python API of bagintel.

Everything listed in ``__all__`` is stable under Semantic Versioning: while the
version is 0.x a minor release (0.1 -> 0.2) may change it, a patch release never
does. Every other module is internal and may change in any release. External tools
(for example ``bagintel-mcp``) should import from here only::

    from bagintel import api

    summary = api.inspect_bag("my_bag/")
    doc = api.summary_to_json(summary)

Conventions:

* Inputs are a bag directory (with ``metadata.yaml``), a ``.mcap`` or a ``.db3`` file.
  Bags are only read, never modified.
* Windows (``start_s``/``end_s``) are seconds after the bag start, on log time.
* Long operations take ``progress=`` (a :data:`ProgressFn`) and can be cancelled from
  another thread with :class:`CancelToken` and :func:`cancellable`.
* Nothing here writes to stdout. Only the ``write_*`` functions write files, and only
  into the output directory given; they refuse to overwrite unless ``overwrite=True``.
* Expected failures raise :class:`BagIntelError` subclasses carrying ``message``,
  ``hint`` and a stable ``code``.
* The ``*_to_json`` documents carry ``schema_version`` (:data:`JSON_SCHEMA_VERSION`).
"""

from __future__ import annotations

from bagintel import __version__
from bagintel.core.cancel import CancelToken, OperationCancelled, cancellable
from bagintel.core.errors import (
    BagIntelError,
    BagReadError,
    InvalidInputError,
    SchemaDefinitionError,
    UnsupportedFormatError,
)
from bagintel.core.models import (
    BagSummary,
    Issue,
    ProgressFn,
    Severity,
    TopicInfo,
    to_jsonable,
)
from bagintel.core.optional import require
from bagintel.extraction.field_paths import FieldPathError
from bagintel.inventory.scanner import inspect_bag
from bagintel.reporting.analysis_output import analysis_to_json, write_analysis
from bagintel.reporting.json_output import (
    JSON_SCHEMA_VERSION,
    export_to_json,
    profiles_to_json,
    summary_to_json,
    topics_to_json,
)
from bagintel.reporting.json_report import report_to_json
from bagintel.reporting.rates_output import rates_to_csv, rates_to_json, write_rates
from bagintel.reporting.report_output import write_report
from bagintel.reporting.sync_output import sync_to_json, write_sync
from bagintel.schemas.builtin_profiles import DEFAULT_PROFILE, available_profiles
from bagintel.services.analyze import AnalysisReport, analyze_bag
from bagintel.services.explore import (
    FieldInfo,
    PreviewMessage,
    Series,
    TopicPreview,
    extract_series,
    list_fields,
    preview_messages,
)
from bagintel.services.export import (
    ExportResult,
    ExportSpec,
    all_topic_specs,
    export_topics,
    infer_format,
    load_export_config,
)
from bagintel.services.rates import RatesReport, analyze_rates
from bagintel.services.report import FullReport, build_report
from bagintel.services.sync import SyncReport, analyze_sync

__all__ = [
    "DEFAULT_PROFILE",
    "JSON_SCHEMA_VERSION",
    "AnalysisReport",
    "BagIntelError",
    "BagReadError",
    "BagSummary",
    "CancelToken",
    "ExportResult",
    "ExportSpec",
    "FieldInfo",
    "FieldPathError",
    "FullReport",
    "InvalidInputError",
    "Issue",
    "OperationCancelled",
    "PreviewMessage",
    "ProgressFn",
    "RatesReport",
    "SchemaDefinitionError",
    "Series",
    "Severity",
    "SyncReport",
    "TopicInfo",
    "TopicPreview",
    "UnsupportedFormatError",
    "__version__",
    "all_topic_specs",
    "analysis_to_json",
    "analyze_bag",
    "analyze_rates",
    "analyze_sync",
    "available_profiles",
    "build_report",
    "cancellable",
    "export_to_json",
    "export_topics",
    "extract_series",
    "infer_format",
    "inspect_bag",
    "list_fields",
    "load_export_config",
    "preview_messages",
    "profiles_to_json",
    "rates_to_csv",
    "rates_to_json",
    "report_to_json",
    "require",
    "summary_to_json",
    "sync_to_json",
    "to_jsonable",
    "topics_to_json",
    "write_analysis",
    "write_rates",
    "write_report",
    "write_sync",
]
