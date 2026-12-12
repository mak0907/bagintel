"""The bagintel MCP server (stdio).

A thin adapter: every tool calls ``bagintel.api`` and returns its JSON documents. It
holds no analysis logic and imports nothing else from bagintel.

While serving over stdio the SDK keeps the protocol on a private copy of stdout and
points file descriptor 1 at stderr, so stray output cannot corrupt the stream. Logs
go to stderr.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from bagintel import api
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from bagintel_mcp import __version__
from bagintel_mcp.errors import tool_errors

INSTRUCTIONS = """\
Tools for ROS 2 bags (rosbag2 SQLite .db3 and MCAP, split or zstd-compressed, Foxy to
Rolling), with no ROS installation. A bag is a directory with metadata.yaml, a .mcap
file or a .db3 file, given as a path on the machine running this server.

Bags are only read, never modified. Every result says which timestamps it used and
what was skipped; undecodable messages and missing definitions are reported, never
hidden. Failed calls return "[code] message" and often a "hint:" line saying what to
try next (for example a --ros-profile or custom message definitions).
"""

READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


def build_server() -> MCPServer:
    """Create the server with every tool registered (also used by the tests)."""
    server = MCPServer(
        name="bagintel",
        title="ROS 2 Bag Intelligence",
        description="Inspect, check and analyze ROS 2 bags without ROS.",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/mak0907/bagintel",
    )

    @server.tool(title="List ROS 2 type profiles", annotations=READ_ONLY)
    @tool_errors
    def list_profiles() -> dict[str, Any]:
        """List the built-in ROS 2 message-type profiles (one per ROS 2 distro, e.g. humble).

        A profile supplies message definitions for bags that do not embed them (common
        in older SQLite bags). Analysis tools take a ros_profile argument; by default
        they use the bag's recorded distro, else the "default" profile listed here.
        Also returns the bagintel and bagintel-mcp versions.
        """
        doc = api.profiles_to_json(api.available_profiles(), api.DEFAULT_PROFILE)
        return {**doc, "bagintel_version": api.__version__, "server_version": __version__}

    return server


def main() -> None:
    """Console entry point: serve over stdio until the client disconnects."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        build_server().run("stdio")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
