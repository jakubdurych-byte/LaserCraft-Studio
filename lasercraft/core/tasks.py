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
import time
import traceback
from typing import Any, Callable

from PyQt6 import sip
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
        sig = inspect.signature(fn)
        params = sig.parameters
    except (TypeError, ValueError):
        sig = None
        params = {}
    bound_names: set[str] = set()
    if sig is not None:
        try:
            bound_names = set(sig.bind_partial(*args, **kwargs).arguments.keys())
        except TypeError:
            bound_names = set(kwargs.keys())
    else:
        bound_names = set(kwargs.keys())

    kw_kinds = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    if "progress" in params and params["progress"].kind in kw_kinds and "progress" not in bound_names:
        kwargs["progress"] = progress
    if "token" in params and params["token"].kind in kw_kinds and "token" not in bound_names:
        kwargs["token"] = token
    return fn(*args, **kwargs)


class _Signals(QObject):
    done = pyqtSignal(object)
    error = pyqtSignal(str)
    cancelled = pyqtSignal()
    progress = pyqtSignal(float, str)
    finished = pyqtSignal()


class TaskHandle(QObject):
    def __init__(self, label: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.label = label
        self.token = CancelToken()
        self.signals = _Signals(self)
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
        last_emit = [0.0, -1.0, ""]

        def _safe_emit(signal_obj, *vals) -> None:
            if not sip.isdeleted(sig):
                try:
                    signal_obj.emit(*vals)
                except RuntimeError:
                    pass

        def progress(fraction: float, text: str = "") -> None:
            self.handle.token.check()
            f = float(max(0.0, min(1.0, fraction)))
            t_str = str(text)
            now = time.monotonic()
            # Throttle noisy progress calls to <= 30 Hz unless endpoints or text changed
            if (now - last_emit[0] < 0.033) and abs(f - last_emit[1]) < 0.02 and t_str == last_emit[2] and f not in (0.0, 1.0):
                return
            last_emit[0], last_emit[1], last_emit[2] = now, f, t_str
            _safe_emit(sig.progress, f, t_str)

        try:
            result = call_with_injection(self.fn, self.args, dict(self.kwargs), progress, self.handle.token)
            if self.handle.token.cancelled:
                _safe_emit(sig.cancelled)
            else:
                _safe_emit(sig.done, result)
        except Cancelled:
            _safe_emit(sig.cancelled)
        except MemoryError:
            _safe_emit(sig.error, "Not enough memory to complete the operation. Try a smaller image.")
        except Exception as exc:  # noqa: BLE001 - report every failure to the UI
            traceback.print_exc()
            _safe_emit(sig.error, f"{type(exc).__name__}: {exc}")
        finally:
            _safe_emit(sig.finished)


class TaskManager(QObject):
    """Owns a thread pool; emits aggregated activity for the status bar."""

    activityChanged = pyqtSignal()  # number/labels of running tasks changed
    progressChanged = pyqtSignal(float, str)

    def __init__(self, parent: QObject | None = None, max_threads: int | None = None) -> None:
        super().__init__(parent)
        self.pool = QThreadPool(self)
        if max_threads:
            self.pool.setMaxThreadCount(max_threads)
        self.active: list[TaskHandle] = []
        self._shutting_down = False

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

        def _guarded_done(result: Any) -> None:
            if self._shutting_down or sip.isdeleted(self):
                return
            if handle.token.cancelled:
                if on_cancelled:
                    on_cancelled()
            elif on_done:
                on_done(result)

        def _guarded_error(msg: str) -> None:
            if self._shutting_down or sip.isdeleted(self):
                return
            if handle.token.cancelled:
                if on_cancelled:
                    on_cancelled()
            elif on_error:
                on_error(msg)

        def _guarded_cancelled() -> None:
            if self._shutting_down or sip.isdeleted(self):
                return
            if on_cancelled:
                on_cancelled()

        def _progress(f: float, t: str) -> None:
            if self._shutting_down or sip.isdeleted(self) or handle.token.cancelled:
                return
            handle.fraction, handle.text = f, t
            if on_progress:
                on_progress(f, t)
            avg_f = sum(h.fraction for h in self.active) / max(1, len(self.active))
            self.progressChanged.emit(avg_f, t or handle.label)

        def _finished() -> None:
            self._finish(handle)

        handle.signals.done.connect(_guarded_done)
        handle.signals.error.connect(_guarded_error)
        handle.signals.cancelled.connect(_guarded_cancelled)
        handle.signals.progress.connect(_progress)
        handle.signals.finished.connect(_finished)
        self.active.append(handle)
        self.activityChanged.emit()
        self.pool.start(_Runnable(handle, fn, args, kwargs))
        return handle

    def _finish(self, handle: TaskHandle) -> None:
        handle.running = False
        if sip.isdeleted(self):
            return
        if handle in self.active:
            self.active.remove(handle)
        if not self._shutting_down:
            self.activityChanged.emit()

    def cancel_all(self) -> None:
        for h in list(self.active):
            h.cancel()

    def shutdown(self, msecs: int = 5000) -> bool:
        """Cancel all active workers and wait cleanly before application exit."""
        self._shutting_down = True
        self.cancel_all()
        done = self.pool.waitForDone(msecs)
        self.active.clear()
        return done

    def wait(self, msecs: int = -1) -> bool:
        return self.pool.waitForDone(msecs)
