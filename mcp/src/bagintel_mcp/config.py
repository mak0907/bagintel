"""Server settings: command-line options, with environment variables as defaults.

Agents start the server with a fixed command, so both ways work::

    bagintel-mcp --root ~/bags --root /data/recordings --max-result-chars 60000
    BAGINTEL_MCP_ROOTS=~/bags:/data/recordings bagintel-mcp
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from bagintel_mcp import __version__
from bagintel_mcp.errors import format_error
from bagintel_mcp.shrink import DEFAULT_BUDGET

ENV_ROOTS = "BAGINTEL_MCP_ROOTS"
ENV_BUDGET = "BAGINTEL_MCP_MAX_RESULT_CHARS"
PATH_NOT_ALLOWED = "path_not_allowed"


@dataclass(frozen=True)
class Config:
    """``roots``: folders every path must be inside; empty = any path is allowed.
    ``max_result_chars``: the size budget for ``detail="auto"`` results."""

    roots: tuple[Path, ...] = ()
    max_result_chars: int = DEFAULT_BUDGET

    def check_path(self, value: str, what: str = "path") -> str:
        """Return ``value`` if it is inside an allowed root, else raise a ToolError.

        Symlinks are resolved first, so a link cannot point out of a root.
        """
        if not self.roots:
            return value
        resolved = Path(value).expanduser().resolve()
        if any(resolved.is_relative_to(r) for r in self.roots):
            return value
        allowed = ", ".join(str(r) for r in self.roots)
        raise ToolError(format_error(
            PATH_NOT_ALLOWED, f"{what} {value} is outside the folders this server may use.",
            f"Allowed: {allowed}. Ask the user to add the folder (bagintel-mcp --root DIR "
            f"or {ENV_ROOTS})."))


def _roots(values: list[str]) -> tuple[Path, ...]:
    out = []
    for v in values:
        p = Path(v).expanduser().resolve()
        if not p.is_dir():
            raise SystemExit(f"bagintel-mcp: --root {v}: not a folder")
        out.append(p)
    return tuple(dict.fromkeys(out))


def parse(argv: list[str] | None = None, env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(
        prog="bagintel-mcp",
        description="MCP server (stdio) for inspecting and analyzing ROS 2 bags.")
    ap.add_argument("--root", action="append", default=[], metavar="DIR",
                    help="Only allow bags and outputs inside DIR (repeatable). Default: "
                    f"${ENV_ROOTS} (separated by '{os.pathsep}'), else no restriction.")
    ap.add_argument("--max-result-chars", type=int, metavar="N",
                    default=int(env.get(ENV_BUDGET, DEFAULT_BUDGET)),
                    help="Results larger than N characters are summarized (detail=auto). "
                    f"Default: ${ENV_BUDGET}, else {DEFAULT_BUDGET:,}.")
    ap.add_argument("--version", action="version", version=f"bagintel-mcp {__version__}")
    args = ap.parse_args(argv)
    if args.max_result_chars < 2_000:
        ap.error("--max-result-chars must be at least 2000")
    roots = args.root or [r for r in env.get(ENV_ROOTS, "").split(os.pathsep) if r]
    return Config(roots=_roots(roots), max_result_chars=args.max_result_chars)
