"""Background task execution with progress reporting and cooperative cancellation.

Usage from UI code::

    handle = tasks.run(
        my_function, arg1, arg2,
        label="Removing background",
        on_done=lambda result: ...,          # called on the GUI thread
        on_error=lambda message: ...,        # optional, GUI thread
        on_progress=lambda frac, text: ...,  # optional, GUI thread
    )
    handle.cancel()

If ``my_function`` accepts keyword arguments ``progress`` and/or ``token`` they are
injected automatically: ``progress(fraction: float, text: str = "")`` and a
:class:`CancelToken` whose ``check()`` raises :class:`Cancelled`.

Worker functions must never touch Qt widgets.
"""

from __future__ import annotations

import inspect
import threading
import traceback
from typing import Any, Callable

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal


class Cancelled(Exception):
    """Raised inside a worker when its task was cancelled."""


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled()


def call_with_injection(fn: Callable, args: tuple, kwargs: dict, progress: Callable, token: CancelToken) -> Any:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    accepts_kw = any(p.kind == p.VAR_KEYWORD for p in params.values())
    if ("progress" in params or accepts_kw) and "progress" not in kwargs:
        kwargs["progress"] = progress
    if ("token" in params or accepts_kw) and "token" not in kwargs:
        kwargs["token"] = token
    return fn(*args, **kwargs)


class _Signals(QObject):
    done = pyqtSignal(object)
    error = pyqtSignal(str)
    cancelled = pyqtSignal()
    progress = pyqtSignal(float, str)
    finished = pyqtSignal()


class TaskHandle(QObject):
    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label
        self.token = CancelToken()
        self.signals = _Signals()
        self.running = True
        self.fraction = 0.0
        self.text = ""

    def cancel(self) -> None:
        self.token.cancel()


class _Runnable(QRunnable):
    def __init__(self, handle: TaskHandle, fn: Callable, args: tuple, kwargs: dict) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.handle = handle
        self.fn = fn
        self.args = args
        self.kwargs = kwargs

    def run(self) -> None:  # executes on a worker thread
        sig = self.handle.signals

        def progress(fraction: float, text: str = "") -> None:
            self.handle.token.check()
            sig.progress.emit(float(max(0.0, min(1.0, fraction))), str(text))

        try:
            result = call_with_injection(self.fn, self.args, dict(self.kwargs), progress, self.handle.token)
            if self.handle.token.cancelled:
                sig.cancelled.emit()
            else:
                sig.done.emit(result)
        except Cancelled:
            sig.cancelled.emit()
        except MemoryError:
            sig.error.emit("Not enough memory to complete the operation. Try a smaller image.")
        except Exception as exc:  # noqa: BLE001 - report every failure to the UI
            traceback.print_exc()
            sig.error.emit(f"{type(exc).__name__}: {exc}")
        finally:
            sig.finished.emit()


class TaskManager(QObject):
    """Owns a thread pool; emits aggregated activity for the status bar."""

    activityChanged = pyqtSignal()  # number/labels of running tasks changed
    progressChanged = pyqtSignal(float, str)

    def __init__(self, parent: QObject | None = None, max_threads: int | None = None) -> None:
        super().__init__(parent)
        self.pool = QThreadPool()
        if max_threads:
            self.pool.setMaxThreadCount(max_threads)
        self.active: list[TaskHandle] = []

    def run(
        self,
        fn: Callable,
        *args: Any,
        label: str = "Working",
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_progress: Callable[[float, str], None] | None = None,
        on_cancelled: Callable[[], None] | None = None,
        **kwargs: Any,
    ) -> TaskHandle:
        handle = TaskHandle(label)
        if on_done:
            handle.signals.done.connect(on_done)
        if on_error:
            handle.signals.error.connect(on_error)
        if on_cancelled:
            handle.signals.cancelled.connect(on_cancelled)
        if on_progress:
            handle.signals.progress.connect(on_progress)

        def _progress(f: float, t: str) -> None:
            handle.fraction, handle.text = f, t
            self.progressChanged.emit(f, t or handle.label)

        handle.signals.progress.connect(_progress)
        handle.signals.finished.connect(lambda: self._finish(handle))
        self.active.append(handle)
        self.activityChanged.emit()
        self.pool.start(_Runnable(handle, fn, args, kwargs))
        return handle

    def _finish(self, handle: TaskHandle) -> None:
        handle.running = False
        if handle in self.active:
            self.active.remove(handle)
        self.activityChanged.emit()

    def cancel_all(self) -> None:
        for h in list(self.active):
            h.cancel()

    def wait(self, msecs: int = -1) -> bool:
        return self.pool.waitForDone(msecs)
