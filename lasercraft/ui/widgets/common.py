"""Reusable design-system widgets used across LaserCraft Studio for visual consistency."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QConicalGradient, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import animations, icons, theme

# Re-export animated building blocks so panels automatically inherit smooth behavior
ToggleSwitch = animations.ToggleSwitch
CollapsibleSection = animations.AnimatedCollapsibleSection


class SegmentedControl(QWidget):
    """Horizontal pill segmented selector for mutually exclusive choices."""

    valueChanged = pyqtSignal(object)

    def __init__(
        self,
        options: list[tuple[str, Any]],
        current: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[tuple[QPushButton, Any]] = []

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        for label, data in options:
            b = QPushButton(label)
            b.setObjectName("PillToggle")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, d=data: self.valueChanged.emit(d))
            self._group.addButton(b)
            self._buttons.append((b, data))
            lay.addWidget(b, 1)

        if current is not None:
            self.setValue(current)
        elif self._buttons:
            self._buttons[0][0].setChecked(True)

    def value(self) -> Any:
        for b, d in self._buttons:
            if b.isChecked():
                return d
        return self._buttons[0][1] if self._buttons else None

    def setValue(self, val: Any) -> None:  # noqa: N802
        for b, d in self._buttons:
            if d == val:
                b.setChecked(True)
                return


class SearchField(QWidget):
    """Clean search input with embedded search icon and clear button."""

    textChanged = pyqtSignal(str)

    def __init__(self, placeholder: str = "Search...", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self.textChanged.emit)
        lay.addWidget(self.edit, 1)

    def text(self) -> str:
        return self.edit.text()

    def setText(self, s: str) -> None:  # noqa: N802
        self.edit.setText(s)


class SliderRow(QWidget):
    """Label + slider + numeric field + optional double-click reset."""

    valueChanged = pyqtSignal(float)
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
        show_reset: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._scale = 10**decimals
        self._default = value
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 3)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.label = QLabel(label)
        top.addWidget(self.label, 1)

        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(decimals)
        self.spin.setRange(minimum, maximum)
        self.spin.setSingleStep(step or (1.0 / self._scale if decimals else 1.0))
        self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(68)
        self.spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.spin.setKeyboardTracking(False)
        top.addWidget(self.spin)

        self.btn_reset: QToolButton | None = None
        if show_reset:
            self.btn_reset = QToolButton()
            self.btn_reset.setObjectName("Flat")
            self.btn_reset.setIcon(icons.icon("reset"))
            self.btn_reset.setIconSize(QSize(13, 13))
            self.btn_reset.setFixedSize(22, 22)
            self.btn_reset.setToolTip(f"Reset {label} to default")
            self.btn_reset.clicked.connect(self._reset_and_commit)
            top.addWidget(self.btn_reset)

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

    def _reset_and_commit(self) -> None:
        self.reset()
        self.valueCommitted.emit(self._default)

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

    def setValue(self, v: float) -> None:  # noqa: N802
        self.spin.blockSignals(True)
        self.slider.blockSignals(True)
        self.spin.setValue(v)
        self.slider.setValue(int(round(v * self._scale)))
        self.spin.blockSignals(False)
        self.slider.blockSignals(False)

    def reset(self) -> None:
        self.setValue(self._default)
        self.valueChanged.emit(self._default)

    def mouseDoubleClickEvent(self, event) -> None:
        self.reset()
        self.valueCommitted.emit(self._default)


# ======================================================================
# Rich Creative Color Picker (SV Square + Hue Bar + HEX / RGB / HSV)
# ======================================================================
class _SVSquare(QWidget):
    """Interactive 2D Saturation/Value color square."""

    svChanged = pyqtSignal(float, float)  # s (0..100), v (0..100)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(170, 128)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._h = 260.0
        self._s = 65.0
        self._v = 95.0
        self._dragging = False

    def set_hsv(self, h: float, s: float, v: float) -> None:
        self._h, self._s, self._v = h % 360.0, max(0.0, min(100.0, s)), max(0.0, min(100.0, v))
        self.update()

    def _pick_at(self, pos: QPointF) -> None:
        s = max(0.0, min(1.0, pos.x() / max(1.0, self.width() - 1.0))) * 100.0
        v = (1.0 - max(0.0, min(1.0, pos.y() / max(1.0, self.height() - 1.0)))) * 100.0
        self._s, self._v = s, v
        self.update()
        self.svChanged.emit(s, v)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._pick_at(event.position())

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._pick_at(event.position())

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        r = max(4, min(8, theme.current().corner_radius))

        # Horizontal: white -> pure hue
        pure = QColor.fromHsvF((self._h % 360.0) / 360.0, 1.0, 1.0)
        g_sat = QLinearGradient(rect.left(), 0, rect.right(), 0)
        g_sat.setColorAt(0.0, QColor(255, 255, 255))
        g_sat.setColorAt(1.0, pure)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(g_sat)
        painter.drawRoundedRect(rect, r, r)

        # Vertical: transparent -> black
        g_val = QLinearGradient(0, rect.top(), 0, rect.bottom())
        g_val.setColorAt(0.0, QColor(0, 0, 0, 0))
        g_val.setColorAt(1.0, QColor(0, 0, 0, 255))
        painter.setBrush(g_val)
        painter.drawRoundedRect(rect, r, r)

        # Border
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(theme.current().border_strong), 1.0))
        painter.drawRoundedRect(rect, r, r)

        # Reticle
        cx = (self._s / 100.0) * (self.width() - 1.0)
        cy = (1.0 - self._v / 100.0) * (self.height() - 1.0)
        painter.setPen(QPen(QColor("#000000"), 2.5))
        painter.drawEllipse(QPointF(cx, cy), 6.0, 6.0)
        painter.setPen(QPen(QColor("#ffffff"), 1.6))
        painter.drawEllipse(QPointF(cx, cy), 6.0, 6.0)
        painter.end()


class _HueBar(QWidget):
    """Horizontal rainbow hue selector bar."""

    hueChanged = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(16)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._h = 260.0
        self._dragging = False

    def set_hue(self, h: float) -> None:
        self._h = h % 360.0
        self.update()

    def _pick(self, x: float) -> None:
        self._h = max(0.0, min(359.9, (x / max(1.0, self.width() - 1.0)) * 360.0))
        self.update()
        self.hueChanged.emit(self._h)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._pick(event.position().x())

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._pick(event.position().x())

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 2.0, self.width() - 1.0, self.height() - 4.0)
        grad = QLinearGradient(rect.left(), 0, rect.right(), 0)
        for i in range(7):
            grad.setColorAt(i / 6.0, QColor.fromHsvF((i / 6.0) % 1.0, 1.0, 1.0))
        painter.setPen(QPen(QColor(theme.current().border_strong), 1.0))
        painter.setBrush(grad)
        painter.drawRoundedRect(rect, 5, 5)

        x = (self._h / 360.0) * (self.width() - 1.0)
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(QPen(QColor("#000000"), 1.5))
        painter.drawRoundedRect(QRectF(x - 4.0, 0.5, 8.0, self.height() - 1.0), 3, 3)
        painter.end()


class ColorInspectorWidget(QWidget):
    """Full-featured interactive HEX / RGB / HSV color picker widget."""

    colorChanged = pyqtSignal(str)

    def __init__(self, color: str = "#8b5cf6", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing = False
        self._hex = theme.sanitize_hex(color, "#8b5cf6")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.sv = _SVSquare()
        self.sv.svChanged.connect(self._on_sv)
        lay.addWidget(self.sv)

        self.hue = _HueBar()
        self.hue.hueChanged.connect(self._on_hue)
        lay.addWidget(self.hue)

        # HEX + Preview swatch row
        hex_row = QHBoxLayout()
        hex_row.setSpacing(6)
        self.swatch = QFrame()
        self.swatch.setFixedSize(44, 26)
        hex_row.addWidget(self.swatch)
        hex_row.addWidget(QLabel("HEX"))
        self.ed_hex = QLineEdit()
        self.ed_hex.setMaxLength(7)
        self.ed_hex.editingFinished.connect(self._on_hex_edited)
        hex_row.addWidget(self.ed_hex, 1)
        lay.addLayout(hex_row)

        # RGB row
        rgb_row = QHBoxLayout()
        rgb_row.setSpacing(4)
        self.sp_r, self.sp_g, self.sp_b = QSpinBox(), QSpinBox(), QSpinBox()
        for lbl, sp in (("R", self.sp_r), ("G", self.sp_g), ("B", self.sp_b)):
            sp.setRange(0, 255)
            sp.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.valueChanged.connect(self._on_rgb)
            l = QLabel(lbl)
            l.setObjectName("Hint")
            rgb_row.addWidget(l)
            rgb_row.addWidget(sp, 1)
        lay.addLayout(rgb_row)

        # HSV row
        hsv_row = QHBoxLayout()
        hsv_row.setSpacing(4)
        self.sp_h, self.sp_s, self.sp_v = QSpinBox(), QSpinBox(), QSpinBox()
        for lbl, sp, mx, suf in (("H", self.sp_h, 359, "°"), ("S", self.sp_s, 100, "%"), ("V", self.sp_v, 100, "%")):
            sp.setRange(0, mx)
            sp.setSuffix(suf)
            sp.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.valueChanged.connect(self._on_hsv_spin)
            l = QLabel(lbl)
            l.setObjectName("Hint")
            hsv_row.addWidget(l)
            hsv_row.addWidget(sp, 1)
        lay.addLayout(hsv_row)

        self.setColor(self._hex, emit=False)

    def color(self) -> str:
        return self._hex

    def setColor(self, hex_color: str, emit: bool = False) -> None:  # noqa: N802
        self._hex = theme.sanitize_hex(hex_color, self._hex)
        r, g, b = theme.hex_to_rgb(self._hex)
        h, s, v = theme.hex_to_hsv(self._hex)
        self._syncing = True
        self.sv.set_hsv(h, s, v)
        self.hue.set_hue(h)
        self.ed_hex.setText(self._hex.upper())
        self.sp_r.setValue(r)
        self.sp_g.setValue(g)
        self.sp_b.setValue(b)
        self.sp_h.setValue(int(round(h)) % 360)
        self.sp_s.setValue(int(round(s)))
        self.sp_v.setValue(int(round(v)))
        pal = theme.current()
        self.swatch.setStyleSheet(
            f"background: {self._hex}; border: 1px solid {pal.border_strong}; border-radius: {max(3, pal.corner_radius - 2)}px;"
        )
        self._syncing = False
        if emit:
            self.colorChanged.emit(self._hex)

    def _on_sv(self, s: float, v: float) -> None:
        if self._syncing:
            return
        self.setColor(theme.hsv_to_hex(self.hue._h, s, v), emit=True)

    def _on_hue(self, h: float) -> None:
        if self._syncing:
            return
        self.setColor(theme.hsv_to_hex(h, self.sv._s, self.sv._v), emit=True)

    def _on_hex_edited(self) -> None:
        if self._syncing:
            return
        txt = self.ed_hex.text().strip()
        if not txt.startswith("#"):
            txt = "#" + txt
        if theme.is_valid_hex(txt) or (len(txt) == 4 and txt.startswith("#")):
            self.setColor(txt, emit=True)
        else:
            self.ed_hex.setText(self._hex.upper())

    def _on_rgb(self) -> None:
        if self._syncing:
            return
        self.setColor(theme.rgb_to_hex(self.sp_r.value(), self.sp_g.value(), self.sp_b.value()), emit=True)

    def _on_hsv_spin(self) -> None:
        if self._syncing:
            return
        self.setColor(theme.hsv_to_hex(self.sp_h.value(), self.sp_s.value(), self.sp_v.value()), emit=True)


class ColorButton(QPushButton):
    """Swatch button opening a color picker. ``color`` is '#RRGGBB' or None (transparent)."""

    colorChanged = pyqtSignal(object)

    def __init__(
        self,
        color: str | None = "#000000",
        allow_none: bool = False,
        alpha: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._color = color
        self._allow_none = allow_none
        self._alpha = alpha
        self.setFixedSize(QSize(44, 24))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self) -> str | None:
        return self._color

    def setColor(self, color: str | None) -> None:  # noqa: N802
        self._color = color
        self._refresh()

    def _refresh(self) -> None:
        pal = theme.current()
        r = max(3, min(8, pal.corner_radius - 2))
        if self._color is None:
            self.setStyleSheet(
                f"QPushButton {{ background: qlineargradient(x1:0,y1:1,x2:1,y2:0, stop:0 {pal.field}, stop:0.46 {pal.field},"
                f" stop:0.5 {pal.danger}, stop:0.54 {pal.field}, stop:1 {pal.field}); border: 1px solid {pal.border_strong};"
                f" border-radius: {r}px; min-height: 0px; padding: 0px; }}"
            )
            self.setToolTip("None (transparent) — right-click to clear")
        else:
            self.setStyleSheet(
                f"QPushButton {{ background: {self._color}; border: 1px solid {pal.border_strong};"
                f" border-radius: {r}px; min-height: 0px; padding: 0px; }}"
                f"QPushButton:hover {{ border-color: {pal.accent}; }}"
            )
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


class PanelPage(QScrollArea):
    """Vertically scrolling page of animated collapsible sections for docks & side panels."""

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
        self.layout_.setSpacing(0)
        self.layout_.addStretch(1)
        self.setWidget(inner)

    def add(self, w: QWidget) -> QWidget:
        self.layout_.insertWidget(self.layout_.count() - 1, w)
        return w

    def section(self, title: str, expanded: bool = True) -> CollapsibleSection:
        sec = CollapsibleSection(title, expanded)
        self.add(sec)
        return sec


def form_row(label: str, widget: QWidget, label_width: int = 92) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(theme.SPACE_M)
    lbl = QLabel(label)
    lbl.setFixedWidth(label_width)
    row.addWidget(lbl)
    row.addWidget(widget, 1)
    return row


def switch_row(label: str, checked: bool, on_toggle: Callable[[bool], None] | None = None, description: str = "") -> tuple[QWidget, ToggleSwitch]:
    """Modern preference row with label, optional hint subtitle, and animated ToggleSwitch."""
    host = QWidget()
    lay = QHBoxLayout(host)
    lay.setContentsMargins(0, 3, 0, 3)
    lay.setSpacing(10)

    txt = QVBoxLayout()
    txt.setSpacing(1)
    t = QLabel(label)
    txt.addWidget(t)
    if description:
        h = hint(description)
        txt.addWidget(h)
    lay.addLayout(txt, 1)

    sw = ToggleSwitch(checked)
    if on_toggle:
        sw.toggled.connect(on_toggle)
    lay.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
    return host, sw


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


def combo(
    items: list[tuple[str, Any]],
    current: Any = None,
    on_change: Callable[[Any], None] | None = None,
    tooltip: str = "",
) -> QComboBox:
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


def button(
    text: str,
    icon_name: str | None = None,
    on_click: Callable | None = None,
    primary: bool = False,
    tooltip: str = "",
    danger: bool = False,
    tertiary: bool = False,
    checkable: bool = False,
    pill: bool = False,
) -> QPushButton:
    """Consistent styled button factory covering Primary, Secondary, Tertiary, Danger & Pill styles."""
    b = QPushButton(text)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        tint = "accent_text" if primary else ("danger" if danger else None)
        b.setIcon(icons.icon(icon_name, tint))
    if primary:
        b.setObjectName("Primary")
    elif danger:
        b.setObjectName("Danger")
    elif tertiary:
        b.setObjectName("Tertiary")
    elif pill:
        b.setObjectName("PillToggle")
    if checkable:
        b.setCheckable(True)
    if tooltip:
        b.setToolTip(tooltip)
    if on_click:
        b.clicked.connect(lambda _=False: on_click())
    return b


def tool_button(
    icon_name: str,
    tooltip: str,
    on_click: Callable | None = None,
    checkable: bool = False,
    size: int = 18,
) -> QToolButton:
    b = QToolButton()
    b.setIcon(icons.icon(icon_name))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tooltip)
    b.setCheckable(checkable)
    b.setAutoRaise(True)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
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
    """Centered emblem + title + hint + action buttons for empty panels."""

    def __init__(self, icon_name: str, title: str, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, 42, theme.current().accent))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(ic)
        t = QLabel(title)
        t.setObjectName("SubHeading")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
