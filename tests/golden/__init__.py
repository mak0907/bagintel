"""Golden files for the public API and JSON contract tests.

Regenerate after an intended change with ``BAGINTEL_UPDATE_GOLDEN=1 pytest``, then
review the diff: a removed or renamed name, parameter or JSON field is a breaking
change (see docs/api.md).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

GOLDEN = Path(__file__).resolve().parent
UPDATE = os.environ.get("BAGINTEL_UPDATE_GOLDEN") == "1"


def load_or_update(name: str, current: Any) -> Any:
    """Return the stored golden value; with ``BAGINTEL_UPDATE_GOLDEN=1`` store ``current``."""
    path = GOLDEN / name
    if UPDATE or not path.exists():
        path.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
    return json.loads(path.read_text())
