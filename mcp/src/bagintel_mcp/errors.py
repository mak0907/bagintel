"""Turn bagintel failures into tool errors the model can read and act on.

The MCP SDK shows a ``ToolError``'s message to the model, but replaces any other
exception with a bare "Error executing tool <name>". So every tool goes through
:func:`tool_errors`:

* a ``BagIntelError`` (an expected failure) becomes ``[code] message`` plus its hint;
* any other exception is a bagintel bug: the model gets its type and message, never a
  traceback, and the traceback is logged on stderr.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from typing import Any

from bagintel import api
from mcp.server.mcpserver.exceptions import ToolError

log = logging.getLogger("bagintel_mcp")

INTERNAL_ERROR = "internal_error"


def format_error(code: str, message: str, hint: str | None = None) -> str:
    """The text the model sees: ``[code] message``, then ``hint: ...`` if there is one."""
    text = f"[{code}] {message}"
    return f"{text}\nhint: {hint}" if hint else text


def to_tool_error(exc: BaseException, tool: str) -> ToolError:
    if isinstance(exc, api.BagIntelError):
        log.info("tool %s failed: [%s] %s", tool, exc.code, exc.message)
        return ToolError(format_error(exc.code, exc.message, exc.hint))
    log.error("internal error in tool %s", tool, exc_info=exc)
    return ToolError(format_error(
        INTERNAL_ERROR, f"{type(exc).__name__}: {exc}",
        "This is a bug in bagintel, not a problem with the bag. Please report it with "
        "the tool name and arguments."))


def tool_errors[F: Callable[..., Any]](fn: F) -> F:
    """Decorator for a (sync) tool function: map exceptions with :func:`to_tool_error`.

    ``functools.wraps`` keeps the name, docstring and annotations, so the SDK builds
    the same input schema as for the undecorated function.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:
            raise to_tool_error(exc, fn.__name__) from exc

    return wrapper  # type: ignore[return-value]
