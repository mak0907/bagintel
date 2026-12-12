"""Safe output helpers shared by all writers."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from bagintel.core.errors import InvalidInputError


def check_output_dir(out_dir: Path, source: Path) -> Path:
    """Resolve ``out_dir`` and refuse locations inside a source bag.

    Raises:
        InvalidInputError: If ``out_dir`` is inside the bag (or is the folder of a bag file),
            or exists and is not a directory.
    """
    out = out_dir.expanduser().resolve()
    src = source.resolve()
    protected = src if src.is_dir() else src.parent
    if out == protected or (src.is_dir() and out.is_relative_to(src)):
        raise InvalidInputError(
            f"Refusing to write into the source bag location {protected}.",
            hint="Choose an output directory outside the bag.")
    if out.exists() and not out.is_dir():
        raise InvalidInputError(f"Output path {out} exists and is not a directory.")
    return out


def refuse_existing(paths: list[Path], overwrite: bool) -> None:
    """Raise unless none of ``paths`` exist or ``overwrite`` is set."""
    existing = [p.name for p in paths if p.exists()]
    if existing and not overwrite:
        raise InvalidInputError(f"{', '.join(existing)} already exist in {paths[0].parent}.",
                                hint="Pass --overwrite to replace them.")


def default_file_mode() -> int:
    """0o666 minus the process umask (what a plain ``open(..., "w")`` would give)."""
    mask = os.umask(0)
    os.umask(mask)
    return 0o666 & ~mask


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temporary file in the same directory, then rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    os.chmod(tmp, default_file_mode())  # mkstemp creates 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def dumps_json(data: Any) -> str:
    """Strict JSON (NaN/inf rejected so outputs stay standard-compliant)."""
    return json.dumps(data, indent=2, allow_nan=False) + "\n"
