"""Architecture rules: no ROS imports anywhere; parser libraries only in readers/schemas."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "src" / "bagintel"
ROS_MODULES = {"rclpy", "rosbag2_py", "rosidl_runtime_py", "tf2_ros", "rosidl_parser"}
PARSER_MODULES = {"rosbags", "mcap", "mcap_ros2"}
PARSER_ALLOWED = {"readers", "schemas"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_no_module_imports_ros() -> None:
    bad = {str(p.relative_to(PKG)): _imports(p) & ROS_MODULES for p in PKG.rglob("*.py")}
    assert {k: v for k, v in bad.items() if v} == {}


def test_parser_libraries_only_in_adapters() -> None:
    bad = {}
    for p in PKG.rglob("*.py"):
        rel = p.relative_to(PKG)
        if rel.parts[0] in PARSER_ALLOWED:
            continue
        if used := _imports(p) & PARSER_MODULES:
            bad[str(rel)] = used
    assert bad == {}


def test_importing_cli_loads_no_ros_modules() -> None:
    code = (
        "import sys, bagintel.cli.app, bagintel.inventory.scanner\n"
        f"print(sorted(m for m in sys.modules if m.split('.')[0] in {sorted(ROS_MODULES)!r}))"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == "[]"


GUI_MODULES = {"PySide6", "shiboken6"}


def test_qt_only_in_gui_package() -> None:
    bad = {str(p.relative_to(PKG)): _imports(p) & GUI_MODULES for p in PKG.rglob("*.py")
           if p.relative_to(PKG).parts[0] != "gui"}
    assert {k: v for k, v in bad.items() if v} == {}


def test_cli_does_not_load_qt() -> None:
    code = ("import sys, bagintel.cli.app\n"
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6')))")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == "[]"


FRONT_ENDS = {"cli", "gui"}


def _stdout_uses(path: Path) -> list[str]:
    """``print(...)`` calls, ``sys.stdout`` and ``rich`` consoles in one module."""
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "print":
            found.append(f"print() line {node.lineno}")
        elif isinstance(node, ast.Attribute) and node.attr == "stdout" \
                and isinstance(node.value, ast.Name) and node.value.id == "sys":
            found.append(f"sys.stdout line {node.lineno}")
        elif isinstance(node, ast.ImportFrom) and node.module == "rich.console":
            found.append(f"rich.console import line {node.lineno}")
    return found


def test_library_code_never_writes_stdout() -> None:
    """Only the front ends may write to stdout: the MCP stdio transport and ``--json``
    pipelines rely on library code staying silent there."""
    bad = {str(p.relative_to(PKG)): u for p in PKG.rglob("*.py")
           if p.relative_to(PKG).parts[0] not in FRONT_ENDS and (u := _stdout_uses(p))}
    assert bad == {}


def test_public_api_loads_no_front_end_or_optional_packages() -> None:
    heavy = ("typer", "rich", "PySide6", "shiboken6", "matplotlib", "pyarrow", "jinja2",
             *sorted(ROS_MODULES))
    code = ("import sys, bagintel.api\n"
            f"print(sorted(m for m in sys.modules if m.split('.')[0] in {heavy!r}))")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == "[]"
