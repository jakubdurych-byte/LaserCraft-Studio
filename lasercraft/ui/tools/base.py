"""Base class for interactive canvas tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import QObject, QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QCursor, QKeyEvent, QMouseEvent, QPainter
from PyQt6.QtWidgets import QWidget

if TYPE_CHECKING:
    from lasercraft.ui.canvas import StudioCanvas


class CanvasTool(QObject):
    """Base interface for every tool active on :class:`StudioCanvas`.

    Coordinates passed to mouse handlers are in **document pixels** (``doc_pt``),
    alongside the raw Qt ``event`` for modifiers and widget coordinates.
    """

    optionsChanged = pyqtSignal()
    statusMessage = pyqtSignal(str)

    id: str = "base"
    name: str = "Tool"
    icon_name: str = "select"
    shortcut: str = ""
    group: str = "general"  # general | selection | raster | vector
    tooltip: str = ""

    def __init__(self, canvas: "StudioCanvas") -> None:
        super().__init__(canvas)
        self.canvas = canvas

    def cursor(self) -> Qt.CursorShape | QCursor:
        return Qt.CursorShape.ArrowCursor

    def activate(self) -> None:
        pass

    def deactivate(self) -> None:
        pass

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        return False

    def mouse_double_click(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        return False

    def key_press(self, event: QKeyEvent) -> bool:
        return False

    def key_release(self, event: QKeyEvent) -> bool:
        return False

    def handles_right_click(self) -> bool:
        return False

    def paint_overlay(self, painter: QPainter) -> None:
        """Draw tool-specific overlays in **widget coordinates** (use ``canvas.doc_to_widget``)."""
        pass

    def build_options_widget(self) -> QWidget | None:
        """Optional context-sensitive toolbar widget shown in the top options bar."""
        return None
