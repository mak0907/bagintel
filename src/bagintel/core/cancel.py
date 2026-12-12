"""Cooperative cancellation for long operations (used by the GUI).

The reader checks the current token while streaming, so every service that reads
messages becomes cancellable without extra parameters::

    token = CancelToken()
    with cancellable(token):          # in the worker thread
        analyze_bag(path)             # raises OperationCancelled after token.cancel()
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from bagintel.core.errors import BagIntelError


class OperationCancelled(BagIntelError):
    """The user cancelled the operation. Outputs are cleaned up like on any other error."""

    code = "cancelled"
    exit_code = 130


class CancelToken:
    """Thread-safe flag set by the requester and checked by the worker."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


_current: ContextVar[CancelToken | None] = ContextVar("bagintel_cancel_token", default=None)


@contextmanager
def cancellable(token: CancelToken) -> Iterator[CancelToken]:
    """Make ``token`` the active token for code running in this context."""
    reset = _current.set(token)
    try:
        yield token
    finally:
        _current.reset(reset)


def check_cancelled() -> None:
    """Raise :class:`OperationCancelled` if the active token was cancelled."""
    token = _current.get()
    if token is not None and token.cancelled:
        raise OperationCancelled("Cancelled.")
