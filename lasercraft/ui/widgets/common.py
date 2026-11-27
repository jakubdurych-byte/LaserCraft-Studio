"""Reusable design-system widgets. Use these in every panel for a consistent look."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import icons, theme


class SliderRow(QWidget):
    """Label + slider + numeric field. Works with ints or floats (``decimals`` > 0)."""

    valueChanged = pyqtSignal(float)
    #: Emitted when the user releases the slider / finishes editing (good for expensive previews).
    valueCommitted = pyqtSignal(float)

    def __init__(
        self,
        label: str,
        minimum: float,
        maximum: float,
        value: float,
        decimals: int = 0,
        suffix: str = "",
        step: float | None = None,
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._scale = 10 ** decimals
        self._default = value
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.label = QLabel(label)
        top.addWidget(self.label, 1)
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(decimals)
        self.spin.setRange(minimum, maximum)
        self.spin.setSingleStep(step or (1.0 / self._scale if decimals else 1.0))
        self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(78)
        self.spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.spin.setKeyboardTracking(False)
        top.addWidget(self.spin)
        lay.addLayout(top)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(round(minimum * self._scale)), int(round(maximum * self._scale)))
        lay.addWidget(self.slider)
        if tooltip:
            self.setToolTip(tooltip)
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(lambda: self.valueCommitted.emit(self.value()))
        self.spin.valueChanged.connect(self._on_spin)
        self.spin.editingFinished.connect(lambda: self.valueCommitted.emit(self.value()))
        self.setValue(value)

    def _on_slider(self, v: int) -> None:
        val = v / self._scale
        self.spin.blockSignals(True)
        self.spin.setValue(val)
        self.spin.blockSignals(False)
        self.valueChanged.emit(val)
        if not self.slider.isSliderDown():
            self.valueCommitted.emit(val)

    def _on_spin(self, val: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(val * self._scale)))
        self.slider.blockSignals(False)
        self.valueChanged.emit(val)

    def value(self) -> float:
        return self.spin.value()

    def int_value(self) -> int:
        return int(round(self.spin.value()))

    def setValue(self, v: float) -> None:  # noqa: N802 (Qt naming)
        self.spin.blockSignals(True)
        self.slider.blockSignals(True)
        self.spin.setValue(v)
        self.slider.setValue(int(round(v * self._scale)))
        self.spin.blockSignals(False)
        self.slider.blockSignals(False)

    def reset(self) -> None:
        self.setValue(self._default)
        self.valueChanged.emit(self._default)

    def mouseDoubleClickEvent(self, event) -> None:  # double-click label to reset
        self.reset()
        self.valueCommitted.emit(self._default)


class ColorButton(QPushButton):
    """Swatch button opening a color dialog. ``color`` is '#RRGGBB' or None (none/transparent)."""

    colorChanged = pyqtSignal(object)

    def __init__(self, color: str | None = "#000000", allow_none: bool = False, alpha: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self._allow_none = allow_none
        self._alpha = alpha
        self.setFixedSize(QSize(40, 22))
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self) -> str | None:
        return self._color

    def setColor(self, color: str | None) -> None:  # noqa: N802
        self._color = color
        self._refresh()

    def _refresh(self) -> None:
        pal = theme.current()
        if self._color is None:
            self.setStyleSheet(
                f"QPushButton {{ background: qlineargradient(x1:0,y1:1,x2:1,y2:0, stop:0 {pal.field}, stop:0.46 {pal.field},"
                f" stop:0.5 {pal.danger}, stop:0.54 {pal.field}, stop:1 {pal.field}); border: 1px solid {pal.border_strong}; }}"
            )
            self.setToolTip("None (transparent)")
        else:
            self.setStyleSheet(f"QPushButton {{ background: {self._color}; border: 1px solid {pal.border_strong}; }}")
            self.setToolTip(self._color.upper())

    def _pick(self) -> None:
        initial = QColor(self._color or "#000000")
        opts = QColorDialog.ColorDialogOption.ShowAlphaChannel if self._alpha else QColorDialog.ColorDialogOption(0)
        col = QColorDialog.getColor(initial, self, "Choose Color", opts)
        if col.isValid():
            self._color = col.name(QColor.NameFormat.HexArgb if self._alpha else QColor.NameFormat.HexRgb).upper()
            self._refresh()
            self.colorChanged.emit(self._color)

    def contextMenuEvent(self, event) -> None:
        if self._allow_none:
            self._color = None
            self._refresh()
            self.colorChanged.emit(None)


class CollapsibleSection(QWidget):
    """Panel section with a clickable header that collapses its content."""

    def __init__(self, title: str, expanded: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.header = QToolButton()
        self.header.setObjectName("SectionHeader")
        self.header.setText(title.upper())
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.toggled.connect(self._toggle)
        lay.addWidget(self.header)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(theme.SPACE_L, theme.SPACE_M, theme.SPACE_L, theme.SPACE_L)
        self.body_layout.setSpacing(theme.SPACE_M)
        lay.addWidget(self.body)
        self._toggle(expanded)

    def _toggle(self, on: bool) -> None:
        self.header.setIcon(icons.icon("chevron_down" if on else "chevron_right"))
        self.body.setVisible(on)

    def addWidget(self, w: QWidget, stretch: int = 0) -> QWidget:  # noqa: N802
        self.body_layout.addWidget(w, stretch)
        return w

    def addLayout(self, layout) -> None:  # noqa: N802
        self.body_layout.addLayout(layout)

    def addRow(self, label: str, widget: QWidget) -> QWidget:  # noqa: N802
        self.body_layout.addLayout(form_row(label, widget))
        return widget


class PanelPage(QScrollArea):
    """Vertically scrolling page of sections for docks and side panels."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PanelScroll")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner.setObjectName("Panel")
        self.layout_ = QVBoxLayout(inner)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(1)
        self.layout_.addStretch(1)
        self.setWidget(inner)

    def add(self, w: QWidget) -> QWidget:
        self.layout_.insertWidget(self.layout_.count() - 1, w)
        return w

    def section(self, title: str, expanded: bool = True) -> CollapsibleSection:
        sec = CollapsibleSection(title, expanded)
        self.add(sec)
        return sec


