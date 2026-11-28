"""Theme Studio V2 — Expressive Theme Platform, Component Mixer & Live Studio Preview."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Callable

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, preferences, theme
from .widgets.common import (
    ColorInspectorWidget,
    SearchField,
    SegmentedControl,
    SliderRow,
    ToggleSwitch,
    button,
    combo,
    form_row,
    hbox,
    hint,
    section_title,
    separator,
    switch_row,
)

COLOR_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Accents & Highlights",
        [
            ("accent", "Primary Accent"),
            ("accent_secondary", "Secondary Accent"),
            ("accent_hover", "Accent Hover"),
            ("accent_text", "Accent Foreground"),
            ("selection", "Selected State"),
            ("highlight", "Highlight Tint"),
        ],
    ),
    (
        "Backgrounds & Surfaces",
        [
            ("window", "Window Background"),
            ("panel", "Panel Surface"),
            ("panel_alt", "Elevated Surface"),
            ("sidebar", "Rail / Sidebar"),
            ("toolbar", "Tool Rail"),
            ("pasteboard", "Canvas Surround"),
        ],
    ),
    (
        "Controls, Borders & Dividers",
        [
            ("button", "Button Background"),
            ("button_hover", "Button Hover"),
            ("field", "Input Field"),
            ("field_hover", "Hover Surface"),
            ("border", "Subtle Border"),
            ("border_strong", "Strong Border"),
            ("divider", "Hairline Divider"),
        ],
    ),
    (
        "Typography Colors",
        [
            ("text", "Primary Text"),
            ("text_dim", "Secondary Text"),
            ("text_faint", "Muted / Hint"),
        ],
    ),
    (
        "Semantic Status",
        [
            ("success", "Success"),
            ("warning", "Warning"),
            ("danger", "Error / Destructive"),
            ("info", "Info"),
        ],
    ),
]


class _ThemeSwatchCard(QPushButton):
    """Visual gallery tile showing a theme's miniature V2 layout, palette & personality."""

    def __init__(self, spec: theme.ThemeSpec, active: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("ThemeCard")
        self.setCheckable(True)
        self.setChecked(active)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(72)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{spec.name}\n{spec.description}")

    def paintEvent(self, event) -> None:
        p = self.spec
        cur = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        r = max(5, cur.corner_radius)

        painter.setBrush(QColor(p.window))
        border_col = QColor(cur.accent if self.isChecked() else (cur.border_strong if self.underMouse() else p.border_strong))
        painter.setPen(QPen(border_col, 2.0 if self.isChecked() else 1.0))
        painter.drawRoundedRect(rect, r, r)

        # Miniature left workflow rail strip
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.sidebar))
        painter.drawRoundedRect(QRectF(rect.left() + 5, rect.top() + 5, 14, rect.height() - 10), 3, 3)
        painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(QRectF(rect.left() + 6, rect.top() + 10, 2.5, 12), 1.2, 1.2)
        painter.drawEllipse(QRectF(rect.left() + 10, rect.top() + 12, 6, 6))

        # Top preview strip + palette dots
        top_x = rect.left() + 24
        top_w = rect.width() - 30
        painter.setBrush(QColor(p.panel))
        painter.drawRoundedRect(QRectF(top_x, rect.top() + 6, top_w, 14), 3, 3)

        dots = (p.accent, p.accent_secondary, p.panel_alt, p.text)
        dx = rect.right() - 10
        for col in reversed(dots):
            painter.setBrush(QColor(col))
            painter.setPen(QPen(QColor(p.border_strong), 0.7))
            painter.drawEllipse(QRectF(dx - 7, rect.top() + 9.5, 7, 7))
            dx -= 10

        # Theme Name
        f = QFont()
        f.setPointSize(9)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(top_x + 2, rect.top() + 25, top_w - 50, 18), Qt.AlignmentFlag.AlignLeft, p.name)

        # Style tag
        tag = "Custom" if not p.builtin else ("Dark" if p.dark else "Light")
        f2 = QFont()
        f2.setPointSize(7)
        painter.setFont(f2)
        painter.setPen(QColor(p.text_dim))
        painter.drawText(QRectF(rect.right() - 52, rect.top() + 27, 44, 14), Qt.AlignmentFlag.AlignRight, tag)

        # Description line
        f3 = QFont()
        f3.setPointSize(8)
        painter.setFont(f3)
        painter.setPen(QColor(p.text_faint))
        desc = p.description or ("Dark studio" if p.dark else "Light studio")
        elided = painter.fontMetrics().elidedText(desc, Qt.TextElideMode.ElideRight, int(top_w - 4))
        painter.drawText(QRectF(top_x + 2, rect.top() + 46, top_w - 4, 18), Qt.AlignmentFlag.AlignLeft, elided)
        painter.end()


class _GradientPreviewStrip(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(32)
        self._spec = theme.current()

    def set_spec(self, spec: theme.ThemeSpec) -> None:
        self._spec = spec
        self.update()

    def paintEvent(self, event) -> None:
        p = self._spec
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        if p.gradient_enabled:
            grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
            grad.setColorAt(0.0, QColor(p.gradient_start))
            grad.setColorAt(1.0, QColor(p.gradient_end))
            painter.setBrush(grad)
        else:
            painter.setBrush(QColor(p.accent))
        painter.setPen(QPen(QColor(p.border_strong), 1.0))
        painter.drawRoundedRect(rect, max(4, p.corner_radius), max(4, p.corner_radius))

        f = QFont()
        f.setPointSize(8)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(p.accent_text))
        label = (
            f"Gradient {p.gradient_angle}° ({p.gradient_start.upper()} → {p.gradient_end.upper()})"
            if p.gradient_enabled
            else f"Solid Accent ({p.accent.upper()})"
        )
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()


