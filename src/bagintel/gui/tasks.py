"""Background tasks: run a service in a worker thread with progress and cancellation."""

from __future__ import annotations

import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from bagintel.core.cancel import CancelToken, OperationCancelled, cancellable
from bagintel.core.errors import BagIntelError
from bagintel.core.logging import get_logger

log = get_logger("gui")

# A task function receives a Reporter and returns its result.
TaskFn = Callable[["Reporter"], Any]


class _Signals(QObject):
    progress = Signal(int, object)  # done, total (or None)
    stage = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str, str)  # message, hint
    cancelled = Signal()
    finished = Signal()


class Reporter:
    """Handed to the task function: report progress and stage from the worker thread."""

    def __init__(self, signals: _Signals) -> None:
        self._signals = signals

    def progress(self, done: int, total: int | None = None) -> None:
        self._signals.progress.emit(int(done), total)

    def stage(self, text: str) -> None:
        self._signals.stage.emit(text)


class _Runnable(QRunnable):
    def __init__(self, fn: TaskFn, token: CancelToken, signals: _Signals) -> None:
        super().__init__()
        self.fn, self.token, self.signals = fn, token, signals
        self.setAutoDelete(True)

    def run(self) -> None:
        s = self.signals
        outcome: tuple[Any, ...]
        try:
            with cancellable(self.token):
                result = self.fn(Reporter(s))
            # A task that finished despite a late cancel has done its work (files may be
            # written), so its result is reported, never dropped.
            outcome = (s.succeeded, result)
        except OperationCancelled:
            outcome = (s.cancelled,)
        except BagIntelError as exc:
            outcome = (s.failed, exc.message, exc.hint or "")
        except Exception as exc:  # noqa: BLE001 - shown to the user, logged in full
            log.error("internal error in task", extra={"ctx": {
                "error": repr(exc), "trace": traceback.format_exc()}})
            outcome = (s.failed, f"Internal error: {type(exc).__name__}: {exc}",
                       "Please report this with the steps that led to it.")
        # "finished" first: the runner is idle again when the result callback runs, so the
        # callback can start a follow-up task.
        s.finished.emit()
        outcome[0].emit(*outcome[1:])


class TaskRunner(QObject):
    """Runs one task at a time. Connect to the signals to update the UI."""

    progress = Signal(int, object)
    stage = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._token: CancelToken | None = None
        self.name = ""

    @property
    def busy(self) -> bool:
        return self._token is not None

    def start(
        self,
        name: str,
        fn: TaskFn,
        on_success: Callable[[Any], None],
        on_error: Callable[[str, str], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> bool:
        """Start ``fn`` unless another task runs. Callbacks run in the GUI thread."""
        if self.busy:
            return False
        self.name = name
        self._token = CancelToken()
        sig = _Signals()  # created in the GUI thread, so slots run there
        sig.progress.connect(self.progress)
        sig.stage.connect(self.stage)
        sig.succeeded.connect(on_success)
        sig.failed.connect(on_error)
        if on_cancel is not None:
            sig.cancelled.connect(on_cancel)
        sig.finished.connect(self._done)
        self._signals = sig  # keep alive until finished
        self.busy_changed.emit(True)
        self._pool.start(_Runnable(fn, self._token, sig))
        return True

    def cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()

    def _done(self) -> None:
        self._token = None
        self.name = ""
        self.busy_changed.emit(False)

    def wait(self, msecs: int = -1) -> bool:
        """Block until the worker is idle (used on exit and in tests)."""
        return self._pool.waitForDone(msecs)
