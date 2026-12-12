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

from mcp.server.mcpserver import MCPServer

from bagintel_mcp import __version__, tools, write_tools
from bagintel_mcp.config import Config, parse

INSTRUCTIONS = """\
Tools for ROS 2 bags (rosbag2 SQLite .db3 and MCAP, split or zstd-compressed, Foxy to
Rolling), with no ROS installation. A bag is a directory with metadata.yaml, a .mcap
file or a .db3 file, given as a path on the machine running this server.

Bags are only read, never modified. export_fields, export_all_topics and build_report
write files, only to the absolute path you give, never into the bag directory, and
never over existing files unless overwrite=true; small outputs are readable as
resources (bagintel://outputs/...). Every result says which timestamps it used and
what was skipped; undecodable messages and missing definitions are reported, never
hidden. Failed calls return "[code] message" and often a "hint:" line saying what to
try next (for example a ros_profile or custom message definitions).

Typical flow: inspect_bag first (what is in it, what is wrong), then topic_rates for
timing, analyze_quality for data content, check_sync for alignment between sensors,
and list_fields / preview_messages to look inside one topic. The analysis tools read
the whole bag: pass topics, start_s and end_s to narrow them on large bags. Large
results are summarized automatically (see the detail argument and mcp_result). Long
calls report progress and can be cancelled.
"""


def build_server(config: Config | None = None) -> MCPServer:
    """Create the server with every tool registered (also used by the tests)."""
    config = config or Config()
    server = MCPServer(
        name="bagintel",
        title="ROS 2 Bag Intelligence",
        description="Inspect, check and analyze ROS 2 bags without ROS.",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/mak0907/bagintel",
    )
    tools.register(server, config)
    write_tools.register(server, config)
    return server


def main(argv: list[str] | None = None) -> None:
    """Console entry point: serve over stdio until the client disconnects."""
    config = parse(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        build_server(config).run("stdio")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
