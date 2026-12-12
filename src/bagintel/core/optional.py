"""Fail fast when an optional dependency is missing (before reading a large bag)."""

from __future__ import annotations

import importlib.util

from bagintel.core.errors import InvalidInputError

_EXTRA = {"matplotlib": "report", "jinja2": "report", "pyarrow": "export", "PySide6": "gui"}


def require(module: str, purpose: str, alternative: str) -> None:
    """Raise ``InvalidInputError`` with an install hint if ``module`` is not installed."""
    if importlib.util.find_spec(module) is None:
        extra = _EXTRA.get(module, "all")
        raise InvalidInputError(
            f"{purpose} needs {module}, which is not installed.",
            hint=f'Install the {extra} extra: pip install "bagintel[{extra}]"'
                 + ("" if extra == "gui" else ' (or "bagintel[all]")')
                 + f", or {alternative}.")
