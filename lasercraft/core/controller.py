"""Qt-aware controller wrapping a :class:`Document` with history and change signals.

All UI code should modify documents through a controller:

.. code-block:: python

    with ctrl.edit("Gaussian Blur"):
        layer = ctrl.doc.active_raster()
        layer.image = gaussian_blur(layer.image, 3.0)   # assign a NEW array

The ``edit`` context manager records an undo step and emits ``changed`` when the block
finishes successfully, or reverts the document if the block raises.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

from PyQt6.QtCore import QObject, pyqtSignal

from .document import Document, Layer
from .history import History


class DocumentController(QObject):
    #: Emitted after any committed modification (pixels, layers, shapes, canvas size ...).
    changed = pyqtSignal()
    #: Emitted when the layer tree structure / properties change (subset of ``changed``).
    layersChanged = pyqtSignal()
    activeLayerChanged = pyqtSignal(object)  # Layer | None
    selectionChanged = pyqtSignal()
    historyChanged = pyqtSignal()
    #: Lightweight repaint request for transient (uncommitted) previews.
    previewChanged = pyqtSignal()
    dirtyChanged = pyqtSignal(bool)
    titleChanged = pyqtSignal(str)

    def __init__(self, doc: Document, label: str = "Open", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.doc = doc
        self.history = History()
        self.history.reset(doc, label)
        self._edit_depth = 0
        self._saved_index = 0
        self._dirty = False
        self.revision = 0  # increments on every committed change (used by caches)

    # ------------------------------------------------------------------
    @property
    def title(self) -> str:
        if self.doc.project_path:
            return os.path.basename(self.doc.project_path)
        return self.doc.name

    @property
    def dirty(self) -> bool:
        return self._dirty

    def mark_saved(self) -> None:
        self._saved_index = self.history.index
        self._set_dirty(False)
        self.titleChanged.emit(self.title)

    def _set_dirty(self, value: bool) -> None:
        if value != self._dirty:
            self._dirty = value
            self.dirtyChanged.emit(value)

    # ------------------------------------------------------------------
    @contextmanager
    def edit(self, label: str, structure: bool = True) -> Iterator[Document]:
        """Context manager for an undoable modification of the document."""
        self._edit_depth += 1
        try:
            yield self.doc
        except Exception:
            self._edit_depth -= 1
            if self._edit_depth == 0:
                self.history.revert_current(self.doc)
                self._emit_all(structure)
            raise
        self._edit_depth -= 1
        if self._edit_depth == 0:
            self.commit(label, structure)

    def commit(self, label: str, structure: bool = True) -> None:
        """Record the current document state as an undo step and notify listeners."""
        self.history.push(self.doc, label)
        self.revision += 1
        self._set_dirty(self.history.index != self._saved_index)
        self._emit_all(structure)

    def _emit_all(self, structure: bool = True) -> None:
        if structure:
            self.layersChanged.emit()
        self.selectionChanged.emit()
        self.activeLayerChanged.emit(self.doc.active_layer)
        self.historyChanged.emit()
        self.changed.emit()

    # ------------------------------------------------------------------
    def undo(self) -> str | None:
        label = self.history.undo(self.doc)
        if label is not None:
            self._after_history_move()
        return label

    def redo(self) -> str | None:
        label = self.history.redo(self.doc)
        if label is not None:
            self._after_history_move()
        return label

    def jump(self, index: int) -> None:
        if self.history.jump(self.doc, index):
            self._after_history_move()

    def _after_history_move(self) -> None:
        self.revision += 1
        self._set_dirty(self.history.index != self._saved_index)
        self._emit_all(True)

    # ------------------------------------------------------------------
    def set_active(self, layer_id: str | None) -> None:
        """Change the active layer (not an undo step)."""
        if layer_id != self.doc.active_id and (layer_id is None or self.doc.get(layer_id)):
            self.doc.active_id = layer_id
            self.activeLayerChanged.emit(self.doc.active_layer)
            self.layersChanged.emit()

    def notify_preview(self) -> None:
        self.previewChanged.emit()

    def active_layer(self) -> Layer | None:
        return self.doc.active_layer
