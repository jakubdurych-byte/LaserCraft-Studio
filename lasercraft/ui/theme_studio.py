"""Theme Studio — Interactive visual theme designer, preset gallery & live preview workspace."""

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
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QTabWidget,
    QToolButton,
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
            ("sidebar", "Sidebar Surface"),
            ("toolbar", "Toolbar Surface"),
            ("pasteboard", "Canvas Background"),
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
            ("divider", "Divider Line"),
        ],
    ),
    (
        "Typography Colors",
        [
            ("text", "Primary Text"),
            ("text_dim", "Secondary Text"),
            ("text_faint", "Disabled / Hint Text"),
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
    """Visual card displaying a theme's miniature UI palette, atmosphere & identity."""

    def __init__(self, spec: theme.ThemeSpec, active: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("ThemeCard")
        self.setCheckable(True)
        self.setChecked(active)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(70)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{spec.name}\n{spec.description}")

    def paintEvent(self, event) -> None:
        p = self.spec
        cur = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        r = max(6, cur.corner_radius)

        # Card background reflects the previewed theme's own surface!
        painter.setBrush(QColor(p.window))
        border_col = QColor(cur.accent if self.isChecked() else (cur.border_strong if self.underMouse() else p.border_strong))
        painter.setPen(QPen(border_col, 2.0 if self.isChecked() else 1.0))
        painter.drawRoundedRect(rect, r, r)

        # Mini preview chrome strip on top
        mini_h = 16.0
        top_rect = QRectF(rect.left() + 6, rect.top() + 6, rect.width() - 12, mini_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.panel))
        painter.drawRoundedRect(top_rect, 4, 4)

        # Mini accent pill inside preview chrome
        pill_rect = QRectF(top_rect.left() + 5, top_rect.top() + 4, 28, 8)
        if p.gradient_enabled:
            grad = QLinearGradient(pill_rect.left(), 0, pill_rect.right(), 0)
            grad.setColorAt(0.0, QColor(p.gradient_start))
            grad.setColorAt(1.0, QColor(p.gradient_end))
            painter.setBrush(grad)
        else:
            painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(pill_rect, 3, 3)

        # Mini palette dots on right of top bar
        dots = (p.accent, p.accent_secondary, p.panel_alt, p.text)
        dx = top_rect.right() - 8
        for col in reversed(dots):
            painter.setBrush(QColor(col))
            painter.setPen(QPen(QColor(p.border_strong), 0.7))
            painter.drawEllipse(QRectF(dx - 8, top_rect.top() + 4, 8, 8))
            dx -= 11

        # Theme Name
        f = QFont()
        f.setPointSize(9)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(rect.left() + 10, rect.top() + 27, rect.width() - 62, 18), Qt.AlignmentFlag.AlignLeft, p.name)

        # Mode / Custom badge
        tag = "Custom" if not p.builtin else ("Dark" if p.dark else "Light")
        f2 = QFont()
        f2.setPointSize(7)
        painter.setFont(f2)
        painter.setPen(QColor(p.text_dim))
        painter.drawText(QRectF(rect.right() - 56, rect.top() + 28, 48, 16), Qt.AlignmentFlag.AlignRight, tag)

        # Short description line
        f3 = QFont()
        f3.setPointSize(8)
        painter.setFont(f3)
        painter.setPen(QColor(p.text_faint))
        desc = p.description or ("Dark creative studio" if p.dark else "Light creative studio")
        elided = painter.fontMetrics().elidedText(desc, Qt.TextElideMode.ElideRight, int(rect.width() - 20))
        painter.drawText(QRectF(rect.left() + 10, rect.top() + 48, rect.width() - 20, 18), Qt.AlignmentFlag.AlignLeft, elided)
        painter.end()


class _GradientPreviewStrip(QWidget):
    """Visual strip previewing the theme's accent gradient at its configured angle."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(34)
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
        f.setPointSize(9)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(p.accent_text))
        label = f"Gradient {p.gradient_angle}° ({p.gradient_start.upper()} → {p.gradient_end.upper()})" if p.gradient_enabled else f"Solid Accent ({p.accent.upper()})"
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()


class _StudioMiniPreview(QWidget):
    """Custom-painted miniature of the full LaserCraft Studio window using the draft ThemeSpec."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(230)
        self._spec = theme.current()

    def set_spec(self, spec: theme.ThemeSpec) -> None:
        self._spec = spec
        self.update()

    def paintEvent(self, event) -> None:
        p = self._spec
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        r = max(4, min(14, p.corner_radius))

        # Window frame
        outer = QRectF(1, 1, w - 2, h - 2)
        painter.setBrush(QColor(p.window))
        painter.setPen(QPen(QColor(p.border_strong), max(1, p.border_width)))
        painter.drawRoundedRect(outer, r, r)

        # Top workspace bar
        top_h = 30.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.window))
        painter.drawRoundedRect(QRectF(2, 2, w - 4, top_h), r, r)
        painter.setPen(QPen(QColor(p.divider), 1.0))
        painter.drawLine(QPointF(2, top_h), QPointF(w - 2, top_h))

        # Brand dot + tabs
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.accent))
        painter.drawEllipse(QRectF(12, 10, 10, 10))
        tab_x = 30.0
        for idx, tw in enumerate((42.0, 38.0, 44.0)):
            tr = QRectF(tab_x, 8, tw, 14)
            painter.setBrush(QColor(p.selection if idx == 0 else p.panel_alt))
            painter.drawRoundedRect(tr, max(2, r // 2), max(2, r // 2))
            if idx == 0:
                painter.setBrush(QColor(p.accent))
                painter.drawRoundedRect(QRectF(tab_x + 4, top_h - 3.5, tw - 8, 2.5), 1, 1)
            tab_x += tw + 6

        # Primary Export CTA in top-right
        cta = QRectF(w - 54, 7, 44, 17)
        if p.gradient_enabled:
            g = QLinearGradient(cta.left(), cta.top(), cta.right(), cta.bottom())
            g.setColorAt(0.0, QColor(p.gradient_start))
            g.setColorAt(1.0, QColor(p.gradient_end))
            painter.setBrush(g)
        else:
            painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(cta, max(3, r // 2), max(3, r // 2))

        # Left toolbar
        tb_w = 28.0
        sb_h = 20.0
        body_y = top_h + 1
        body_h = h - top_h - sb_h - 2
        painter.setBrush(QColor(p.toolbar))
        painter.drawRect(QRectF(2, body_y, tb_w, body_h))
        for i in range(6):
            tr = QRectF(7, body_y + 8 + i * 22, 18, 16)
            painter.setBrush(QColor(p.selection if i == 0 else p.field))
            painter.drawRoundedRect(tr, max(2, r // 2), max(2, r // 2))
            if i == 0:
                painter.setPen(QPen(QColor(p.accent), 1.0))
                painter.drawRoundedRect(tr, max(2, r // 2), max(2, r // 2))
                painter.setPen(Qt.PenStyle.NoPen)

        # Right inspector panel
        insp_w = min(132.0, w * 0.34)
        insp_x = w - insp_w - 2
        painter.setBrush(QColor(p.panel))
        painter.drawRect(QRectF(insp_x, body_y, insp_w, body_h))
        painter.setPen(QPen(QColor(p.divider), 1.0))
        painter.drawLine(QPointF(insp_x, body_y), QPointF(insp_x, body_y + body_h))
        painter.drawLine(QPointF(2 + tb_w, body_y), QPointF(2 + tb_w, body_y + body_h))

        # Mini panel section + slider + layer rows
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.panel_alt))
        painter.drawRect(QRectF(insp_x + 1, body_y, insp_w - 1, 18))
        # Mini slider
        painter.setBrush(QColor(p.field_hover))
        painter.drawRoundedRect(QRectF(insp_x + 10, body_y + 30, insp_w - 20, 4), 2, 2)
        painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(QRectF(insp_x + 10, body_y + 30, (insp_w - 20) * 0.65, 4), 2, 2)
        # Mini layer items
        for i in range(3):
            lr = QRectF(insp_x + 8, body_y + 52 + i * 24, insp_w - 16, 18)
            painter.setBrush(QColor(p.selection if i == 0 else p.panel_alt))
            painter.drawRoundedRect(lr, max(2, r // 2), max(2, r // 2))

        # Central Canvas pasteboard + artwork preview
        cv_rect = QRectF(2 + tb_w + 1, body_y, insp_x - (2 + tb_w + 1), body_h)
        painter.setBrush(QColor(p.pasteboard))
        painter.drawRect(cv_rect)

        # Subtle ambient glow on preview canvas if enabled
        if p.ambient_glow:
            c_glow = QColor(p.accent)
            c_glow.setAlpha(35)
            painter.setBrush(c_glow)
            painter.drawEllipse(cv_rect.center(), 58, 42)

        # Artboard card on canvas
        art = cv_rect.adjusted(24, 20, -24, -20)
        if p.shadow_intensity > 0:
            painter.setBrush(QColor(0, 0, 0, min(110, p.shadow_intensity)))
            painter.drawRoundedRect(art.translated(3, 4), 4, 4)
        painter.setBrush(QColor("#ffffff" if not p.dark else "#181b24"))
        painter.setPen(QPen(QColor(p.border_strong), 1.0))
        painter.drawRoundedRect(art, 3, 3)

        # Sample vector graphic inside artboard
        cx, cy = art.center().x(), art.center().y()
        painter.setPen(QPen(QColor(p.accent), 2.0))
        painter.setBrush(QColor(theme.rgba_css(p.accent, 0.25)) if False else QColor(p.accent))
        c_fill = QColor(p.accent)
        c_fill.setAlpha(65)
        painter.setBrush(c_fill)
        painter.drawEllipse(QRectF(cx - 26, cy - 18, 36, 36))
        c_fill2 = QColor(p.accent_secondary)
        c_fill2.setAlpha(75)
        painter.setPen(QPen(QColor(p.accent_secondary), 1.8))
        painter.setBrush(c_fill2)
        painter.drawRoundedRect(QRectF(cx - 6, cy - 14, 34, 28), 5, 5)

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
        painter.drawText(sb_rect.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"{p.name}  •  100%  •  1920 × 1080")
        painter.end()


class ThemeStudioDialog(QDialog):
    """Creative visual Theme Studio with live preview, full token customization & preset management."""

    liveThemeChanged = pyqtSignal(object)  # emits ThemeSpec when Live Apply is toggled on

    def __init__(
        self,
        initial_spec: theme.ThemeSpec,
        on_live_preview: Callable[[theme.ThemeSpec], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Theme Studio — LaserCraft Studio")
        self.resize(1220, 760)
        self.setMinimumSize(960, 620)

        self._original_spec = initial_spec
        self._base_spec = theme.BUILTIN_THEMES.get(initial_spec.key, initial_spec)
        self._draft: theme.ThemeSpec = initial_spec
        self._on_live_preview = on_live_preview
        self._selected_color_field: str = "accent"
        self._syncing = False
        self._accepted = False

        # Debounce timer so dragging sliders feels super crisp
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
    # Layout Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header Bar
        hdr = QWidget()
        hdr.setObjectName("WorkspaceBar")
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(16, 10, 16, 10)
        hlay.setSpacing(10)

        ic = QLabel()
        ic.setPixmap(icons.pixmap("palette", 22, theme.current().accent))
        hlay.addWidget(ic)
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        t = QLabel("Theme Studio")
        t.setObjectName("PageTitle")
        title_box.addWidget(t)
        title_box.addWidget(hint("Design your own atmosphere, colors, geometry, typography & motion in real time."))
        hlay.addLayout(title_box, 1)

        # Live-apply switch
        self.sw_live = ToggleSwitch(True)
        self.sw_live.toggled.connect(self._on_live_toggled)
        hlay.addWidget(QLabel("Live Apply to App"))
        hlay.addWidget(self.sw_live)

        # Randomize generator button + mode combo
        self.cmb_rand_mode = combo(
            [("Any Style", "any"), ("Dark", "dark"), ("Light", "light"), ("Vibrant", "vibrant"), ("Muted", "muted")],
            "any",
        )
        self.cmb_rand_mode.setFixedWidth(96)
        hlay.addWidget(self.cmb_rand_mode)
        hlay.addWidget(button("Randomize", "dice", self._randomize_theme, tooltip="Generate a harmonious theme"))
        root.addWidget(hdr)

        # 3-Pane Splitter: Gallery | Editor Tabs | Live Preview
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_left_gallery())
        splitter.addWidget(self._build_center_editor())
        splitter.addWidget(self._build_right_preview())
        splitter.setSizes([275, 520, 425])
        root.addWidget(splitter, 1)

        # Footer Bar
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        flay.setSpacing(8)

        flay.addWidget(QLabel("Theme Name:"))
        self.ed_name = QLineEdit(self._draft.name)
        self.ed_name.setFixedWidth(210)
        self.ed_name.textEdited.connect(self._on_name_edited)
        flay.addWidget(self.ed_name)

        flay.addWidget(button("Reset Theme", "reset", self._reset_entire_theme, tooltip="Restore current theme to defaults"))
        flay.addWidget(button("Save as Custom...", "save", self._save_as_custom))
        flay.addStretch(1)
        flay.addWidget(button("Cancel", on_click=self.reject))
        flay.addWidget(button("Apply && Close", "check", self._accept_and_apply, primary=True))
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

        self.filter_seg = SegmentedControl(
            [("All", "all"), ("Dark", "dark"), ("Light", "light"), ("Custom", "custom")],
            "all",
        )
        self.filter_seg.valueChanged.connect(lambda _v: self._populate_theme_gallery())
        lay.addWidget(self.filter_seg)

        # Quick System Theme button
        btn_sys = button(
            "Follow OS System Theme",
            "monitor",
            self._apply_system_theme,
            tooltip="Automatically match Windows/Linux dark or light mode",
        )
        lay.addWidget(btn_sys)

        # Scrollable cards
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._gallery_host = QWidget()
        self._gallery_host.setObjectName("SidebarSurface")
        self._gallery_layout = QVBoxLayout(self._gallery_host)
        self._gallery_layout.setContentsMargins(0, 2, 4, 2)
        self._gallery_layout.setSpacing(7)
        self._gallery_layout.addStretch(1)
        scroll.setWidget(self._gallery_host)
        lay.addWidget(scroll, 1)

        # Theme management buttons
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
        tabs.setDocumentMode(False)
        tabs.addTab(self._build_colors_tab(), icons.icon("swatch"), "Colors")
        tabs.addTab(self._build_atmosphere_tab(), icons.icon("sparkle"), "Atmosphere")
        tabs.addTab(self._build_geometry_tab(), icons.icon("sliders"), "Geometry")
        tabs.addTab(self._build_typography_motion_tab(), icons.icon("typography"), "Type && Motion")
        return tabs

    def _build_colors_tab(self) -> QWidget:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # Interactive HSV/RGB/HEX Inspector pinned at top for instant creative editing
        insp_card = QFrame()
        insp_card.setObjectName("SurfaceSubtle")
        ilay = QVBoxLayout(insp_card)
        ilay.setContentsMargins(10, 8, 10, 10)
        ilay.setSpacing(6)
        hdr_row = QHBoxLayout()
        self.lbl_editing_token = QLabel("Editing: Primary Accent")
        self.lbl_editing_token.setObjectName("SubHeading")
        hdr_row.addWidget(self.lbl_editing_token, 1)
        self.btn_reset_token = button("Reset Color", "reset", self._reset_selected_color, tertiary=True)
        hdr_row.addWidget(self.btn_reset_token)
        ilay.addLayout(hdr_row)

        self.inspector = ColorInspectorWidget(self._draft.accent)
        self.inspector.colorChanged.connect(self._on_inspector_color)
        ilay.addWidget(self.inspector)
        lay.addWidget(insp_card)

        # Scrollable palette token rows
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
            grid.setSpacing(6)
            for idx, (field_name, label) in enumerate(items):
                r_idx, c_idx = idx // 2, (idx % 2) * 3
                sw = QPushButton()
                sw.setFixedSize(28, 24)
                sw.setCursor(Qt.CursorShape.PointingHandCursor)
                sw.setToolTip(f"Edit {label}")
                sw.clicked.connect(lambda _=False, fn=field_name, lb=label: self._select_color_field(fn, lb))

                lbl = QLabel(label)
                lbl.setMinimumWidth(98)

                ed = QLineEdit()
                ed.setFixedWidth(74)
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
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        lay.addWidget(section_title("Accent Gradient Editor"))
        self.grad_preview = _GradientPreviewStrip()
        lay.addWidget(self.grad_preview)

        w_ge, self.sw_grad = switch_row("Enable Accent Gradients", True, lambda v: self._update_field("gradient_enabled", v))
        lay.addWidget(w_ge)

        g_row = QHBoxLayout()
        self.btn_gstart = QPushButton("Start Color")
        self.btn_gstart.clicked.connect(lambda: self._pick_color_dialog("gradient_start"))
        self.btn_gend = QPushButton("End Color")
        self.btn_gend.clicked.connect(lambda: self._pick_color_dialog("gradient_end"))
        g_row.addWidget(self.btn_gstart)
        g_row.addWidget(self.btn_gend)
        lay.addLayout(g_row)

        self.sl_gangle = SliderRow("Gradient Angle", 0, 360, 135, suffix="°", show_reset=True)
        self.sl_gangle.valueChanged.connect(lambda v: self._update_field("gradient_angle", int(v)))
        lay.addWidget(self.sl_gangle)

        lay.addWidget(separator())
        lay.addWidget(section_title("Atmosphere, Depth & Effects"))

        w_ag, self.sw_glow = switch_row(
            "Ambient Accent Glow",
            True,
            lambda v: self._update_field("ambient_glow", v),
            "Subtle luminous accent aura on the header bar, active workspace tabs, and welcome screen.",
        )
        lay.addWidget(w_ag)

        self.cmb_tex = combo(
            [("None (Clean)", "none"), ("Subtle Studio Dots", "dots"), ("Fine Blueprint Grid", "grid"), ("Soft Studio Vignette", "grain")],
            "dots",
            lambda v: self._update_field("surface_texture", v),
        )
        lay.addLayout(hbox(QLabel("Pasteboard Texture:"), self.cmb_tex))

        self.cmb_bgfx = combo(
            [
                ("None", "none"),
                ("Ambient Mesh Orbs", "ambient_mesh"),
                ("Aurora Luminous Waves", "aurora_wave"),
                ("Soft Dot Field", "dot_field"),
                ("Geometric Constellation", "constellation"),
            ],
            "ambient_mesh",
            lambda v: self._update_field("background_effect", v),
        )
        lay.addLayout(hbox(QLabel("Welcome Screen Effect:"), self.cmb_bgfx))

        self.sl_shadow = SliderRow("Shadow Intensity", 0, 100, 48, suffix="%", show_reset=True)
        self.sl_shadow.valueChanged.connect(lambda v: self._update_field("shadow_intensity", int(v)))
        lay.addWidget(self.sl_shadow)

        self.sl_blur = SliderRow("Frosted Overlay Intensity", 0, 100, 30, suffix="%", show_reset=True)
        self.sl_blur.valueChanged.connect(lambda v: self._update_field("blur_intensity", int(v)))
        lay.addWidget(self.sl_blur)

        self.sl_trans = SliderRow("Window Transparency", 0, 25, 0, suffix="%", show_reset=True)
        self.sl_trans.valueChanged.connect(lambda v: self._update_field("transparency", int(v)))
        lay.addWidget(self.sl_trans)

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
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        lay.addWidget(section_title("Interface Density"))
        self.seg_density = SegmentedControl(
            [("Compact", "compact"), ("Comfortable", "comfortable"), ("Spacious", "spacious")],
            "comfortable",
        )
        self.seg_density.valueChanged.connect(lambda v: self._update_field("density", v))
        lay.addWidget(self.seg_density)

        lay.addWidget(separator())
        lay.addWidget(section_title("Shape & Rhythm"))

        self.sl_radius = SliderRow("Corner Radius", 0, 16, 8, suffix=" px", show_reset=True)
        self.sl_radius.valueChanged.connect(lambda v: self._update_field("corner_radius", int(v)))
        self.sl_border = SliderRow("Border Thickness", 0, 3, 1, suffix=" px", show_reset=True)
        self.sl_border.valueChanged.connect(lambda v: self._update_field("border_width", int(v)))
        self.sl_spacing = SliderRow("UI Spacing", 2, 16, 8, suffix=" px", show_reset=True)
        self.sl_spacing.valueChanged.connect(lambda v: self._update_field("ui_spacing", int(v)))
        self.sl_pspacing = SliderRow("Panel Padding", 4, 20, 10, suffix=" px", show_reset=True)
        self.sl_pspacing.valueChanged.connect(lambda v: self._update_field("panel_spacing", int(v)))
        self.sl_btnh = SliderRow("Button Height", 24, 42, 30, suffix=" px", show_reset=True)
        self.sl_btnh.valueChanged.connect(lambda v: self._update_field("button_height", int(v)))
        self.sl_iconsz = SliderRow("Icon Size", 14, 26, 18, suffix=" px", show_reset=True)
        self.sl_iconsz.valueChanged.connect(lambda v: self._update_field("icon_size", int(v)))

        for w in (self.sl_radius, self.sl_border, self.sl_spacing, self.sl_pspacing, self.sl_btnh, self.sl_iconsz):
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
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        lay.addWidget(section_title("Typography"))
        self.font_combo = QFontComboBox()
        self.font_combo.currentFontChanged.connect(lambda f: self._update_field("font_family", f.family()))
        btn_def_font = button("System Default", "reset", self._reset_font_family, tertiary=True)
        lay.addLayout(hbox(QLabel("Font Family:"), self.font_combo, btn_def_font))

        self.sl_fontsize = SliderRow("Base Font Size", 9, 17, 12, suffix=" px", show_reset=True)
        self.sl_fontsize.valueChanged.connect(lambda v: self._update_field("font_size", int(v)))
        lay.addWidget(self.sl_fontsize)

        self.cmb_weight = combo(
            [("Light (300)", 300), ("Regular (400)", 400), ("Medium (500)", 500), ("Semibold (600)", 600)],
            400,
            lambda v: self._update_field("font_weight", int(v)),
        )
        lay.addLayout(hbox(QLabel("Font Weight:"), self.cmb_weight))

        lay.addWidget(separator())
        lay.addWidget(section_title("Animations & Transitions"))

        w_an, self.sw_anim = switch_row("Enable Smooth Animations", True, lambda v: self._update_field("animations_enabled", v))
        w_rm, self.sw_rm = switch_row("Reduced Motion Mode", False, lambda v: self._update_field("reduced_motion", v))
        lay.addWidget(w_an)
        lay.addWidget(w_rm)

        self.sl_aspeed = SliderRow("Animation Speed", 0.4, 2.5, 1.0, decimals=1, suffix="×", show_reset=True)
        self.sl_aspeed.valueChanged.connect(lambda v: self._update_field("animation_speed", float(v)))
        lay.addWidget(self.sl_aspeed)

        lay.addWidget(QLabel("Animation Style:"))
        self.seg_aint = SegmentedControl([("Off", "off"), ("Subtle", "subtle"), ("Expressive", "expressive")], "subtle")
        self.seg_aint.valueChanged.connect(lambda v: self._update_field("animation_intensity", v))
        lay.addWidget(self.seg_aint)

        lay.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _build_right_preview(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 10, 12, 10)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.addWidget(section_title("LIVE STUDIO PREVIEW"))
        hdr.addStretch(1)
        self.lbl_dark_badge = QLabel("Dark")
        self.lbl_dark_badge.setObjectName("AccentBadge")
        hdr.addWidget(self.lbl_dark_badge)
        lay.addLayout(hdr)

        # Styled sandbox container that receives the draft stylesheet!
        self.preview_sandbox = QFrame()
        self.preview_sandbox.setObjectName("Card")
        sblay = QVBoxLayout(self.preview_sandbox)
        sblay.setContentsMargins(10, 10, 10, 10)
        sblay.setSpacing(8)

        # Preview sub-tabs
        ptabs = QTabWidget()

        # Tab 1: Full Window Miniature + Quick Cards
        t_win = QWidget()
        twl = QVBoxLayout(t_win)
        twl.setContentsMargins(8, 8, 8, 8)
        twl.setSpacing(8)
        self.mini_studio = _StudioMiniPreview()
        twl.addWidget(self.mini_studio)

        card_row = QHBoxLayout()
        c1 = QFrame()
        c1.setObjectName("SurfaceSubtle")
        c1l = QVBoxLayout(c1)
        c1l.setContentsMargins(10, 8, 10, 8)
        c1l.addWidget(QLabel("Active Layer"))
        c1l.addWidget(hint("Vector Cut Paths • 100%"))
        card_row.addWidget(c1)

        c2 = QFrame()
        c2.setObjectName("SurfaceSubtle")
        c2l = QVBoxLayout(c2)
        c2l.setContentsMargins(10, 8, 10, 8)
        c2l.setSpacing(6)
        c2l.addWidget(QLabel("Laser Est."))
        b_ok = QLabel("Ready • 14.2s")
        b_ok.setObjectName("Success")
        b_ok.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        c2l.addWidget(b_ok)
        card_row.addWidget(c2)
        twl.addLayout(card_row)
        twl.addStretch(1)
        ptabs.addTab(t_win, "Studio")

        # Tab 2: Interactive Controls
        t_ctrl = QWidget()
        tcl = QVBoxLayout(t_ctrl)
        tcl.setContentsMargins(10, 10, 10, 10)
        tcl.setSpacing(8)

        brow1 = QHBoxLayout()
        brow1.addWidget(button("Primary", "sparkle", primary=True))
        brow1.addWidget(button("Secondary"))
        brow1.addWidget(button("Ghost", tertiary=True))
        brow1.addWidget(button("Delete", danger=True))
        tcl.addLayout(brow1)

        inp_row = QHBoxLayout()
        le = QLineEdit("LaserCraft Artwork")
        cmb_p = combo([("LightBurn SVG", 0), ("Glowforge", 1), ("PNG HD", 2)], 0)
        inp_row.addWidget(le, 1)
        inp_row.addWidget(cmb_p)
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

        # Tab 3: Lists, Menus & Status
        t_surf = QWidget()
        tsl = QVBoxLayout(t_surf)
        tsl.setContentsMargins(10, 10, 10, 10)
        tsl.setSpacing(8)

        lst = QListWidget()
        lst.setMaximumHeight(110)
        for item_txt in ("Cut Outlines (Vector)", "Engrave Artwork (Raster)", "Registration Marks", "Background Matte"):
            lst.addItem(item_txt)
        lst.setCurrentRow(0)
        tsl.addWidget(lst)

        badges = QHBoxLayout()
        for obj, label in (("Success", "Saved"), ("Warning", "Open Path"), ("Error", "Overlap"), ("AccentBadge", "Pro 2.1")):
            l = QLabel(label)
            l.setObjectName(obj)
            badges.addWidget(l)
        badges.addStretch(1)
        tsl.addLayout(badges)
        tsl.addStretch(1)
        ptabs.addTab(t_surf, "Surfaces")

        sblay.addWidget(ptabs, 1)
        lay.addWidget(self.preview_sandbox, 1)

        # Live WCAG Contrast Audit Bar
        audit = QFrame()
        audit.setObjectName("SurfaceSubtle")
        alay = QVBoxLayout(audit)
        alay.setContentsMargins(10, 8, 10, 8)
        alay.setSpacing(4)
        alay.addWidget(section_title("Contrast & Readability Audit"))
        self.lbl_contrast = QLabel("")
        self.lbl_contrast.setObjectName("NumericValue")
        self.lbl_contrast.setWordWrap(True)
        alay.addWidget(self.lbl_contrast)
        lay.addWidget(audit)
        return panel

    # ------------------------------------------------------------------
    # Gallery & Selection Logic
    # ------------------------------------------------------------------
    def _populate_theme_gallery(self, *_args) -> None:
        while self._gallery_layout.count() > 1:
            it = self._gallery_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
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

        if d.font_family:
            self.font_combo.setCurrentFont(QFont(d.font_family))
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

    # ------------------------------------------------------------------
    # Editing Handlers
    # ------------------------------------------------------------------
    def _update_field(self, field_name: str, value) -> None:
        if self._syncing:
            return
        self._draft = replace(self._draft, **{field_name: value})
        if field_name == "accent":
            hover = theme.lighten(value, 0.14) if self._draft.dark else theme.darken(value, 0.12)
            self._draft = replace(
                self._draft,
                accent_hover=hover,
                accent_text=theme.best_contrast_text(value),
            )
        if field_name in ("window", "panel"):
            is_dark = theme.relative_luminance(self._draft.window) < 0.35
            self._draft = replace(self._draft, dark=is_dark)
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
        if self._syncing:
            return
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

    def _reset_font_family(self) -> None:
        self._update_field("font_family", "")

    def _reset_entire_theme(self) -> None:
        self._draft = self._base_spec
        self._load_draft_into_controls()
        self._schedule_preview()

    def _on_name_edited(self, text: str) -> None:
        if self._syncing:
            return
        self._draft = replace(self._draft, name=text.strip() or "Custom Theme")

    def _on_live_toggled(self, on: bool) -> None:
        if on:
            self._flush_preview()
        elif self._on_live_preview:
            self._on_live_preview(self._original_spec)

    # ------------------------------------------------------------------
    # Actions: System, Randomize, Save, Duplicate, Delete, Import/Export
    # ------------------------------------------------------------------
    def _apply_system_theme(self) -> None:
        p = preferences.current()
        key = theme.resolve_theme_key("system", system_dark_key=p.system_dark_theme, system_light_key=p.system_light_theme)
        spec = theme.manager().get(key)
        self._select_preset(spec)

    def _randomize_theme(self) -> None:
        mode = self.cmb_rand_mode.currentData()
        spec = theme.generate_random_theme(mode=mode)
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
            QMessageBox.information(self, "Built-in Theme", "Built-in studio themes cannot be deleted. Duplicate it to make a custom editable copy.")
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

    # ------------------------------------------------------------------
    # Live Preview Rendering & Contrast Audit
    # ------------------------------------------------------------------
    def _schedule_preview(self) -> None:
        self._preview_timer.start()

    def _flush_preview(self) -> None:
        d = self._draft
        self.grad_preview.set_spec(d)
        self.mini_studio.set_spec(d)
        self.lbl_dark_badge.setText("Dark Theme" if d.dark else "Light Theme")

        # Style the live preview sandbox directly with the draft tokens!
        self.preview_sandbox.setPalette(theme.build_qpalette(d))
        self.preview_sandbox.setStyleSheet(theme.build_stylesheet(d))

        # Contrast audit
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

        # Optionally live-apply to the main studio window behind Theme Studio
        if self.sw_live.isChecked():
            if self._on_live_preview:
                self._on_live_preview(d)
            self.liveThemeChanged.emit(d)

    def _accept_and_apply(self) -> None:
        # If user modified a built-in theme, auto-save as custom copy OR apply customized spec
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
        # Revert live preview cleanly when cancelled!
        if not self._accepted and self._on_live_preview:
            self._on_live_preview(self._original_spec)
        super().reject()