def form_row(label: str, widget: QWidget, label_width: int = 84) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(theme.SPACE_M)
    lbl = QLabel(label)
    lbl.setFixedWidth(label_width)
    lbl.setObjectName("Hint") if False else None
    row.addWidget(lbl)
    row.addWidget(widget, 1)
    return row


def hint(text: str, wrap: bool = True) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Hint")
    lbl.setWordWrap(wrap)
    return lbl


def section_title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("SectionTitle")
    return lbl


def separator() -> QFrame:
    f = QFrame()
    f.setObjectName("Separator")
    f.setFrameShape(QFrame.Shape.HLine)
    return f


def combo(items: list[tuple[str, Any]], current: Any = None, on_change: Callable[[Any], None] | None = None,
          tooltip: str = "") -> QComboBox:
    """Combo box from (label, data) pairs."""
    c = QComboBox()
    for label, data in items:
        c.addItem(label, data)
    if current is not None:
        idx = c.findData(current)
        if idx >= 0:
            c.setCurrentIndex(idx)
    if on_change:
        c.currentIndexChanged.connect(lambda _i: on_change(c.currentData()))
    if tooltip:
        c.setToolTip(tooltip)
    return c


def button(text: str, icon_name: str | None = None, on_click: Callable | None = None, primary: bool = False,
           tooltip: str = "", danger: bool = False) -> QPushButton:
    b = QPushButton(text)
    if icon_name:
        b.setIcon(icons.icon(icon_name, theme.current().accent_text if primary else None))
    if primary:
        b.setObjectName("Primary")
    elif danger:
        b.setObjectName("Danger")
    if tooltip:
        b.setToolTip(tooltip)
    if on_click:
        b.clicked.connect(lambda _=False: on_click())
    return b


def tool_button(icon_name: str, tooltip: str, on_click: Callable | None = None, checkable: bool = False,
                size: int = 18) -> QToolButton:
    b = QToolButton()
    b.setIcon(icons.icon(icon_name))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tooltip)
    b.setCheckable(checkable)
    b.setAutoRaise(True)
    if on_click:
        b.clicked.connect(lambda _=False: on_click())
    return b


def hbox(*widgets: QWidget | None, spacing: int = theme.SPACE_M, stretch_last: bool = False) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(spacing)
    row.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        if w is None:
            row.addStretch(1)
        else:
            row.addWidget(w)
    if stretch_last:
        row.addStretch(1)
    return row


class EmptyState(QWidget):
    """Centered icon + title + hint, used when a panel or workspace has nothing to show."""

    def __init__(self, icon_name: str, title: str, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, 40, theme.current().text_faint))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(ic)
        t = QLabel(title)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t.setStyleSheet("font-weight: 600; font-size: 14px;")
        lay.addWidget(t)
        if text:
            h = hint(text)
            h.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(h)
        self.actions_layout = QHBoxLayout()
        self.actions_layout.addStretch(1)
        lay.addLayout(self.actions_layout)
        self.actions_layout.addStretch(1)
        lay.addStretch(2)

    def add_action(self, btn: QPushButton) -> None:
        self.actions_layout.insertWidget(self.actions_layout.count() - 1, btn)


def themed_icon(name: str) -> QIcon:
    return icons.icon(name)
