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

    def __init__(
        self,
        doc: Document,
        label: str = "Open",
        parent: QObject | None = None,
        max_history_steps: int = 80,
    ) -> None:
        super().__init__(parent)
        self.doc = doc
        self.history = History(max_steps=max_history_steps)
        self.history.reset(doc, label)
        self._edit_depth = 0
        self._edit_structure = False
        self._saved_entry_id: int | None = self.history.current_entry_id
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
        self._saved_entry_id = self.history.current_entry_id
        self._set_dirty(False)
        self.titleChanged.emit(self.title)

    def mark_dirty(self) -> None:
        """Explicitly mark document dirty (e.g. crash-recovered unsaved project)."""
        self._saved_entry_id = None
        self._set_dirty(True)

    def _sync_dirty(self) -> None:
        cur_id = self.history.current_entry_id
        self._set_dirty(self._saved_entry_id is None or cur_id != self._saved_entry_id)

    def _set_dirty(self, value: bool) -> None:
        if value != self._dirty:
            self._dirty = value
            self.dirtyChanged.emit(value)

    # ------------------------------------------------------------------
    @contextmanager
    def edit(self, label: str, structure: bool = True) -> Iterator[Document]:
        """Context manager for an undoable modification of the document."""
        if self._edit_depth == 0:
            self._edit_structure = structure
        else:
            self._edit_structure = self._edit_structure or structure
        self._edit_depth += 1
        failed = False
        try:
            yield self.doc
        except BaseException:
            failed = True
            raise
        finally:
            self._edit_depth = max(0, self._edit_depth - 1)
            if self._edit_depth == 0:
                eff_structure = self._edit_structure
                self._edit_structure = False
                if failed:
                    self.history.revert_current(self.doc)
                    self.revision += 1
                    self._emit_all(eff_structure)
                else:
                    self.commit(label, eff_structure)

    def commit(self, label: str, structure: bool = True) -> None:
        """Record the current document state as an undo step and notify listeners."""
        self.history.push(self.doc, label)
        self.revision += 1
        self._sync_dirty()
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
        self._sync_dirty()
        self._emit_all(True)

    # ------------------------------------------------------------------
    def set_active(self, layer_id: str | None) -> None:
        """Change the active layer (not an undo step)."""
        if layer_id != self.doc.active_id and (layer_id is None or self.doc.get(layer_id)):
            self.doc.active_id = layer_id
            self.activeLayerChanged.emit(self.doc.active_layer)

    def notify_preview(self) -> None:
        self.previewChanged.emit()

    def active_layer(self) -> Layer | None:
        return self.doc.active_layer
