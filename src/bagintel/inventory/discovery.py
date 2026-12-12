"""Find bags below a folder (for the GUI library). Reads names only, never file contents."""

from __future__ import annotations

import os
from pathlib import Path

STORAGE_SUFFIXES = (".mcap", ".db3")


def find_bags(root: Path | str, *, max_depth: int = 6, limit: int = 2000) -> list[Path]:
    """Bag directories (with ``metadata.yaml``) and standalone storage files below ``root``.

    A bag directory is not searched further, so its storage files are not listed
    separately. Hidden directories are skipped. Results are sorted by path.
    """
    root = Path(root).expanduser()
    if (root / "metadata.yaml").is_file():
        return [root]
    if root.is_file():
        return [root] if root.suffix in STORAGE_SUFFIXES else []
    found: list[Path] = []
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        if "metadata.yaml" in filenames:
            found.append(here)
            dirnames.clear()
            continue
        found.extend(here / f for f in filenames if Path(f).suffix in STORAGE_SUFFIXES)
        if len(found) >= limit:
            break
        if len(here.parts) - base_depth >= max_depth:
            dirnames.clear()
        else:
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
    return sorted(found)[:limit]
