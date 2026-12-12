"""bagintel-mcp is a thin adapter: it may use only bagintel's public API.

``bagintel.api`` is covered by Semantic Versioning; every other bagintel module is
internal and may change in any release, which would break this package.
"""

from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "src" / "bagintel_mcp"


def _bagintel_imports(path: Path) -> list[str]:
    """Every bagintel import other than ``from bagintel import api``."""
    bad = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name.split(".")[0] == "bagintel"]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module == "bagintel":
                bad += [f"bagintel.{a.name}" for a in node.names if a.name != "api"]
            elif node.module.startswith("bagintel."):
                bad.append(node.module)
    return bad


def test_only_the_public_api_is_imported() -> None:
    found = {p.name: b for p in PKG.rglob("*.py") if (b := _bagintel_imports(p))}
    assert found == {}


def test_the_check_itself() -> None:
    tree = "from bagintel import api\nimport bagintel.core\nfrom bagintel.services import x\n"
    tmp = PKG.parent.parent / "tests" / "_boundary_probe.py"
    try:
        tmp.write_text(tree)
        assert _bagintel_imports(tmp) == ["bagintel.core", "bagintel.services"]
    finally:
        tmp.unlink()
