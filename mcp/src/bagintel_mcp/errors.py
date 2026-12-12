"""Turn bagintel failures into tool errors the model can read and act on.

The MCP SDK shows a ``ToolError``'s message to the model, but replaces any other
exception with a bare "Error executing tool <name>". So every tool goes through
:func:`tool_errors`:

* a ``BagIntelError`` (an expected failure) becomes ``[code] message`` plus its hint,
  with CLI wording (``--msg-defs``, ``bagintel topics``) translated into tool terms;
* any other exception is a bagintel bug: the model gets its type and message, never a
  traceback, and the traceback is logged on stderr.
"""

from __future__ import annotations

import functools
import inspect
import logging
import re
from collections.abc import Callable
from typing import Any

from bagintel import api
from mcp.server.mcpserver.exceptions import ToolError

log = logging.getLogger("bagintel_mcp")

INTERNAL_ERROR = "internal_error"

# bagintel's messages are written for the CLI. Translate what has a tool equivalent;
# anything else (--config, --all-topics, --log-level...) is left as it is.
CLI_TO_TOOL = {
    "bagintel inspect": "inspect_bag", "bagintel topics": "list_topics",
    "bagintel rates": "topic_rates", "bagintel analyze": "analyze_quality",
    "bagintel sync": "check_sync", "bagintel profiles": "list_profiles",
    "--ros-profile": "ros_profile", "--msg-defs": "msg_defs",
    "--check-decode": "check_decode=true", "--start": "start_s", "--end": "end_s",
    "--timestamp-source": "timestamp_source", "--tolerance-ms": "tolerance_ms",
    "--allow-mixed": "allow_mixed=true", "--topics": "topics",
    "--overwrite": "overwrite=true", "--skip-undecodable": "skip_undecodable=true",
    "--no-plots": "plots=false", "--out-dir": "out_dir", "--out": "out",
    "--include-binary": "include_binary=true", "--format": "format",
    "bagintel export": "export_fields", "bagintel report": "build_report",
}
_CLI_TERMS = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(k) for k in sorted(CLI_TO_TOOL, key=len, reverse=True))
    + r")(?![\w-])")


def to_tool_terms(text: str) -> str:
    """Replace CLI commands and flags with the matching tool names and arguments."""
    return _CLI_TERMS.sub(lambda m: CLI_TO_TOOL[m.group(1)], text)


def format_error(code: str, message: str, hint: str | None = None) -> str:
    """The text the model sees: ``[code] message``, then ``hint: ...`` if there is one."""
    text = f"[{code}] {message}"
    return f"{text}\nhint: {hint}" if hint else text


def to_tool_error(exc: BaseException, tool: str) -> ToolError:
    if isinstance(exc, api.BagIntelError):  # the SDK logs these itself, at INFO
        hint = to_tool_terms(exc.hint) if exc.hint else None
        return ToolError(format_error(exc.code, to_tool_terms(exc.message), hint))
    log.error("internal error in tool %s", tool, exc_info=exc)
    return ToolError(format_error(
        INTERNAL_ERROR, f"{type(exc).__name__}: {exc}",
        "This is a bug in bagintel, not a problem with the bag. Please report it with "
        "the tool name and arguments."))


def tool_errors[F: Callable[..., Any]](fn: F) -> F:
    """Decorator for a tool function (sync or async): map exceptions with
    :func:`to_tool_error`.

    ``functools.wraps`` keeps the name, docstring and annotations, so the SDK builds
    the same input schema as for the undecorated function.
    """
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:
                raise to_tool_error(exc, fn.__name__) from exc

        return async_wrapper  # type: ignore[return-value]

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:
            raise to_tool_error(exc, fn.__name__) from exc

    return wrapper  # type: ignore[return-value]
