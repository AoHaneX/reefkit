"""Run blocking work on the Qt thread pool and report back on the GUI thread through signals."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

log = logging.getLogger(__name__)


class TaskSignals(QObject):
    progress = Signal(object)
    succeeded = Signal(object)
    failed = Signal(object)
    finished = Signal()


class Task(QRunnable):
    """``fn(report, cancelled)``: ``report(obj)`` emits progress, ``cancelled()`` polls the cancel flag."""

    def __init__(self, fn: Callable[[Callable[[Any], None], Callable[[], bool]], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.signals = TaskSignals()
        self._cancel = threading.Event()
        self.setAutoDelete(False)  # the Python wrapper keeps ``signals`` alive until we drop it

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            result = self.fn(self.signals.progress.emit, self._cancel.is_set)
        except Exception as error:  # reported to the GUI, never lost
            log.exception("task.failed")
            self.signals.failed.emit(error)
        else:
            self.signals.succeeded.emit(result)
        finally:
            self.signals.finished.emit()


class _Relay(QObject):
    """Lives on the GUI thread; its slots are bound methods of a QObject, so cross-thread emissions are
    queued and the callbacks always run on the GUI thread (a bare lambda would run on the worker)."""

    def __init__(self, task: Task, on_success, on_error, on_progress, on_finished) -> None:
        super().__init__()
        self._callbacks = (on_success, on_error, on_progress, on_finished)
        task.signals.succeeded.connect(self.succeeded)
        task.signals.failed.connect(self.failed)
        task.signals.progress.connect(self.progress)
        task.signals.finished.connect(self.finished)

    @Slot(object)
    def succeeded(self, value: object) -> None:
        if self._callbacks[0]:
            self._callbacks[0](value)

    @Slot(object)
    def failed(self, error: object) -> None:
        if self._callbacks[1]:
            self._callbacks[1](error)

    @Slot(object)
    def progress(self, value: object) -> None:
        if self._callbacks[2]:
            self._callbacks[2](value)

    @Slot()
    def finished(self) -> None:
        self._callbacks[3]()


class TaskRunner(QObject):
    """Keeps references to running tasks so neither they nor their signals are garbage-collected."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.pool = QThreadPool.globalInstance()
        self.pool.setMaxThreadCount(max(4, self.pool.maxThreadCount()))
        self._tasks: dict[Task, _Relay] = {}
        self._graveyard: list[object] = []

    def start(
        self,
        fn: Callable[[Callable[[Any], None], Callable[[], bool]], Any],
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
        on_progress: Callable[[Any], None] | None = None,
    ) -> Task:
        task = Task(fn)

        def finished() -> None:
            # run() may still be unwinding on the worker: keep the last finished task alive a little longer.
            self._graveyard = [*self._graveyard[-15:], (task, self._tasks.pop(task, None))]

        self._tasks[task] = _Relay(task, on_success, on_error, on_progress, finished)
        self.pool.start(task)
        return task

    def active(self) -> int:
        """Tasks started and not yet reported finished, whoever started them."""
        return len(self._tasks)

    def cancel_all(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    def wait(self, msecs: int = 5000) -> bool:
        return self.pool.waitForDone(msecs)
