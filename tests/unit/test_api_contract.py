"""The public API (``bagintel.api``) must not change by accident.

Removing or renaming a name, a parameter or an error code breaks external tools such
as ``bagintel-mcp``. Adding is allowed. See docs/api.md.
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from golden import load_or_update

from bagintel import api


def _signature(obj: object) -> list[dict[str, str]] | None:
    """Parameters of a function or of a dataclass constructor (its fields); else None."""
    is_class = isinstance(obj, type)
    if not callable(obj) or (is_class and not hasattr(obj, "__dataclass_fields__")):
        return None
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError):
        return None
    return [{"name": p.name, "kind": p.kind.name,
             "default": "<required>" if p.default is p.empty else repr(p.default)}
            for p in sig.parameters.values()]


def _surface() -> dict[str, object]:
    return {name: _signature(getattr(api, name)) for name in sorted(api.__all__)}


def test_every_public_name_exists() -> None:
    assert [n for n in api.__all__ if not hasattr(api, n)] == []
    assert len(set(api.__all__)) == len(api.__all__)


def test_no_public_name_or_parameter_removed() -> None:
    current = _surface()
    golden = load_or_update("api_surface.json", current)
    removed = sorted(set(golden) - set(current))
    assert removed == [], f"public names removed: {removed}"
    changed = {}
    for name, old in golden.items():
        new = current[name]
        if old is None:
            continue
        new_by_name = {p["name"]: p for p in new or []}
        for p in old:
            q = new_by_name.get(p["name"])
            if q is None:
                changed.setdefault(name, []).append(f"parameter {p['name']} removed")
            elif q != p:
                changed.setdefault(name, []).append(f"parameter {p['name']}: {p} -> {q}")
        old_names = {p["name"] for p in old}
        for q in new or []:
            if q["name"] not in old_names and q["default"] == "<required>" \
                    and q["kind"] not in ("VAR_POSITIONAL", "VAR_KEYWORD"):
                changed.setdefault(name, []).append(f"new required parameter {q['name']}")
    assert changed == {}


def test_error_codes_are_stable_and_unique() -> None:
    errors = {n: getattr(api, n) for n in api.__all__
              if isinstance(getattr(api, n), type) and issubclass(getattr(api, n), Exception)}
    current = {n: cls.code for n, cls in sorted(errors.items())}
    assert len(set(current.values())) == len(current), current
    golden = load_or_update("error_codes.json", current)
    assert {n: c for n, c in golden.items() if current.get(n) != c} == {}


def test_errors_carry_message_hint_and_code() -> None:
    exc = api.BagReadError("broken", hint="re-record it")
    assert (exc.message, exc.hint, exc.code, exc.exit_code) == \
        ("broken", "re-record it", "bag_unreadable", 4)
    assert isinstance(exc, api.BagIntelError)
