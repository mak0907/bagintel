"""Run a long bagintel operation off the event loop, with progress and cancellation.

* The work runs in a worker thread, so the server keeps answering other requests.
* bagintel calls ``progress(done, total)``; it is forwarded to the client as MCP
  progress notifications at most every ``PROGRESS_INTERVAL_S`` (a no-op when the
  client did not ask for progress).
* When the client cancels the request, the bagintel cancel token is set. The reader
  checks it every 256 messages and stops; partial outputs are rolled back.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Callable
from typing import Any

import anyio
import anyio.from_thread
import anyio.to_thread
from bagintel import api
from mcp.server.mcpserver import Context

PROGRESS_INTERVAL_S = 0.5
log = logging.getLogger("bagintel_mcp")


async def run_job(ctx: Context | None, fn: Callable[..., Any], *args: Any,
                  progress_message: str = "", **kwargs: Any) -> Any:
    """``fn(*args, progress=..., **kwargs)`` in a worker thread; see the module doc."""
    token = api.CancelToken()
    last = [0.0]

    def progress(done: int, total: int | None) -> None:
        now = time.monotonic()
        if ctx is None or now - last[0] < PROGRESS_INTERVAL_S or token.cancelled:
            return
        last[0] = now
        msg = f"{progress_message} {done:,} messages" if progress_message else None
        try:
            anyio.from_thread.run(functools.partial(ctx.report_progress, done, total, msg))
        except Exception as exc:  # noqa: BLE001 - a lost update must never fail the analysis
            log.debug("progress update not sent: %s", exc)

    def work() -> Any:
        with api.cancellable(token):
            return fn(*args, progress=progress, **kwargs)

    try:
        return await anyio.to_thread.run_sync(work, abandon_on_cancel=True)
    except anyio.get_cancelled_exc_class():
        token.cancel()
        raise