class _StudioMiniPreview(QWidget):
    """Custom-painted miniature of the V2 LaserCraft Studio layout using the draft ThemeSpec."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(220)
        self._spec = theme.current()

    def set_spec(self, spec: theme.ThemeSpec) -> None:
        self._spec = spec
        self.update()

    def paintEvent(self, event) -> None:
        p = self._spec
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        r = max(3, min(12, p.corner_radius))

        outer = QRectF(1, 1, w - 2, h - 2)
        painter.setBrush(QColor(p.window))
        painter.setPen(QPen(QColor(p.border_strong), max(1, p.border_width)))
        painter.drawRoundedRect(outer, r, r)

        # Unified Top Application Bar
        top_h = 26.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.window))
        painter.drawRoundedRect(QRectF(2, 2, w - 4, top_h), r, r)
        painter.setPen(QPen(QColor(p.divider), 1.0))
        painter.drawLine(QPointF(2, top_h), QPointF(w - 2, top_h))

        # Brand dot + centered doc tab + export button
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.accent))
        painter.drawEllipse(QRectF(10, 9, 8, 8))
        painter.setBrush(QColor(p.panel_alt))
        painter.drawRoundedRect(QRectF(36, 7, 68, 13), max(2, r // 2), max(2, r // 2))
        cta = QRectF(w - 48, 6, 40, 15)
        painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(cta, max(2, r // 2), max(2, r // 2))

        sb_h = 18.0
        body_y = top_h + 1
        body_h = h - top_h - sb_h - 2

        # Far-left Vertical Workflow Rail
        rail_w = 22.0
        painter.setBrush(QColor(p.sidebar))
        painter.drawRect(QRectF(2, body_y, rail_w, body_h))
        for i in range(5):
            ry = body_y + 8 + i * 20
            if i == 1:
                painter.setBrush(QColor(p.accent))
                painter.drawRoundedRect(QRectF(3, ry + 1, 2.5, 11), 1, 1)
            painter.setBrush(QColor(p.selection if i == 1 else p.field))
            painter.drawRoundedRect(QRectF(7, ry, 13, 13), 3, 3)

        # Left Grouped Tool Rail
        tb_x = 2 + rail_w
        tb_w = 18.0
        painter.setBrush(QColor(p.toolbar))
        painter.drawRect(QRectF(tb_x, body_y, tb_w, body_h))
        for i in range(6):
            painter.setBrush(QColor(p.selection if i == 0 else p.field))
            painter.drawRoundedRect(QRectF(tb_x + 4, body_y + 8 + i * 18, 10, 10), 2, 2)

        # Right Unified Inspector
        insp_w = min(118.0, w * 0.32)
        insp_x = w - insp_w - 2
        painter.setBrush(QColor(p.panel))
        painter.drawRect(QRectF(insp_x, body_y, insp_w, body_h))

        # Inspector header + slider + layers drawer
        painter.setBrush(QColor(p.sidebar))
        painter.drawRect(QRectF(insp_x + 1, body_y, insp_w - 1, 16))
        painter.setBrush(QColor(p.accent))
        painter.drawRect(QRectF(insp_x + 8, body_y + 14, 28, 2))
        painter.setBrush(QColor(p.field_hover))
        painter.drawRoundedRect(QRectF(insp_x + 10, body_y + 28, insp_w - 20, 3), 1.5, 1.5)
        painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(QRectF(insp_x + 10, body_y + 28, (insp_w - 20) * 0.62, 3), 1.5, 1.5)
        # Layers split
        ly_y = body_y + body_h * 0.56
        painter.setBrush(QColor(p.sidebar))
        painter.drawRect(QRectF(insp_x + 1, ly_y, insp_w - 1, 13))
        for i in range(2):
            painter.setBrush(QColor(p.selection if i == 0 else p.panel_alt))
            painter.drawRoundedRect(QRectF(insp_x + 8, ly_y + 18 + i * 18, insp_w - 16, 13), 3, 3)

        # Canvas Pasteboard + Artboard + Floating HUD
        cv_x = tb_x + tb_w
        cv_rect = QRectF(cv_x, body_y, insp_x - cv_x, body_h)
        painter.setBrush(QColor(p.pasteboard))
        painter.drawRect(cv_rect)

        art = cv_rect.adjusted(22, 18, -22, -26)
        if p.shadow_intensity > 0:
            painter.setBrush(QColor(0, 0, 0, min(110, p.shadow_intensity)))
            painter.drawRoundedRect(art.translated(2, 4), 2, 2)
        painter.setBrush(QColor("#ffffff" if not p.dark else "#181b24"))
        painter.setPen(QPen(QColor(p.border_strong), 1.0))
        painter.drawRect(art)

        # Sample vector emblem
        cx, cy = art.center().x(), art.center().y()
        c1 = QColor(p.accent)
        c1.setAlpha(65)
        painter.setPen(QPen(QColor(p.accent), 1.8))
        painter.setBrush(c1)
        painter.drawEllipse(QRectF(cx - 22, cy - 16, 32, 32))
        c2 = QColor(p.accent_secondary)
        c2.setAlpha(70)
        painter.setPen(QPen(QColor(p.accent_secondary), 1.6))
        painter.setBrush(c2)
        painter.drawRoundedRect(QRectF(cx - 4, cy - 12, 30, 24), 4, 4)

        # Floating bottom HUD pill on canvas
        hud_w = min(84.0, cv_rect.width() - 24)
        hud_r = QRectF(cv_rect.center().x() - hud_w / 2.0, cv_rect.bottom() - 16, hud_w, 11)
        painter.setBrush(QColor(p.panel_alt))
        painter.setPen(QPen(QColor(p.border_strong), 0.8))
        painter.drawRoundedRect(hud_r, 5, 5)

        # Hairline dividers
        painter.setPen(QPen(QColor(p.divider), 1.0))
        painter.drawLine(QPointF(tb_x, body_y), QPointF(tb_x, body_y + body_h))
        painter.drawLine(QPointF(cv_x, body_y), QPointF(cv_x, body_y + body_h))
        painter.drawLine(QPointF(insp_x, body_y), QPointF(insp_x, body_y + body_h))

        # Status bar
        sb_rect = QRectF(2, h - sb_h - 1, w - 4, sb_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.window))
        painter.drawRect(sb_rect)
        painter.setPen(QPen(QColor(p.divider), 1.0))
        painter.drawLine(QPointF(2, sb_rect.top()), QPointF(w - 2, sb_rect.top()))
        f = QFont()
        f.setPointSize(7)
        painter.setFont(f)
        painter.setPen(QColor(p.text_dim))
        painter.drawText(
            sb_rect.adjusted(8, 0, -8, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"{p.name}  ·  {p.panel_style.title()}  ·  {p.canvas_style.replace('_', ' ').title()}",
        )
        painter.end()


class ThemeStudioDialog(QDialog):
    """Creative visual Theme Studio V2 with Preset Gallery, Component Mixer & Live Preview."""

    liveThemeChanged = pyqtSignal(object)

    def __init__(
        self,
        initial_spec: theme.ThemeSpec,
        on_live_preview: Callable[[theme.ThemeSpec], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Theme Studio — LaserCraft Studio")
        self.resize(1240, 770)
        self.setMinimumSize(940, 600)

        self._original_spec = initial_spec
        self._base_spec = theme.BUILTIN_THEMES.get(initial_spec.key, initial_spec)
        self._draft: theme.ThemeSpec = initial_spec
        self._on_live_preview = on_live_preview
        self._selected_color_field: str = "accent"
        self._syncing = False
        self._accepted = False

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(35)
        self._preview_timer.timeout.connect(self._flush_preview)

        self._swatch_buttons: dict[str, tuple[QPushButton, QLineEdit]] = {}
        self._theme_cards: list[_ThemeSwatchCard] = []

        self._build_ui()
        self._populate_theme_gallery()
        self._load_draft_into_controls()
        self._flush_preview()
        animations.animate_dialog_open(self)

    @property
    def result_theme(self) -> theme.ThemeSpec:
        return self._draft

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        hdr = QWidget()
        hdr.setObjectName("StudioTopBar")
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(16, 10, 16, 10)
        hlay.setSpacing(10)

        ic = QLabel()
        ic.setPixmap(icons.pixmap("palette", 20, theme.current().accent))
        hlay.addWidget(ic)
        tb = QVBoxLayout()
        tb.setSpacing(0)
        t = QLabel("Theme Studio")
        t.setObjectName("PageTitle")
        tb.addWidget(t)
        tb.addWidget(hint("Customize palettes, surface styles, canvas atmosphere, iconography & mix theme components live."))
        hlay.addLayout(tb, 1)

        self.sw_live = ToggleSwitch(True)
        self.sw_live.toggled.connect(self._on_live_toggled)
        hlay.addWidget(QLabel("Live Apply"))
        hlay.addWidget(self.sw_live)

        self.cmb_rand_mode = combo(
            [("Any Style", "any"), ("Dark", "dark"), ("Light", "light"), ("Vibrant", "vibrant"), ("Muted", "muted")],
            "any",
        )
        self.cmb_rand_mode.setMinimumWidth(114)
        hlay.addWidget(self.cmb_rand_mode)
        hlay.addWidget(button("Randomize", "dice", self._randomize_theme, tooltip="Generate a harmonious theme"))
        root.addWidget(hdr)

        # 3-Pane Splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_left_gallery())
        splitter.addWidget(self._build_center_editor())
        splitter.addWidget(self._build_right_preview())
        splitter.setSizes([275, 535, 420])
        root.addWidget(splitter, 1)

        # Footer
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        flay.setSpacing(8)
        flay.addWidget(QLabel("Name:"))
        self.ed_name = QLineEdit(self._draft.name)
        self.ed_name.setFixedWidth(200)
        self.ed_name.textEdited.connect(self._on_name_edited)
        flay.addWidget(self.ed_name)
        flay.addWidget(button("Reset", "reset", self._reset_entire_theme, tertiary=True))
        flay.addWidget(button("Save Custom...", "save", self._save_as_custom))
        flay.addStretch(1)
        flay.addWidget(button("Cancel", on_click=self.reject))
        flay.addWidget(button("Apply & Close", "check", self._accept_and_apply, primary=True))
        root.addWidget(footer)

    def _build_left_gallery(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("SidebarSurface")
        panel.setMinimumWidth(240)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.search = SearchField("Filter themes...")
        self.search.textChanged.connect(self._populate_theme_gallery)
        lay.addWidget(self.search)

        self.filter_seg = SegmentedControl([("All", "all"), ("Dark", "dark"), ("Light", "light"), ("Custom", "custom")], "all")
        self.filter_seg.valueChanged.connect(lambda _v: self._populate_theme_gallery())
        lay.addWidget(self.filter_seg)

        lay.addWidget(button("Follow OS System Theme", "monitor", self._apply_system_theme, tertiary=True))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._gallery_host = QWidget()
        self._gallery_host.setObjectName("SidebarSurface")
        self._gallery_layout = QVBoxLayout(self._gallery_host)
        self._gallery_layout.setContentsMargins(0, 2, 4, 2)
        self._gallery_layout.setSpacing(6)
        self._gallery_layout.addStretch(1)
        scroll.setWidget(self._gallery_host)
        lay.addWidget(scroll, 1)

        mgmt = QGridLayout()
        mgmt.setSpacing(5)
        mgmt.addWidget(button("Duplicate", "duplicate", self._duplicate_current), 0, 0)
        mgmt.addWidget(button("Delete", "trash", self._delete_current, danger=True), 0, 1)
        mgmt.addWidget(button("Import...", "import", self._import_theme), 1, 0)
        mgmt.addWidget(button("Export...", "export", self._export_theme), 1, 1)
        lay.addLayout(mgmt)
        return panel

    def _build_center_editor(self) -> QWidget:
        tabs = QTabWidget()
        tabs.setUsesScrollButtons(False)
        tabs.addTab(self._build_colors_tab(), icons.icon("swatch"), "Colors")
        tabs.addTab(self._build_atmosphere_tab(), icons.icon("sparkle"), "Surfaces")
        tabs.addTab(self._build_geometry_tab(), icons.icon("sliders"), "Geometry")
        tabs.addTab(self._build_typography_motion_tab(), icons.icon("typography"), "Type")
        tabs.addTab(self._build_mixer_tab(), icons.icon("mix"), "Mixer")
        return tabs

    def _build_colors_tab(self) -> QWidget:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)

        hdr_row = QHBoxLayout()
        self.lbl_editing_token = QLabel("Editing: Primary Accent")
        self.lbl_editing_token.setObjectName("SubHeading")
        hdr_row.addWidget(self.lbl_editing_token, 1)
        hdr_row.addWidget(button("Reset Color", "reset", self._reset_selected_color, tertiary=True))
        lay.addLayout(hdr_row)

        self.inspector = ColorInspectorWidget(self._draft.accent)
        self.inspector.colorChanged.connect(self._on_inspector_color)
        lay.addWidget(self.inspector)
        lay.addWidget(separator())

        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("Panel")
        vlay = QVBoxLayout(inner)
        vlay.setContentsMargins(0, 0, 6, 4)
        vlay.setSpacing(6)

        for grp_title, items in COLOR_GROUPS:
            vlay.addWidget(section_title(grp_title))
            grid = QGridLayout()
            grid.setSpacing(5)
            for idx, (field_name, label) in enumerate(items):
                r_idx, c_idx = idx // 2, (idx % 2) * 3
                sw = QPushButton()
                sw.setFixedSize(26, 22)
                sw.setCursor(Qt.CursorShape.PointingHandCursor)
                sw.setToolTip(f"Edit {label}")
                sw.clicked.connect(lambda _=False, fn=field_name, lb=label: self._select_color_field(fn, lb))

                lbl = QLabel(label)
                lbl.setMinimumWidth(92)
                ed = QLineEdit()
                ed.setFixedWidth(72)
                ed.setMaxLength(7)
                ed.editingFinished.connect(lambda fn=field_name, e=ed: self._on_token_hex_typed(fn, e))

                grid.addWidget(sw, r_idx, c_idx)
                grid.addWidget(lbl, r_idx, c_idx + 1)
                grid.addWidget(ed, r_idx, c_idx + 2)
                self._swatch_buttons[field_name] = (sw, ed)
            vlay.addLayout(grid)

        vlay.addStretch(1)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        return host

    def _build_atmosphere_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("Panel")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        lay.addWidget(section_title("Panel, Toolbar & Canvas Architecture"))
        self.seg_panel_style = SegmentedControl(
            [("Flat", "flat"), ("Elevated", "elevated"), ("Bordered", "bordered"), ("Glass", "glass")],
            "flat",
        )
        self.seg_panel_style.valueChanged.connect(lambda v: self._update_field("panel_style", v))
        lay.addLayout(form_row("Panel Style", self.seg_panel_style, 110))

        self.seg_tb_style = SegmentedControl([("Solid", "solid"), ("Floating", "floating"), ("Minimal", "minimal")], "solid")
        self.seg_tb_style.valueChanged.connect(lambda v: self._update_field("toolbar_style", v))
        lay.addLayout(form_row("Toolbar Style", self.seg_tb_style, 110))

        self.cmb_canvas_style = combo(
            [
                ("Studio Matte", "studio_matte"),
                ("Optical Micro-Dots", "micro_dots"),
                ("Blueprint Grid", "blueprint"),
                ("Darkroom Vignette", "vignette"),
                ("Pure Flat Clean", "clean"),
            ],
            "micro_dots",
            lambda v: self._update_field("canvas_style", v),
        )
        lay.addLayout(form_row("Canvas Surround", self.cmb_canvas_style, 110))

        lay.addWidget(separator())
        lay.addWidget(section_title("Accent Gradient & Lighting"))
        self.grad_preview = _GradientPreviewStrip()
        lay.addWidget(self.grad_preview)

        w_ge, self.sw_grad = switch_row("Enable Accent Gradients", False, lambda v: self._update_field("gradient_enabled", v))
        lay.addWidget(w_ge)

        g_row = QHBoxLayout()
        g_row.addWidget(button("Start Color", on_click=lambda: self._pick_color_dialog("gradient_start")))
        g_row.addWidget(button("End Color", on_click=lambda: self._pick_color_dialog("gradient_end")))
        lay.addLayout(g_row)

        self.sl_gangle = SliderRow("Gradient Angle", 0, 360, 135, suffix="°", show_reset=True)
        self.sl_gangle.valueChanged.connect(lambda v: self._update_field("gradient_angle", int(v)))
        lay.addWidget(self.sl_gangle)

        w_ag, self.sw_glow = switch_row("Ambient Accent Lighting", True, lambda v: self._update_field("ambient_glow", v))
        lay.addWidget(w_ag)

        self.cmb_tex = combo(
            [("None", "none"), ("Studio Dots", "dots"), ("Blueprint Grid", "grid"), ("Soft Vignette", "grain")],
            "dots",
            lambda v: self._update_field("surface_texture", v),
        )
        lay.addLayout(form_row("Texture", self.cmb_tex, 110))

        self.cmb_bgfx = combo(
            [("None", "none"), ("Ambient Mesh", "ambient_mesh"), ("Aurora Wave", "aurora_wave"), ("Dot Field", "dot_field"), ("Constellation", "constellation")],
            "ambient_mesh",
            lambda v: self._update_field("background_effect", v),
        )
        lay.addLayout(form_row("Hero Atmosphere", self.cmb_bgfx, 110))

        self.sl_shadow = SliderRow("Artboard Shadow Depth", 0, 100, 52, suffix="%", show_reset=True)
        self.sl_shadow.valueChanged.connect(lambda v: self._update_field("shadow_intensity", int(v)))
        self.sl_blur = SliderRow("Overlay Opacity Depth", 0, 100, 28, suffix="%", show_reset=True)
        self.sl_blur.valueChanged.connect(lambda v: self._update_field("blur_intensity", int(v)))
        self.sl_trans = SliderRow("Window Transparency", 0, 25, 0, suffix="%", show_reset=True)
        self.sl_trans.valueChanged.connect(lambda v: self._update_field("transparency", int(v)))
        for w in (self.sl_shadow, self.sl_blur, self.sl_trans):
            lay.addWidget(w)

        lay.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _build_geometry_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("Panel")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        lay.addWidget(section_title("Interface Density"))
        self.seg_density = SegmentedControl([("Compact", "compact"), ("Comfortable", "comfortable"), ("Spacious", "spacious")], "comfortable")
        self.seg_density.valueChanged.connect(lambda v: self._update_field("density", v))
        lay.addWidget(self.seg_density)

        lay.addWidget(separator())
        lay.addWidget(section_title("Corners, Rhythm & Icon Weight"))

        self.sl_radius = SliderRow("Corner Radius", 0, 16, 7, suffix=" px", show_reset=True)
        self.sl_radius.valueChanged.connect(lambda v: self._update_field("corner_radius", int(v)))
        self.sl_border = SliderRow("Border Thickness", 0, 3, 1, suffix=" px", show_reset=True)
        self.sl_border.valueChanged.connect(lambda v: self._update_field("border_width", int(v)))
        self.sl_spacing = SliderRow("Control Spacing", 2, 16, 8, suffix=" px", show_reset=True)
        self.sl_spacing.valueChanged.connect(lambda v: self._update_field("ui_spacing", int(v)))
        self.sl_pspacing = SliderRow("Panel Padding", 4, 20, 10, suffix=" px", show_reset=True)
        self.sl_pspacing.valueChanged.connect(lambda v: self._update_field("panel_spacing", int(v)))
        self.sl_btnh = SliderRow("Button Height", 24, 42, 29, suffix=" px", show_reset=True)
        self.sl_btnh.valueChanged.connect(lambda v: self._update_field("button_height", int(v)))
        self.sl_iconsz = SliderRow("Icon Size", 14, 26, 18, suffix=" px", show_reset=True)
        self.sl_iconsz.valueChanged.connect(lambda v: self._update_field("icon_size", int(v)))
        self.sl_icon_stroke = SliderRow("Icon Stroke Weight", 1.2, 2.2, 1.65, decimals=2, suffix=" px", show_reset=True)
        self.sl_icon_stroke.valueChanged.connect(lambda v: self._update_field("icon_stroke", round(float(v), 2)))

        for w in (self.sl_radius, self.sl_border, self.sl_spacing, self.sl_pspacing, self.sl_btnh, self.sl_iconsz, self.sl_icon_stroke):
            lay.addWidget(w)

        lay.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _build_typography_motion_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("Panel")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        lay.addWidget(section_title("Typography System"))
        self.font_combo = QFontComboBox()
        self.font_combo.currentFontChanged.connect(lambda f: self._update_field("font_family", f.family()))
        lay.addLayout(hbox(QLabel("UI Body:"), self.font_combo, button("Default", "reset", lambda: self._update_field("font_family", ""), tertiary=True)))

        self.heading_font_combo = QFontComboBox()
        self.heading_font_combo.currentFontChanged.connect(lambda f: self._update_field("heading_font", f.family()))
        lay.addLayout(hbox(QLabel("Headings:"), self.heading_font_combo, button("Match UI", "reset", lambda: self._update_field("heading_font", ""), tertiary=True)))

        self.sl_fontsize = SliderRow("Base Font Size", 9, 17, 12, suffix=" px", show_reset=True)
        self.sl_fontsize.valueChanged.connect(lambda v: self._update_field("font_size", int(v)))
        lay.addWidget(self.sl_fontsize)

        self.cmb_weight = combo(
            [("Light (300)", 300), ("Regular (400)", 400), ("Medium (500)", 500), ("Semibold (600)", 600)],
            400,
            lambda v: self._update_field("font_weight", int(v)),
        )
        lay.addLayout(form_row("Font Weight", self.cmb_weight, 100))

        lay.addWidget(separator())
        lay.addWidget(section_title("Motion & Micro-Interactions"))
        w_an, self.sw_anim = switch_row("Enable Smooth Animations", True, lambda v: self._update_field("animations_enabled", v))
        w_rm, self.sw_rm = switch_row("Reduced Motion Mode", False, lambda v: self._update_field("reduced_motion", v))
        lay.addWidget(w_an)
        lay.addWidget(w_rm)

        self.sl_aspeed = SliderRow("Animation Speed", 0.4, 2.5, 1.0, decimals=1, suffix="×", show_reset=True)
        self.sl_aspeed.valueChanged.connect(lambda v: self._update_field("animation_speed", float(v)))
        lay.addWidget(self.sl_aspeed)

        self.seg_aint = SegmentedControl([("Off", "off"), ("Subtle", "subtle"), ("Expressive", "expressive")], "subtle")
        self.seg_aint.valueChanged.connect(lambda v: self._update_field("animation_intensity", v))
        lay.addLayout(form_row("Motion Style", self.seg_aint, 100))

        lay.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _build_mixer_tab(self) -> QWidget:
        """Mix & match independent theme components (Palette, Surfaces, Geometry, Typography)."""
        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("Panel")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)

        lay.addWidget(section_title("Theme Component Mixer"))
        lay.addWidget(
            hint(
                "Blend components from different themes — for example, combine Laser Forge's color palette "
                "with Obsidian's sharp geometry and Studio Slate's calm canvas environment."
            )
        )

        choices = [(t.name, t.key) for t in theme.manager().all_themes()]
        self.cmb_mix_palette = combo(choices, self._draft.key)
        self.cmb_mix_atmo = combo(choices, self._draft.key)
        self.cmb_mix_geom = combo(choices, self._draft.key)
        self.cmb_mix_type = combo(choices, self._draft.key)

        lay.addLayout(form_row("Color Palette", self.cmb_mix_palette, 126))
        lay.addLayout(form_row("Surfaces & Canvas", self.cmb_mix_atmo, 126))
        lay.addLayout(form_row("Geometry & Icons", self.cmb_mix_geom, 126))
        lay.addLayout(form_row("Type & Motion", self.cmb_mix_type, 126))

        btn_row = QHBoxLayout()
        btn_row.addWidget(button("Apply Mixed Theme", "mix", self._apply_component_mix, primary=True))
        btn_row.addWidget(button("Shuffle Mix", "dice", self._shuffle_component_mix))
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        lay.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _apply_component_mix(self) -> None:
        mgr = theme.manager()
        pal_spec = mgr.get(self.cmb_mix_palette.currentData())
        mixed = theme.mix_themes(
            self._draft,
            palette_from=pal_spec,
            atmosphere_from=mgr.get(self.cmb_mix_atmo.currentData()),
            geometry_from=mgr.get(self.cmb_mix_geom.currentData()),
            typography_from=mgr.get(self.cmb_mix_type.currentData()),
        )
        mix_name = f"{pal_spec.name} Mix"
        base_key = theme._slugify(mix_name)
        existing_keys = {t.key for t in mgr.all_themes()}
        key = base_key
        n = 2
        while key in existing_keys:
            key = f"{base_key}_{n}"
            n += 1
        self._draft = replace(mixed, name=mix_name, key=key, builtin=False, author="User")
        for c in self._theme_cards:
            c.setChecked(False)
        self._load_draft_into_controls()
        self._schedule_preview()

    def _shuffle_component_mix(self) -> None:
        import random

        keys = [t.key for t in theme.manager().all_themes()]
        if not keys:
            return
        for cmb in (self.cmb_mix_palette, self.cmb_mix_atmo, self.cmb_mix_geom, self.cmb_mix_type):
            idx = cmb.findData(random.choice(keys))
            if idx >= 0:
                cmb.setCurrentIndex(idx)
        self._apply_component_mix()

    def _build_right_preview(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.addWidget(section_title("Live Studio Preview"))
        hdr.addStretch(1)
        self.lbl_dark_badge = QLabel("Dark Theme")
        self.lbl_dark_badge.setObjectName("AccentBadge")
        hdr.addWidget(self.lbl_dark_badge)
        lay.addLayout(hdr)

        self.preview_sandbox = QFrame()
        self.preview_sandbox.setObjectName("SurfaceSubtle")
        sblay = QVBoxLayout(self.preview_sandbox)
        sblay.setContentsMargins(10, 10, 10, 10)
        sblay.setSpacing(8)

        ptabs = QTabWidget()

        t_win = QWidget()
        twl = QVBoxLayout(t_win)
        twl.setContentsMargins(6, 8, 6, 6)
        twl.setSpacing(8)
        self.mini_studio = _StudioMiniPreview()
        twl.addWidget(self.mini_studio)

        info_row = QHBoxLayout()
        info_row.setSpacing(10)
        c1 = QLabel("Active Layer: Vector Cut Paths · 100%")
        c1.setObjectName("Hint")
        b_ok = QLabel("Ready · 14.2s")
        b_ok.setObjectName("Success")
        info_row.addWidget(c1, 1)
        info_row.addWidget(b_ok)
        twl.addLayout(info_row)
        twl.addStretch(1)
        ptabs.addTab(t_win, "Studio")

        t_ctrl = QWidget()
        tcl = QVBoxLayout(t_ctrl)
        tcl.setContentsMargins(10, 10, 10, 10)
        tcl.setSpacing(9)
        brow1 = QHBoxLayout()
        brow1.addWidget(button("Primary", "sparkle", primary=True))
        brow1.addWidget(button("Secondary"))
        brow1.addWidget(button("Ghost", tertiary=True))
        brow1.addWidget(button("Delete", danger=True))
        tcl.addLayout(brow1)

        inp_row = QHBoxLayout()
        inp_row.addWidget(QLineEdit("LaserCraft Artwork"), 1)
        inp_row.addWidget(combo([("LightBurn SVG", 0), ("Glowforge", 1), ("PNG HD", 2)], 0))
        tcl.addLayout(inp_row)

        sl_p = QSlider(Qt.Orientation.Horizontal)
        sl_p.setRange(0, 100)
        sl_p.setValue(68)
        tcl.addWidget(sl_p)

        pb_p = QProgressBar()
        pb_p.setRange(0, 100)
        pb_p.setValue(74)
        tcl.addWidget(pb_p)

        chk_row = QHBoxLayout()
        ck = QCheckBox("Snap Guides")
        ck.setChecked(True)
        rb = QRadioButton("Cut Outlines")
        rb.setChecked(True)
        chk_row.addWidget(ck)
        chk_row.addWidget(rb)
        chk_row.addStretch(1)
        chk_row.addWidget(ToggleSwitch(True))
        tcl.addLayout(chk_row)
        tcl.addStretch(1)
        ptabs.addTab(t_ctrl, "Controls")

        t_surf = QWidget()
        tsl = QVBoxLayout(t_surf)
        tsl.setContentsMargins(10, 10, 10, 10)
        tsl.setSpacing(8)
        lst = QListWidget()
        lst.setObjectName("BorderedList")
        lst.setMaximumHeight(112)
        for item_txt in ("Cut Outlines (Vector)", "Engrave Artwork (Raster)", "Registration Marks", "Background Matte"):
            lst.addItem(item_txt)
        lst.setCurrentRow(0)
        tsl.addWidget(lst)

        badges = QHBoxLayout()
        for obj, label in (("Success", "Saved"), ("Warning", "Open Path"), ("Error", "Overlap"), ("AccentBadge", "Studio V2")):
            l = QLabel(label)
            l.setObjectName(obj)
            badges.addWidget(l)
        badges.addStretch(1)
        tsl.addLayout(badges)
        tsl.addStretch(1)
        ptabs.addTab(t_surf, "Surfaces")

        sblay.addWidget(ptabs, 1)
        lay.addWidget(self.preview_sandbox, 1)

        # Clean open WCAG Contrast Audit footer
        lay.addWidget(section_title("Contrast & Readability Audit"))
        self.lbl_contrast = QLabel("")
        self.lbl_contrast.setObjectName("NumericValue")
        self.lbl_contrast.setWordWrap(True)
        lay.addWidget(self.lbl_contrast)
        return panel

    # ------------------------------------------------------------------
    def _populate_theme_gallery(self, *_args) -> None:
        while self._gallery_layout.count() > 1:
            it = self._gallery_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._theme_cards.clear()

        q = self.search.text().strip().lower()
        cat = self.filter_seg.value()
        for spec in theme.manager().all_themes():
            if cat == "dark" and not spec.dark:
                continue
            if cat == "light" and spec.dark:
                continue
            if cat == "custom" and spec.builtin:
                continue
            if q and q not in spec.name.lower() and q not in spec.description.lower():
                continue
            card = _ThemeSwatchCard(spec, active=(spec.key == self._draft.key))
            card.clicked.connect(lambda _=False, s=spec: self._select_preset(s))
            self._gallery_layout.insertWidget(self._gallery_layout.count() - 1, card)
            self._theme_cards.append(card)
        self._refresh_mixer_combos()

    def _refresh_mixer_combos(self) -> None:
        if not hasattr(self, "cmb_mix_palette"):
            return
        choices = [(t.name, t.key) for t in theme.manager().all_themes()]
        for cmb in (self.cmb_mix_palette, self.cmb_mix_atmo, self.cmb_mix_geom, self.cmb_mix_type):
            cur = cmb.currentData()
            cmb.blockSignals(True)
            cmb.clear()
            for label, key in choices:
                cmb.addItem(label, key)
            idx = cmb.findData(cur)
            if idx < 0:
                idx = cmb.findData(self._draft.key)
            if idx >= 0:
                cmb.setCurrentIndex(idx)
            cmb.blockSignals(False)

    def _select_preset(self, spec: theme.ThemeSpec) -> None:
        self._base_spec = spec
        self._draft = spec
        self._load_draft_into_controls()
        for c in self._theme_cards:
            c.setChecked(c.spec.key == spec.key)
        self._schedule_preview()

    def _load_draft_into_controls(self) -> None:
        self._syncing = True
        d = self._draft
        self.ed_name.setText(d.name)
        for field_name, (sw, ed) in self._swatch_buttons.items():
            val = getattr(d, field_name)
            sw.setStyleSheet(f"background: {val}; border: 1px solid {d.border_strong}; border-radius: 4px; min-height: 0; padding: 0;")
            ed.setText(val.upper())

        self.inspector.setColor(getattr(d, self._selected_color_field), emit=False)
        self.seg_panel_style.setValue(d.panel_style)
        self.seg_tb_style.setValue(d.toolbar_style)
        self._set_combo(self.cmb_canvas_style, d.canvas_style)
        self.sw_grad.setChecked(d.gradient_enabled)
        self.sl_gangle.setValue(d.gradient_angle)
        self.sw_glow.setChecked(d.ambient_glow)
        self._set_combo(self.cmb_tex, d.surface_texture)
        self._set_combo(self.cmb_bgfx, d.background_effect)
        self.sl_shadow.setValue(d.shadow_intensity)
        self.sl_blur.setValue(d.blur_intensity)
        self.sl_trans.setValue(d.transparency)

        self.seg_density.setValue(d.density)
        self.sl_radius.setValue(d.corner_radius)
        self.sl_border.setValue(d.border_width)
        self.sl_spacing.setValue(d.ui_spacing)
        self.sl_pspacing.setValue(d.panel_spacing)
        self.sl_btnh.setValue(d.button_height)
        self.sl_iconsz.setValue(d.icon_size)
        self.sl_icon_stroke.setValue(d.icon_stroke)

        if d.font_family:
            self.font_combo.setCurrentFont(QFont(d.font_family))
        if d.heading_font:
            self.heading_font_combo.setCurrentFont(QFont(d.heading_font))
        self.sl_fontsize.setValue(d.font_size)
        self._set_combo(self.cmb_weight, d.font_weight)
        self.sw_anim.setChecked(d.animations_enabled)
        self.sw_rm.setChecked(d.reduced_motion)
        self.sl_aspeed.setValue(d.animation_speed)
        self.seg_aint.setValue(d.animation_intensity)
        self._syncing = False

    @staticmethod
    def _set_combo(cmb: QComboBox, val) -> None:
        idx = cmb.findData(val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def _update_field(self, field_name: str, value) -> None:
        if self._syncing:
            return
        self._draft = replace(self._draft, **{field_name: value})
        if field_name == "accent":
            hover = theme.lighten(value, 0.14) if self._draft.dark else theme.darken(value, 0.12)
            self._draft = replace(self._draft, accent_hover=hover, accent_text=theme.best_contrast_text(value))
        if field_name in ("window", "panel"):
            self._draft = replace(self._draft, dark=theme.relative_luminance(self._draft.window) < 0.35)
        self._sync_swatch_visuals()
        self._schedule_preview()

    def _sync_swatch_visuals(self) -> None:
        self._syncing = True
        d = self._draft
        for fn, (sw, ed) in self._swatch_buttons.items():
            val = getattr(d, fn)
            sw.setStyleSheet(f"background: {val}; border: 1px solid {d.border_strong}; border-radius: 4px; min-height: 0; padding: 0;")
            if not ed.hasFocus():
                ed.setText(val.upper())
        self._syncing = False

    def _select_color_field(self, field_name: str, label: str) -> None:
        self._selected_color_field = field_name
        self.lbl_editing_token.setText(f"Editing: {label}")
        self.inspector.setColor(getattr(self._draft, field_name), emit=False)

    def _on_inspector_color(self, hex_col: str) -> None:
        if not self._syncing:
            self._update_field(self._selected_color_field, hex_col)

    def _on_token_hex_typed(self, field_name: str, ed: QLineEdit) -> None:
        txt = ed.text().strip()
        if not txt.startswith("#"):
            txt = "#" + txt
        if theme.is_valid_hex(txt) or (len(txt) == 4 and txt.startswith("#")):
            cleaned = theme.sanitize_hex(txt, getattr(self._draft, field_name))
            self._update_field(field_name, cleaned)
            if field_name == self._selected_color_field:
                self.inspector.setColor(cleaned, emit=False)
        else:
            ed.setText(getattr(self._draft, field_name).upper())

    def _pick_color_dialog(self, field_name: str) -> None:
        from PyQt6.QtWidgets import QColorDialog

        col = QColorDialog.getColor(QColor(getattr(self._draft, field_name)), self, "Choose Gradient Color")
        if col.isValid():
            self._update_field(field_name, col.name().lower())

    def _reset_selected_color(self) -> None:
        default_val = getattr(self._base_spec, self._selected_color_field)
        self._update_field(self._selected_color_field, default_val)
        self.inspector.setColor(default_val, emit=False)

    def _reset_entire_theme(self) -> None:
        self._draft = self._base_spec
        self._load_draft_into_controls()
        self._schedule_preview()

    def _on_name_edited(self, text: str) -> None:
        if not self._syncing:
            self._draft = replace(self._draft, name=text.strip() or "Custom Theme")

    def _on_live_toggled(self, on: bool) -> None:
        if on:
            self._flush_preview()
        else:
            self._preview_timer.stop()
            if self._on_live_preview:
                self._on_live_preview(self._original_spec)

    def _apply_system_theme(self) -> None:
        p = preferences.current()
        key = theme.resolve_theme_key("system", system_dark_key=p.system_dark_theme, system_light_key=p.system_light_theme)
        self._select_preset(theme.manager().get(key))

    def _randomize_theme(self) -> None:
        spec = theme.generate_random_theme(mode=self.cmb_rand_mode.currentData())
        self._base_spec = spec
        self._draft = spec
        self._load_draft_into_controls()
        for c in self._theme_cards:
            c.setChecked(False)
        self._schedule_preview()

    def _save_as_custom(self) -> None:
        name, ok = QInputDialog.getText(self, "Save Custom Theme", "Theme Name:", text=self._draft.name)
        if not ok or not name.strip():
            return
        custom = replace(self._draft, name=name.strip(), key=theme._slugify(name.strip()), builtin=False, author="User")
        saved = theme.manager().save_custom_theme(custom)
        self._base_spec = saved
        self._draft = saved
        self._populate_theme_gallery()
        self._load_draft_into_controls()
        self._flush_preview()

    def _duplicate_current(self) -> None:
        saved = theme.manager().duplicate_theme(self._draft)
        self._base_spec = saved
        self._draft = saved
        self._populate_theme_gallery()
        self._load_draft_into_controls()
        self._flush_preview()

    def _delete_current(self) -> None:
        if self._draft.builtin:
            QMessageBox.information(self, "Built-in Theme", "Built-in themes cannot be deleted. Duplicate it to create an editable copy.")
            return
        res = QMessageBox.question(
            self,
            "Delete Custom Theme",
            f"Delete custom theme '{self._draft.name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if res == QMessageBox.StandardButton.Yes:
            theme.manager().delete_custom_theme(self._draft.key)
            self._select_preset(theme.BUILTIN_THEMES[theme.DEFAULT_THEME])
            self._populate_theme_gallery()

    def _export_theme(self) -> None:
        default_name = f"{theme._slugify(self._draft.name)}.lctheme.json"
        path, _ = QFileDialog.getSaveFileName(self, "Export Theme", os.path.expanduser(f"~/{default_name}"), "LaserCraft Theme (*.lctheme.json *.json)")
        if path:
            try:
                theme.manager().export_theme(self._draft, path)
            except Exception as exc:
                QMessageBox.critical(self, "Export Failed", str(exc))

    def _import_theme(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Theme", os.path.expanduser("~"), "Theme JSON (*.lctheme.json *.json)")
        if path:
            try:
                imported = theme.manager().import_theme(path)
                self._select_preset(imported)
                self._populate_theme_gallery()
            except Exception as exc:
                QMessageBox.critical(self, "Import Failed", f"Could not load theme file:\n{exc}")

    def _schedule_preview(self) -> None:
        self._preview_timer.start()

    def _flush_preview(self) -> None:
        d = self._draft
        self.grad_preview.set_spec(d)
        self.mini_studio.set_spec(d)
        self.lbl_dark_badge.setText("Dark Theme" if d.dark else "Light Theme")

        self.preview_sandbox.setPalette(theme.build_qpalette(d))
        self.preview_sandbox.setStyleSheet(theme.build_stylesheet(d))

        c_main = theme.contrast_ratio(d.text, d.panel)
        c_dim = theme.contrast_ratio(d.text_dim, d.panel)
        c_acc = theme.contrast_ratio(d.accent_text, d.accent)

        def _grade(ratio: float) -> str:
            if ratio >= 7.0:
                return "AAA"
            if ratio >= 4.5:
                return "AA"
            if ratio >= 3.0:
                return "AA Large"
            return "Low"

        self.lbl_contrast.setText(
            f"Text / Panel:   {c_main:4.1f}:1 ({_grade(c_main)})\n"
            f"Dim / Panel:    {c_dim:4.1f}:1 ({_grade(c_dim)})\n"
            f"Accent Button:  {c_acc:4.1f}:1 ({_grade(c_acc)})"
        )

        if self.sw_live.isChecked():
            if self._on_live_preview:
                self._on_live_preview(d)
            self.liveThemeChanged.emit(d)

    def _accept_and_apply(self) -> None:
        self._preview_timer.stop()
        if self._draft.builtin and self._draft != theme.BUILTIN_THEMES.get(self._draft.key):
            custom_name = self._draft.name
            if custom_name == self._base_spec.name:
                custom_name = f"{custom_name} (Custom)"
            self._draft = theme.manager().save_custom_theme(
                replace(self._draft, name=custom_name, key=theme._slugify(custom_name), builtin=False, author="User")
            )
        elif not self._draft.builtin:
            self._draft = theme.manager().save_custom_theme(self._draft)
        self._accepted = True
        self.accept()

    def reject(self) -> None:
        self._preview_timer.stop()
        if not self._accepted and self._on_live_preview:
            self._on_live_preview(self._original_spec)
        super().reject()
