"""Photoshop-style customizable desktop interface for LaserCraft & Image Converter."""

from __future__ import annotations

import os
from typing import Callable

import numpy as np
from PyQt6.QtCore import QSettings, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from .canvas import EditorCanvas
from .processor import (
    EXPORT_FORMATS,
    AdjustmentParams,
    SvgParams,
    apply_adjustments,
    apply_cutout_polygon,
    apply_smart_object_cutout,
    auto_trim_transparent,
    export_converted_file,
    extract_interactive_trace_contours,
    generate_svg,
    load_image_rgba,
    magic_wand_trace_region,
    remove_bg_ai,
    remove_bg_color,
    remove_bg_smart_border,
    render_svg_to_qimage,
    upscale_and_enhance,
)
from .themes import THEMES, build_stylesheet


class WorkerThread(QThread):
    """Background worker thread for heavy operations (AI background removal, super-resolution)."""

    finishedSuccess = pyqtSignal(object)
    finishedError = pyqtSignal(str)

    def __init__(self, fn: Callable, *args, **kwargs) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            result = self._fn(*self._args, **self._kwargs)
            self.finishedSuccess.emit(result)
        except Exception as exc:
            self.finishedError.emit(str(exc))


class ConverterMainWindow(QMainWindow):
    """Photoshop-like customizable studio window with movable docks, themes, and workspaces."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(
            "LaserCraft Studio — AI Background Remover • Cutout • Super-Resolution • Laser SVG Tracer"
        )
        self.resize(1440, 880)

        # Enable full Photoshop-style nested/tabbed/floating docks
        self.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
        )

        # Persistent user customization settings
        self._settings = QSettings("LaserCraftStudio", "ConverterApp")
        self._theme_key: str = str(self._settings.value("ui/theme", "photoshop_dark"))
        self._custom_accent: str | None = self._settings.value("ui/custom_accent", None)
        self._font_size: int = int(self._settings.value("ui/font_size", 12))

        # Image & History State
        self._current_file_path: str | None = None
        self._original_rgba: np.ndarray | None = None
        self._base_rgba: np.ndarray | None = None
        self._display_rgba: np.ndarray | None = None

        # History list of (rgba_array, action_label) and current index
        self._history: list[tuple[np.ndarray, str]] = []
        self._history_index: int = -1

        # Parameters
        self._adj = AdjustmentParams()
        self._svg_params = SvgParams()
        self._picked_bg_color: tuple[int, int, int] = (255, 255, 255)
        self._picked_seed_pt: tuple[int, int] | None = None
        self._export_bg_color: tuple[int, int, int] = (255, 255, 255)

        # Cached SVG output
        self._cached_svg_str: str | None = None
        self._cached_svg_stats: dict = {"paths": 0, "nodes": 0, "width": 0, "height": 0}
        self._worker: WorkerThread | None = None

        # Debounce timer for live SVG vector preview & trace overlay
        self._svg_timer = QTimer(self)
        self._svg_timer.setSingleShot(True)
        self._svg_timer.setInterval(150)
        self._svg_timer.timeout.connect(self._recompute_svg_preview)

        self._build_ui()
        self._build_menu_bar()
        self._setup_shortcuts()
        self.apply_theme(self._theme_key, self._custom_accent, self._font_size)
        self._restore_saved_workspace()
        self._update_action_states()

    # ------------------------------------------------------------------
    # UI Construction (Photoshop Layout: Options Bar + Central Canvas + Docks)
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Instantiate Canvas first so toolbars/docks can connect to it
        self.canvas = EditorCanvas()
        self.canvas.fileDropped.connect(self.load_file)
        self.canvas.emptyClicked.connect(self.prompt_open_file)
        self.canvas.strokeCommitted.connect(self._on_canvas_stroke_committed)
        self.canvas.colorPicked.connect(self._on_canvas_color_picked)
        self.canvas.cropSelected.connect(self._on_crop_rect_changed)
        self.canvas.cutoutSelected.connect(self._on_cutout_selected)
        self.canvas.manualTraceAdded.connect(self._on_manual_trace_added)
        self.canvas.magicTraceClicked.connect(self._on_magic_trace_clicked)
        self.canvas.cursorInfoChanged.connect(self._on_cursor_info_changed)
        self.canvas.zoomChanged.connect(self._on_zoom_changed)

        # 1. Photoshop Contextual Options Bar at Top
        root_layout.addWidget(self._build_options_bar())

        # 2. Central Interactive Canvas
        root_layout.addWidget(self.canvas, stretch=1)

        # 3. Dockable Panels (Left Tool Palette + 4 Right Inspector Docks)
        self._build_left_tools_dock()
        self._build_right_inspector_docks()

        # 4. Status Bar with Live Cursor Coordinates & RGBA Info
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_label = QLabel("Ready — Drop an image or press Ctrl+O to import.")
        self.status_bar.addWidget(self.status_label, stretch=1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(160)
        self.progress_bar.setFixedHeight(10)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(False)
        self.status_bar.addPermanentWidget(self.progress_bar)

        self.lbl_cursor_info = QLabel("X: —  Y: —  RGBA: —")
        self.lbl_cursor_info.setStyleSheet("padding: 0 12px; font-family: monospace;")
        self.status_bar.addPermanentWidget(self.lbl_cursor_info)

        self.svg_stats_badge = QLabel("")
        self.svg_stats_badge.setStyleSheet("font-weight: 700; padding-right: 10px;")
        self.status_bar.addPermanentWidget(self.svg_stats_badge)

    def _build_options_bar(self) -> QFrame:
        """Photoshop-style top Contextual Options Bar + Preview & Quick Export Bar."""
        bar = QFrame()
        bar.setObjectName("OptionsBar")
        bar.setFixedHeight(48)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(8)

        # File Open + Undo/Redo quick buttons
        self.btn_open = QPushButton("Open...")
        self.btn_open.setObjectName("PrimaryBtn")
        self.btn_open.setToolTip("Import Image or SVG (Ctrl+O)")
        self.btn_open.clicked.connect(self.prompt_open_file)
        layout.addWidget(self.btn_open)

        self.btn_undo = QPushButton("↶")
        self.btn_undo.setFixedWidth(30)
        self.btn_undo.setToolTip("Undo (Ctrl+Z)")
        self.btn_undo.clicked.connect(self.undo)
        layout.addWidget(self.btn_undo)

        self.btn_redo = QPushButton("↷")
        self.btn_redo.setFixedWidth(30)
        self.btn_redo.setToolTip("Redo (Ctrl+Y)")
        self.btn_redo.clicked.connect(self.redo)
        layout.addWidget(self.btn_redo)

        # Divider label showing active tool name
        self.lbl_active_tool = QLabel("┃  Hand / Pan Tool")
        self.lbl_active_tool.setStyleSheet("font-weight: 700; padding: 0 6px;")
        layout.addWidget(self.lbl_active_tool)

        # Contextual Tool Options Stack (changes automatically per active tool!)
        self.context_stack = QStackedWidget()
        self._build_context_stack_pages()
        layout.addWidget(self.context_stack, stretch=1)

        # Preview Mode Segmented Switcher
        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)

        self.btn_view_edited = QPushButton("Raster")
        self.btn_view_edited.setCheckable(True)
        self.btn_view_edited.setChecked(True)
        self.btn_view_edited.setToolTip("View edited raster image")
        self.btn_view_edited.clicked.connect(lambda: self._set_preview_mode("edited"))
        self.view_group.addButton(self.btn_view_edited)
        layout.addWidget(self.btn_view_edited)

        self.btn_view_svg = QPushButton("SVG Vector")
        self.btn_view_svg.setCheckable(True)
        self.btn_view_svg.setToolTip("Live preview of laser SVG vector lines")
        self.btn_view_svg.clicked.connect(lambda: self._set_preview_mode("svg"))
        self.view_group.addButton(self.btn_view_svg)
        layout.addWidget(self.btn_view_svg)

        self.btn_view_split = QPushButton("Split")
        self.btn_view_split.setCheckable(True)
        self.btn_view_split.setToolTip("Drag split curtain to compare Before/After or Raster/Vector")
        self.btn_view_split.clicked.connect(lambda: self._set_preview_mode("split"))
        self.view_group.addButton(self.btn_view_split)
        layout.addWidget(self.btn_view_split)

        layout.addSpacing(4)

        # Quick Format Selector + Export Button
        self.combo_format = QComboBox()
        self.combo_format.setMinimumWidth(105)
        for fmt_code, ext, _ in EXPORT_FORMATS:
            self.combo_format.addItem(f"{fmt_code} ({ext})", fmt_code)
        self.combo_format.currentIndexChanged.connect(self._on_format_changed)
        layout.addWidget(self.combo_format)

        self.btn_export = QPushButton("Export")
        self.btn_export.setObjectName("AccentBtn")
        self.btn_export.setToolTip("Convert and save result (Ctrl+S)")
        self.btn_export.clicked.connect(self.prompt_export_file)
        layout.addWidget(self.btn_export)

        # Quick Customize UI popup button
        self.btn_customize = QPushButton("⚙ UI")
        self.btn_customize.setToolTip("Customize Theme, Accent Color, Font Size & Workspace Layout")
        self.btn_customize.clicked.connect(self._show_customize_menu)
        layout.addWidget(self.btn_customize)

        return bar

    def _build_context_stack_pages(self) -> None:
        """Create the contextual options pages for each tool (just like Photoshop's top bar)."""
        # Page 0: Hand / Pan & View Options
        p_pan = QWidget()
        l_pan = QHBoxLayout(p_pan)
        l_pan.setContentsMargins(0, 0, 0, 0)
        l_pan.setSpacing(6)
        btn_zout = QPushButton("−")
        btn_zout.setFixedWidth(26)
        btn_zout.clicked.connect(lambda: self.canvas.set_zoom(self.canvas._zoom / 1.25))
        l_pan.addWidget(btn_zout)
        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setFixedWidth(46)
        self.lbl_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l_pan.addWidget(self.lbl_zoom)
        btn_zin = QPushButton("+")
        btn_zin.setFixedWidth(26)
        btn_zin.clicked.connect(lambda: self.canvas.set_zoom(self.canvas._zoom * 1.25))
        l_pan.addWidget(btn_zin)
        btn_fit = QPushButton("Fit Screen")
        btn_fit.clicked.connect(self.canvas.fit_to_view)
        l_pan.addWidget(btn_fit)
        btn_100 = QPushButton("100%")
        btn_100.clicked.connect(lambda: self.canvas.set_zoom(1.0))
        l_pan.addWidget(btn_100)
        l_pan.addWidget(QLabel("Backdrop:"))
        self.combo_backdrop = QComboBox()
        self.combo_backdrop.addItem("Checkerboard", "checker")
        self.combo_backdrop.addItem("White Paper", "white")
        self.combo_backdrop.addItem("Dark Slate", "dark")
        self.combo_backdrop.currentIndexChanged.connect(
            lambda: self.canvas.set_backdrop_mode(self.combo_backdrop.currentData())
        )
        l_pan.addWidget(self.combo_backdrop)
        l_pan.addStretch(1)
        self.context_stack.addWidget(p_pan)  # index 0

        # Page 1: Cutout Lasso Options
        p_cut = QWidget()
        l_cut = QHBoxLayout(p_cut)
        l_cut.setContentsMargins(0, 0, 0, 0)
        l_cut.setSpacing(6)
        btn_keep = QPushButton("Keep Selected (Isolate Cutout)")
        btn_keep.setObjectName("PrimaryBtn")
        btn_keep.clicked.connect(lambda: self.execute_cutout("keep"))
        l_cut.addWidget(btn_keep)
        btn_smart = QPushButton("Smart AI Object Snap")
        btn_smart.setObjectName("AccentBtn")
        btn_smart.clicked.connect(lambda: self.execute_cutout("smart"))
        l_cut.addWidget(btn_smart)
        btn_hole = QPushButton("Punch Hole (Delete Inside)")
        btn_hole.setObjectName("DangerBtn")
        btn_hole.clicked.connect(lambda: self.execute_cutout("remove"))
        l_cut.addWidget(btn_hole)
        btn_clr_cut = QPushButton("Clear Lasso")
        btn_clr_cut.clicked.connect(self._clear_cutout_selection)
        l_cut.addWidget(btn_clr_cut)
        l_cut.addStretch(1)
        self.context_stack.addWidget(p_cut)  # index 1

        # Page 2: Brush / Eraser / Pen Options
        p_brush = QWidget()
        l_brush = QHBoxLayout(p_brush)
        l_brush.setContentsMargins(0, 0, 0, 0)
        l_brush.setSpacing(6)
        self.lbl_brush = QLabel("Size: 24px")
        self.lbl_brush.setFixedWidth(68)
        l_brush.addWidget(self.lbl_brush)
        self.slider_brush = QSlider(Qt.Orientation.Horizontal)
        self.slider_brush.setRange(1, 160)
        self.slider_brush.setValue(24)
        self.slider_brush.setFixedWidth(130)
        self.slider_brush.valueChanged.connect(self._on_brush_size_changed)
        l_brush.addWidget(self.slider_brush)
        for sz in (6, 18, 40, 80):
            b_sz = QPushButton(f"{sz}px")
            b_sz.clicked.connect(lambda _, s=sz: self.slider_brush.setValue(s))
            l_brush.addWidget(b_sz)
        l_brush.addStretch(1)
        self.context_stack.addWidget(p_brush)  # index 2

        # Page 3: Vector Trace Draw & Magic Trace Options
        p_trace = QWidget()
        l_trace = QHBoxLayout(p_trace)
        l_trace.setContentsMargins(0, 0, 0, 0)
        l_trace.setSpacing(6)
        self.chk_top_overlay = QCheckBox("Live Trace Overlay")
        self.chk_top_overlay.toggled.connect(self._sync_trace_overlay_toggle)
        l_trace.addWidget(self.chk_top_overlay)
        btn_finish_path = QPushButton("Finish Line")
        btn_finish_path.clicked.connect(lambda: self.canvas._finish_active_trace(closed=False))
        l_trace.addWidget(btn_finish_path)
        btn_close_loop = QPushButton("Close Loop")
        btn_close_loop.clicked.connect(lambda: self.canvas._finish_active_trace(closed=True))
        l_trace.addWidget(btn_close_loop)
        btn_undo_tr = QPushButton("Undo Path")
        btn_undo_tr.clicked.connect(self._undo_last_manual_trace)
        l_trace.addWidget(btn_undo_tr)
        btn_clr_tr = QPushButton("Clear Paths")
        btn_clr_tr.clicked.connect(self._clear_manual_traces)
        l_trace.addWidget(btn_clr_tr)
        l_trace.addStretch(1)
        self.context_stack.addWidget(p_trace)  # index 3

        # Page 4: Eyedropper / Color Key Options
        p_pick = QWidget()
        l_pick = QHBoxLayout(p_pick)
        l_pick.setContentsMargins(0, 0, 0, 0)
        l_pick.setSpacing(6)
        l_pick.addWidget(QLabel("Click any pixel to remove its color:"))
        btn_q_white = QPushButton("Remove White BG")
        btn_q_white.clicked.connect(lambda: self.run_color_bg_removal((255, 255, 255), None))
        l_pick.addWidget(btn_q_white)
        btn_q_black = QPushButton("Remove Black BG")
        btn_q_black.clicked.connect(lambda: self.run_color_bg_removal((0, 0, 0), None))
        l_pick.addWidget(btn_q_black)
        l_pick.addStretch(1)
        self.context_stack.addWidget(p_pick)  # index 4

        # Page 5: Crop & Transform Options
        p_crop = QWidget()
        l_crop = QHBoxLayout(p_crop)
        l_crop.setContentsMargins(0, 0, 0, 0)
        l_crop.setSpacing(6)
        self.btn_apply_crop = QPushButton("Apply Crop")
        self.btn_apply_crop.setObjectName("PrimaryBtn")
        self.btn_apply_crop.clicked.connect(self._apply_crop)
        l_crop.addWidget(self.btn_apply_crop)
        btn_trim_top = QPushButton("Auto-Trim Borders")
        btn_trim_top.clicked.connect(self.run_auto_trim)
        l_crop.addWidget(btn_trim_top)
        btn_rl = QPushButton("⟲ 90°")
        btn_rl.clicked.connect(lambda: self.transform_image("rot_ccw"))
        l_crop.addWidget(btn_rl)
        btn_rr = QPushButton("⟳ 90°")
        btn_rr.clicked.connect(lambda: self.transform_image("rot_cw"))
        l_crop.addWidget(btn_rr)
        btn_fh = QPushButton("⇄ Flip H")
        btn_fh.clicked.connect(lambda: self.transform_image("flip_h"))
        l_crop.addWidget(btn_fh)
        btn_fv = QPushButton("⇅ Flip V")
        btn_fv.clicked.connect(lambda: self.transform_image("flip_v"))
        l_crop.addWidget(btn_fv)
        l_crop.addStretch(1)
        self.context_stack.addWidget(p_crop)  # index 5

    # ------------------------------------------------------------------
    # Left Vertical Photoshop Tool Palette Dock
    # ------------------------------------------------------------------
    def _build_left_tools_dock(self) -> None:
        self.dock_tools = QDockWidget("Tools", self)
        self.dock_tools.setObjectName("DockTools")
        self.dock_tools.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.dock_tools.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )

        palette = QFrame()
        palette.setObjectName("LeftToolPalette")
        palette.setFixedWidth(68)
        layout = QVBoxLayout(palette)
        layout.setContentsMargins(5, 8, 5, 8)
        layout.setSpacing(4)

        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)

        # (tool_key, icon_label, full_title, shortcut_key, context_page_idx)
        self._tool_defs = [
            ("pan", "✋\nPan (H)", "Hand / Pan Tool (H)", "H", 0),
            ("cutout", "✂\nCutout (L)", "Cutout Lasso Tool (L) — Draw around area to isolate or remove", "L", 1),
            ("trace_wand", "🪄\nWand (W)", "Magic Trace Wand (W) — Click shape to auto-trace vector outline", "W", 3),
            ("trace_draw", "✒\nPen (P)", "Vector Trace Pen (P) — Draw custom laser vector paths", "P", 3),
            ("picker", "💧\nPick (I)", "BG Color Eyedropper (I) — Click background pixel to remove color", "I", 4),
            ("eraser", "⌫\nErase (E)", "Background Eraser Brush (E) — Erase scraps directly", "E", 2),
            ("restore", "↺\nHeal (Y)", "History Restore Brush (Y) — Paint back original image pixels", "Y", 2),
            ("pen_black", "✎\nBlack (B)", "Laser Black Pen (B) — Draw solid black engraving lines", "B", 2),
            ("pen_white", "◻\nWhite (D)", "White Mask Pen (D) — Cover unwanted dark spots", "D", 2),
            ("crop", "⌗\nCrop (C)", "Crop & Trim Tool (C)", "C", 5),
        ]

        self._tool_buttons: dict[str, QPushButton] = {}
        for key, label, tip, shortcut_char, _ in self._tool_defs:
            btn = QPushButton(label)
            btn.setObjectName("ToolDockBtn")
            btn.setCheckable(True)
            btn.setFixedHeight(44)
            btn.setToolTip(tip)
            if key == "pan":
                btn.setChecked(True)
            btn.clicked.connect(lambda checked, k=key: self._select_tool(k))
            self.tool_group.addButton(btn)
            self._tool_buttons[key] = btn
            layout.addWidget(btn)

        layout.addStretch(1)

        # Quick 1-Click AI & Trim buttons at bottom of tool palette
        btn_quick_ai = QPushButton("✨\nAI BG")
        btn_quick_ai.setObjectName("AccentBtn")
        btn_quick_ai.setFixedHeight(42)
        btn_quick_ai.setToolTip("1-Click Studio AI Background Removal (Ctrl+Shift+B)")
        btn_quick_ai.clicked.connect(self.run_ai_bg_removal)
        layout.addWidget(btn_quick_ai)

        btn_quick_trim = QPushButton("◰\nTrim")
        btn_quick_trim.setFixedHeight(38)
        btn_quick_trim.setToolTip("Auto-Trim Transparent Borders")
        btn_quick_trim.clicked.connect(self.run_auto_trim)
        layout.addWidget(btn_quick_trim)

        self.dock_tools.setWidget(palette)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock_tools)

    # ------------------------------------------------------------------
    # Right Rearrangeable Photoshop Inspector Docks
    # ------------------------------------------------------------------
    def _wrap_dock_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(335)
        scroll.setWidget(widget)
        return scroll

    def _build_right_inspector_docks(self) -> None:
        # Dock 1: AI Studio & Cutout
        self.dock_bg = QDockWidget("AI Studio & Cutout", self)
        self.dock_bg.setObjectName("DockAIStudio")
        self.dock_bg.setWidget(self._wrap_dock_scroll(self._build_panel_bg_cutout()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_bg)

        # Dock 2: Upscale & Adjustments
        self.dock_edit = QDockWidget("Upscale & Laser Prep", self)
        self.dock_edit.setObjectName("DockUpscaleEdit")
        self.dock_edit.setWidget(self._wrap_dock_scroll(self._build_panel_upscale_edit()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_edit)

        # Dock 3: Vector Trace & Export
        self.dock_svg = QDockWidget("Vector Trace & Export", self)
        self.dock_svg.setObjectName("DockVectorSVG")
        self.dock_svg.setWidget(self._wrap_dock_scroll(self._build_panel_trace_svg()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_svg)

        # Dock 4: History & Info (Photoshop-style History stack!)
        self.dock_history = QDockWidget("History & Document Info", self)
        self.dock_history.setObjectName("DockHistory")
        self.dock_history.setWidget(self._build_panel_history_info())
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_history)

        # Tabify the main 3 tool docks on the top-right and keep History & Info stacked below them!
        self.tabifyDockWidget(self.dock_bg, self.dock_edit)
        self.tabifyDockWidget(self.dock_edit, self.dock_svg)
        self.dock_bg.raise_()

    def _build_panel_bg_cutout(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # Studio AI Background Removal
        grp_ai = QGroupBox("Studio AI Background Removal")
        ai_layout = QVBoxLayout(grp_ai)
        ai_desc = QLabel(
            "PhotoRoom-grade BRIA RMBG-1.4 (1024×1024 HD) with edge matting & color decontamination."
        )
        ai_desc.setWordWrap(True)
        ai_desc.setStyleSheet("font-weight: normal;")
        ai_layout.addWidget(ai_desc)

        self.btn_ai_remove = QPushButton("✨ Remove Background (Studio AI HD)")
        self.btn_ai_remove.setObjectName("AccentBtn")
        self.btn_ai_remove.clicked.connect(self.run_ai_bg_removal)
        ai_layout.addWidget(self.btn_ai_remove)

        self.btn_smart_border = QPushButton("⚡ Instant Auto-Border Remove (Logos/Art)")
        self.btn_smart_border.setObjectName("PrimaryBtn")
        self.btn_smart_border.clicked.connect(self.run_smart_border_bg_removal)
        ai_layout.addWidget(self.btn_smart_border)
        layout.addWidget(grp_ai)

        # Cutout Tool
        grp_cutout = QGroupBox("Cutout Lasso Tool (L)")
        cut_layout = QVBoxLayout(grp_cutout)
        self.btn_start_cutout = QPushButton("✂ Activate Cutout Lasso on Canvas")
        self.btn_start_cutout.setObjectName("PrimaryBtn")
        self.btn_start_cutout.clicked.connect(lambda: self._select_tool("cutout"))
        cut_layout.addWidget(self.btn_start_cutout)

        cut_actions = QHBoxLayout()
        self.btn_cut_keep = QPushButton("Keep Inside")
        self.btn_cut_keep.clicked.connect(lambda: self.execute_cutout("keep"))
        cut_actions.addWidget(self.btn_cut_keep)

        self.btn_cut_smart = QPushButton("Smart Snap")
        self.btn_cut_smart.clicked.connect(lambda: self.execute_cutout("smart"))
        cut_actions.addWidget(self.btn_cut_smart)

        self.btn_cut_hole = QPushButton("Punch Hole")
        self.btn_cut_hole.clicked.connect(lambda: self.execute_cutout("remove"))
        cut_actions.addWidget(self.btn_cut_hole)
        cut_layout.addLayout(cut_actions)
        layout.addWidget(grp_cutout)

        # Color / Threshold Background Removal
        grp_color = QGroupBox("Color-Key Background Removal (I)")
        col_layout = QVBoxLayout(grp_color)
        col_layout.setSpacing(7)

        quick_row = QHBoxLayout()
        self.btn_rm_white = QPushButton("Remove White BG")
        self.btn_rm_white.clicked.connect(lambda: self.run_color_bg_removal((255, 255, 255), None))
        quick_row.addWidget(self.btn_rm_white)

        self.btn_rm_black = QPushButton("Remove Black BG")
        self.btn_rm_black.clicked.connect(lambda: self.run_color_bg_removal((0, 0, 0), None))
        quick_row.addWidget(self.btn_rm_black)
        col_layout.addLayout(quick_row)

        pick_row = QHBoxLayout()
        self.btn_eyedropper = QPushButton("💧 Pick Color on Image")
        self.btn_eyedropper.clicked.connect(lambda: self._select_tool("picker"))
        pick_row.addWidget(self.btn_eyedropper)

        self.lbl_color_swatch = QLabel("  #FFFFFF  ")
        self.lbl_color_swatch.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_color_swatch.setStyleSheet(
            "background-color: #FFFFFF; color: #0F172A; border-radius: 4px; font-weight: 700; padding: 4px;"
        )
        pick_row.addWidget(self.lbl_color_swatch)
        col_layout.addLayout(pick_row)

        tol_header = QHBoxLayout()
        tol_header.addWidget(QLabel("Color Tolerance:"))
        self.lbl_tol_val = QLabel("30%")
        self.lbl_tol_val.setAlignment(Qt.AlignmentFlag.AlignRight)
        tol_header.addWidget(self.lbl_tol_val)
        col_layout.addLayout(tol_header)

        self.slider_tolerance = QSlider(Qt.Orientation.Horizontal)
        self.slider_tolerance.setRange(1, 95)
        self.slider_tolerance.setValue(30)
        self.slider_tolerance.valueChanged.connect(lambda v: self.lbl_tol_val.setText(f"{v}%"))
        col_layout.addWidget(self.slider_tolerance)

        feath_header = QHBoxLayout()
        feath_header.addWidget(QLabel("Edge Feather:"))
        self.lbl_feather_val = QLabel("1 px")
        self.lbl_feather_val.setAlignment(Qt.AlignmentFlag.AlignRight)
        feath_header.addWidget(self.lbl_feather_val)
        col_layout.addLayout(feath_header)

        self.slider_feather = QSlider(Qt.Orientation.Horizontal)
        self.slider_feather.setRange(0, 10)
        self.slider_feather.setValue(1)
        self.slider_feather.valueChanged.connect(lambda v: self.lbl_feather_val.setText(f"{v} px"))
        col_layout.addWidget(self.slider_feather)

        self.chk_contiguous = QCheckBox("Contiguous outer background only")
        self.chk_contiguous.setChecked(True)
        col_layout.addWidget(self.chk_contiguous)

        self.btn_apply_picked_color = QPushButton("Remove Selected Color")
        self.btn_apply_picked_color.clicked.connect(
            lambda: self.run_color_bg_removal(self._picked_bg_color, self._picked_seed_pt)
        )
        col_layout.addWidget(self.btn_apply_picked_color)

        self.btn_autotrim = QPushButton("◰ Auto-Trim Transparent Borders")
        self.btn_autotrim.clicked.connect(self.run_auto_trim)
        col_layout.addWidget(self.btn_autotrim)

        layout.addWidget(grp_color)
        layout.addStretch(1)
        return page

    def _build_panel_upscale_edit(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # Resolution Upgrading / Super-Resolution
        grp_upscale = QGroupBox("Resolution Upgrader (Super-Resolution)")
        up_layout = QVBoxLayout(grp_upscale)
        up_layout.setSpacing(7)

        self.btn_up_2x_art = QPushButton("2× Crisp Vector-Ready Upscale (Logos / Laser)")
        self.btn_up_2x_art.setObjectName("PrimaryBtn")
        self.btn_up_2x_art.clicked.connect(lambda: self.run_upscale(scale=2, mode="art"))
        up_layout.addWidget(self.btn_up_2x_art)

        self.btn_up_2x_photo = QPushButton("2× HD Photo Super-Resolution (Subjects)")
        self.btn_up_2x_photo.setObjectName("AccentBtn")
        self.btn_up_2x_photo.clicked.connect(lambda: self.run_upscale(scale=2, mode="photo"))
        up_layout.addWidget(self.btn_up_2x_photo)

        up_row2 = QHBoxLayout()
        self.btn_up_4x = QPushButton("4× Ultra HD Upscale")
        self.btn_up_4x.clicked.connect(lambda: self.run_upscale(scale=4, mode="art"))
        up_row2.addWidget(self.btn_up_4x)

        self.btn_up_1x = QPushButton("1× Clarify & De-Noise")
        self.btn_up_1x.clicked.connect(lambda: self.run_upscale(scale=1, mode="photo"))
        up_row2.addWidget(self.btn_up_1x)
        up_layout.addLayout(up_row2)
        layout.addWidget(grp_upscale)

        # Laser B&W Threshold Prep
        grp_bw = QGroupBox("Laser B&W Threshold Preparation")
        bw_layout = QVBoxLayout(grp_bw)
        bw_layout.setSpacing(7)

        self.chk_bw_mode = QCheckBox("Enable High-Contrast B&W Laser Mode")
        self.chk_bw_mode.toggled.connect(self._on_adjustments_changed)
        bw_layout.addWidget(self.chk_bw_mode)

        th_row = QHBoxLayout()
        th_row.addWidget(QLabel("Black/White Cutoff:"))
        self.lbl_bw_thresh = QLabel("140")
        self.lbl_bw_thresh.setAlignment(Qt.AlignmentFlag.AlignRight)
        th_row.addWidget(self.lbl_bw_thresh)
        bw_layout.addLayout(th_row)

        self.slider_bw_thresh = QSlider(Qt.Orientation.Horizontal)
        self.slider_bw_thresh.setRange(1, 254)
        self.slider_bw_thresh.setValue(140)
        self.slider_bw_thresh.valueChanged.connect(self._on_adjustments_changed)
        bw_layout.addWidget(self.slider_bw_thresh)

        self.chk_adaptive = QCheckBox("Adaptive Threshold (Line Art / Sketches)")
        self.chk_adaptive.toggled.connect(self._on_adjustments_changed)
        bw_layout.addWidget(self.chk_adaptive)

        self.chk_bw_trans = QCheckBox("Make white background transparent")
        self.chk_bw_trans.toggled.connect(self._on_adjustments_changed)
        bw_layout.addWidget(self.chk_bw_trans)
        layout.addWidget(grp_bw)

        # Tone & Noise Adjustments
        grp_tone = QGroupBox("Tone, Smooth & Despeckle")
        tone_layout = QVBoxLayout(grp_tone)
        tone_layout.setSpacing(7)

        b_row = QHBoxLayout()
        b_row.addWidget(QLabel("Brightness:"))
        self.lbl_bright = QLabel("0")
        self.lbl_bright.setAlignment(Qt.AlignmentFlag.AlignRight)
        b_row.addWidget(self.lbl_bright)
        tone_layout.addLayout(b_row)

        self.slider_bright = QSlider(Qt.Orientation.Horizontal)
        self.slider_bright.setRange(-100, 100)
        self.slider_bright.setValue(0)
        self.slider_bright.valueChanged.connect(self._on_adjustments_changed)
        tone_layout.addWidget(self.slider_bright)

        c_row = QHBoxLayout()
        c_row.addWidget(QLabel("Contrast:"))
        self.lbl_contrast = QLabel("0")
        self.lbl_contrast.setAlignment(Qt.AlignmentFlag.AlignRight)
        c_row.addWidget(self.lbl_contrast)
        tone_layout.addLayout(c_row)

        self.slider_contrast = QSlider(Qt.Orientation.Horizontal)
        self.slider_contrast.setRange(-100, 100)
        self.slider_contrast.setValue(0)
        self.slider_contrast.valueChanged.connect(self._on_adjustments_changed)
        tone_layout.addWidget(self.slider_contrast)

        d_row = QHBoxLayout()
        d_row.addWidget(QLabel("Despeckle (Remove Stray Noise):"))
        self.lbl_despeckle = QLabel("0")
        self.lbl_despeckle.setAlignment(Qt.AlignmentFlag.AlignRight)
        d_row.addWidget(self.lbl_despeckle)
        tone_layout.addLayout(d_row)

        self.slider_despeckle = QSlider(Qt.Orientation.Horizontal)
        self.slider_despeckle.setRange(0, 8)
        self.slider_despeckle.setValue(0)
        self.slider_despeckle.valueChanged.connect(self._on_adjustments_changed)
        tone_layout.addWidget(self.slider_despeckle)

        s_row = QHBoxLayout()
        s_row.addWidget(QLabel("Edge Smoothing:"))
        self.lbl_blur = QLabel("0")
        self.lbl_blur.setAlignment(Qt.AlignmentFlag.AlignRight)
        s_row.addWidget(self.lbl_blur)
        tone_layout.addLayout(s_row)

        self.slider_blur = QSlider(Qt.Orientation.Horizontal)
        self.slider_blur.setRange(0, 8)
        self.slider_blur.setValue(0)
        self.slider_blur.valueChanged.connect(self._on_adjustments_changed)
        tone_layout.addWidget(self.slider_blur)

        self.chk_invert = QCheckBox("Invert Image Colors")
        self.chk_invert.toggled.connect(self._on_adjustments_changed)
        tone_layout.addWidget(self.chk_invert)

        adj_btns = QHBoxLayout()
        btn_reset_adj = QPushButton("Reset Sliders")
        btn_reset_adj.clicked.connect(self.reset_adjustment_sliders)
        adj_btns.addWidget(btn_reset_adj)

        btn_bake_adj = QPushButton("Commit to Layer")
        btn_bake_adj.setObjectName("PrimaryBtn")
        btn_bake_adj.clicked.connect(self.bake_adjustments)
        adj_btns.addWidget(btn_bake_adj)
        tone_layout.addLayout(adj_btns)

        layout.addWidget(grp_tone)
        layout.addStretch(1)
        return page

    def _build_panel_trace_svg(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # Interactive Tracing Tool
        grp_interactive_trace = QGroupBox("Interactive Vector Tracing (W / P)")
        it_layout = QVBoxLayout(grp_interactive_trace)
        it_layout.setSpacing(7)

        self.chk_trace_overlay = QCheckBox("Show Live Vector Trace Overlay on Image")
        self.chk_trace_overlay.toggled.connect(self._on_trace_overlay_toggled)
        it_layout.addWidget(self.chk_trace_overlay)

        trace_btn_row = QHBoxLayout()
        btn_draw_trace = QPushButton("✒ Trace Pen (P)")
        btn_draw_trace.setObjectName("PrimaryBtn")
        btn_draw_trace.clicked.connect(lambda: self._select_tool("trace_draw"))
        trace_btn_row.addWidget(btn_draw_trace)

        btn_wand_trace = QPushButton("🪄 Magic Trace (W)")
        btn_wand_trace.setObjectName("AccentBtn")
        btn_wand_trace.clicked.connect(lambda: self._select_tool("trace_wand"))
        trace_btn_row.addWidget(btn_wand_trace)
        it_layout.addLayout(trace_btn_row)

        trace_manage_row = QHBoxLayout()
        self.btn_undo_trace = QPushButton("Undo Last Path")
        self.btn_undo_trace.clicked.connect(self._undo_last_manual_trace)
        trace_manage_row.addWidget(self.btn_undo_trace)

        self.btn_clear_trace = QPushButton("Clear Manual Paths")
        self.btn_clear_trace.clicked.connect(self._clear_manual_traces)
        trace_manage_row.addWidget(self.btn_clear_trace)
        it_layout.addLayout(trace_manage_row)
        layout.addWidget(grp_interactive_trace)

        # Laser SVG Auto-Vectorizer
        grp_svg = QGroupBox("Laser SVG Auto-Vectorizer")
        svg_layout = QVBoxLayout(grp_svg)
        svg_layout.setSpacing(7)

        svg_layout.addWidget(QLabel("Vector Trace Style:"))
        self.combo_trace_mode = QComboBox()
        self.combo_trace_mode.addItem("Filled Silhouette (Laser Engrave)", "silhouette")
        self.combo_trace_mode.addItem("Vector Outlines (Laser Cut Paths)", "outlines")
        self.combo_trace_mode.addItem("Centerline Trace (Single-Line Art)", "centerline")
        self.combo_trace_mode.addItem("Edge Contours (Photo to Line Art)", "edges")
        self.combo_trace_mode.addItem("Full Color Vector (Multi-Layer SVG)", "color")
        self.combo_trace_mode.addItem("Manual Trace Paths Only", "manual_only")
        self.combo_trace_mode.currentIndexChanged.connect(self._on_svg_params_changed)
        svg_layout.addWidget(self.combo_trace_mode)

        t_row = QHBoxLayout()
        t_row.addWidget(QLabel("Vector Trace Cutoff:"))
        self.lbl_svg_thresh = QLabel("140")
        self.lbl_svg_thresh.setAlignment(Qt.AlignmentFlag.AlignRight)
        t_row.addWidget(self.lbl_svg_thresh)
        svg_layout.addLayout(t_row)

        self.slider_svg_thresh = QSlider(Qt.Orientation.Horizontal)
        self.slider_svg_thresh.setRange(5, 250)
        self.slider_svg_thresh.setValue(140)
        self.slider_svg_thresh.valueChanged.connect(self._on_svg_params_changed)
        svg_layout.addWidget(self.slider_svg_thresh)

        sp_row = QHBoxLayout()
        sp_row.addWidget(QLabel("Ignore Scraps Smaller Than:"))
        self.lbl_svg_speckle = QLabel("4 px")
        self.lbl_svg_speckle.setAlignment(Qt.AlignmentFlag.AlignRight)
        sp_row.addWidget(self.lbl_svg_speckle)
        svg_layout.addLayout(sp_row)

        self.slider_svg_speckle = QSlider(Qt.Orientation.Horizontal)
        self.slider_svg_speckle.setRange(0, 80)
        self.slider_svg_speckle.setValue(4)
        self.slider_svg_speckle.valueChanged.connect(self._on_svg_params_changed)
        svg_layout.addWidget(self.slider_svg_speckle)

        sm_row = QHBoxLayout()
        sm_row.addWidget(QLabel("Curve Smoothness:"))
        self.lbl_svg_smooth = QLabel("1.00")
        self.lbl_svg_smooth.setAlignment(Qt.AlignmentFlag.AlignRight)
        sm_row.addWidget(self.lbl_svg_smooth)
        svg_layout.addLayout(sm_row)

        self.slider_svg_smooth = QSlider(Qt.Orientation.Horizontal)
        self.slider_svg_smooth.setRange(0, 134)
        self.slider_svg_smooth.setValue(100)
        self.slider_svg_smooth.valueChanged.connect(self._on_svg_params_changed)
        svg_layout.addWidget(self.slider_svg_smooth)

        sw_row = QHBoxLayout()
        sw_row.addWidget(QLabel("Line Stroke Thickness:"))
        self.lbl_svg_stroke = QLabel("1.2 px")
        self.lbl_svg_stroke.setAlignment(Qt.AlignmentFlag.AlignRight)
        sw_row.addWidget(self.lbl_svg_stroke)
        svg_layout.addLayout(sw_row)

        self.slider_svg_stroke = QSlider(Qt.Orientation.Horizontal)
        self.slider_svg_stroke.setRange(2, 50)
        self.slider_svg_stroke.setValue(12)
        self.slider_svg_stroke.valueChanged.connect(self._on_svg_params_changed)
        svg_layout.addWidget(self.slider_svg_stroke)

        self.chk_svg_invert = QCheckBox("Invert Vector Trace (Trace light areas)")
        self.chk_svg_invert.toggled.connect(self._on_svg_params_changed)
        svg_layout.addWidget(self.chk_svg_invert)

        self.lbl_svg_detail_box = QLabel("Vector Preview: Not generated yet")
        self.lbl_svg_detail_box.setStyleSheet(
            "border-radius: 5px; padding: 7px; font-weight: 700;"
        )
        svg_layout.addWidget(self.lbl_svg_detail_box)

        btn_preview_svg = QPushButton("Show Live SVG Vector Preview")
        btn_preview_svg.setObjectName("PrimaryBtn")
        btn_preview_svg.clicked.connect(lambda: self._set_preview_mode("svg"))
        svg_layout.addWidget(btn_preview_svg)

        layout.addWidget(grp_svg)

        # Raster Export Settings
        grp_raster = QGroupBox("Raster Export Options (JPG / WEBP / PDF)")
        r_layout = QVBoxLayout(grp_raster)
        r_layout.setSpacing(7)

        q_row = QHBoxLayout()
        q_row.addWidget(QLabel("Compression Quality:"))
        self.lbl_quality = QLabel("92%")
        self.lbl_quality.setAlignment(Qt.AlignmentFlag.AlignRight)
        q_row.addWidget(self.lbl_quality)
        r_layout.addLayout(q_row)

        self.slider_quality = QSlider(Qt.Orientation.Horizontal)
        self.slider_quality.setRange(15, 100)
        self.slider_quality.setValue(92)
        self.slider_quality.valueChanged.connect(lambda v: self.lbl_quality.setText(f"{v}%"))
        r_layout.addWidget(self.slider_quality)

        bg_row = QHBoxLayout()
        bg_row.addWidget(QLabel("JPG/BMP Fill Color:"))
        self.btn_pick_export_bg = QPushButton("White (#FFFFFF)")
        self.btn_pick_export_bg.clicked.connect(self._choose_export_bg_color)
        bg_row.addWidget(self.btn_pick_export_bg)
        r_layout.addLayout(bg_row)
        layout.addWidget(grp_raster)

        self.btn_export_bottom = QPushButton("Convert & Save File (Ctrl+S)...")
        self.btn_export_bottom.setObjectName("AccentBtn")
        self.btn_export_bottom.setMinimumHeight(38)
        self.btn_export_bottom.clicked.connect(self.prompt_export_file)
        layout.addWidget(self.btn_export_bottom)

        layout.addStretch(1)
        return page

    def _build_panel_history_info(self) -> QWidget:
        """Photoshop-style clickable History Stack & Document Info Inspector."""
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        self.lbl_file_info = QLabel("No document loaded")
        self.lbl_file_info.setStyleSheet("font-weight: 700;")
        layout.addWidget(self.lbl_file_info)

        self.history_list = QListWidget()
        self.history_list.setMinimumHeight(130)
        self.history_list.setToolTip("Click any history step to jump directly to that state")
        self.history_list.currentRowChanged.connect(self._on_history_row_clicked)
        layout.addWidget(self.history_list, stretch=1)

        hist_btns = QHBoxLayout()
        btn_h_undo = QPushButton("↶ Step Back")
        btn_h_undo.clicked.connect(self.undo)
        hist_btns.addWidget(btn_h_undo)

        btn_h_redo = QPushButton("↷ Step Forward")
        btn_h_redo.clicked.connect(self.redo)
        hist_btns.addWidget(btn_h_redo)

        self.btn_reset = QPushButton("Reset Original")
        self.btn_reset.clicked.connect(self.reset_to_original)
        hist_btns.addWidget(self.btn_reset)
        layout.addLayout(hist_btns)

        return panel

    # ------------------------------------------------------------------
    # Menu Bar & Workspace / Theme Customization
    # ------------------------------------------------------------------
    def _build_menu_bar(self) -> None:
        mbar = self.menuBar()

        # 1. File Menu
        m_file = mbar.addMenu("&File")
        act_open = QAction("Import Image / SVG...", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self.prompt_open_file)
        m_file.addAction(act_open)

        act_save = QAction("Export / Convert File...", self)
        act_save.setShortcut("Ctrl+S")
        act_save.triggered.connect(self.prompt_export_file)
        m_file.addAction(act_save)

        m_file.addSeparator()
        act_reset = QAction("Reset to Original Import", self)
        act_reset.triggered.connect(self.reset_to_original)
        m_file.addAction(act_reset)

        m_file.addSeparator()
        act_quit = QAction("Quit", self)
        act_quit.setShortcut("Ctrl+Q")
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_quit)

        # 2. Edit Menu
        m_edit = mbar.addMenu("&Edit")
        act_undo = QAction("Undo", self)
        act_undo.setShortcut("Ctrl+Z")
        act_undo.triggered.connect(self.undo)
        m_edit.addAction(act_undo)

        act_redo = QAction("Redo", self)
        act_redo.setShortcut("Ctrl+Y")
        act_redo.triggered.connect(self.redo)
        m_edit.addAction(act_redo)

        m_edit.addSeparator()
        act_trim = QAction("Auto-Trim Transparent Margins", self)
        act_trim.triggered.connect(self.run_auto_trim)
        m_edit.addAction(act_trim)

        # 3. Image & AI Menu
        m_ai = mbar.addMenu("&Image && AI")
        act_aibg = QAction("Studio AI Background Removal (BRIA RMBG-1.4)", self)
        act_aibg.setShortcut("Ctrl+Shift+B")
        act_aibg.triggered.connect(self.run_ai_bg_removal)
        m_ai.addAction(act_aibg)

        act_borderbg = QAction("Instant Auto-Border Background Removal", self)
        act_borderbg.triggered.connect(self.run_smart_border_bg_removal)
        m_ai.addAction(act_borderbg)

        m_ai.addSeparator()
        act_up2_art = QAction("2× Crisp Vector-Ready Upscale", self)
        act_up2_art.triggered.connect(lambda: self.run_upscale(2, "art"))
        m_ai.addAction(act_up2_art)

        act_up2_photo = QAction("2× HD Photo Super-Resolution", self)
        act_up2_photo.triggered.connect(lambda: self.run_upscale(2, "photo"))
        m_ai.addAction(act_up2_photo)

        act_up4 = QAction("4× Ultra HD Upscale", self)
        act_up4.triggered.connect(lambda: self.run_upscale(4, "art"))
        m_ai.addAction(act_up4)

        # 4. Workspace & Customize Menu
        self.m_workspace = mbar.addMenu("&Workspace && Customize")

        # Workspace Presets
        m_presets = self.m_workspace.addMenu("Workspace Layout Presets")
        for label, preset_id in [
            ("All-in-One Studio (Default)", "default"),
            ("Laser Engraving & SVG Focus", "laser"),
            ("Photo Cutout & Retouch Focus", "cutout"),
            ("Minimal Clean Converter (Hide Docks)", "minimal"),
        ]:
            act = QAction(label, self)
            act.triggered.connect(lambda _, pid=preset_id: self.apply_workspace_preset(pid))
            m_presets.addAction(act)

        self.m_workspace.addSeparator()

        # Dock Panel Visibility Toggles
        self.m_workspace.addAction(self.dock_tools.toggleViewAction())
        self.m_workspace.addAction(self.dock_bg.toggleViewAction())
        self.m_workspace.addAction(self.dock_edit.toggleViewAction())
        self.m_workspace.addAction(self.dock_svg.toggleViewAction())
        self.m_workspace.addAction(self.dock_history.toggleViewAction())

        self.m_workspace.addSeparator()

        # Color Themes Submenu
        m_themes = self.m_workspace.addMenu("Studio Color Theme")
        theme_group = QActionGroup(self)
        self._theme_actions: dict[str, QAction] = {}
        for t_key, palette in THEMES.items():
            act = QAction(palette.name, self, checkable=True)
            if t_key == self._theme_key:
                act.setChecked(True)
            act.triggered.connect(lambda _, tk=t_key: self.apply_theme(tk, None, self._font_size))
            theme_group.addAction(act)
            m_themes.addAction(act)
            self._theme_actions[t_key] = act

        act_custom_accent = QAction("Pick Custom Accent Color...", self)
        act_custom_accent.triggered.connect(self._pick_custom_accent_color)
        self.m_workspace.addAction(act_custom_accent)

        # UI Font Scale Submenu
        m_scale = self.m_workspace.addMenu("UI Density / Text Size")
        scale_group = QActionGroup(self)
        for label, sz in [("Compact (11px)", 11), ("Standard Studio (12px)", 12), ("Large / Comfortable (14px)", 14)]:
            act = QAction(label, self, checkable=True)
            if sz == self._font_size:
                act.setChecked(True)
            act.triggered.connect(lambda _, s=sz: self.apply_theme(self._theme_key, self._custom_accent, s))
            scale_group.addAction(act)
            m_scale.addAction(act)

        self.m_workspace.addSeparator()
        act_save_ws = QAction("Save Current Layout as Default", self)
        act_save_ws.triggered.connect(self._save_workspace_settings)
        self.m_workspace.addAction(act_save_ws)

        act_reset_ws = QAction("Reset Default Studio Layout", self)
        act_reset_ws.triggered.connect(lambda: self.apply_workspace_preset("default"))
        self.m_workspace.addAction(act_reset_ws)

    def _show_customize_menu(self) -> None:
        pos = self.btn_customize.mapToGlobal(self.btn_customize.rect().bottomLeft())
        self.m_workspace.exec(pos)

    def apply_theme(
        self, theme_key: str, custom_accent: str | None = None, font_size: int = 12
    ) -> None:
        self._theme_key = theme_key if theme_key in THEMES else "photoshop_dark"
        self._custom_accent = custom_accent
        self._font_size = font_size

        palette = THEMES[self._theme_key]
        self.setStyleSheet(build_stylesheet(self._theme_key, self._custom_accent, self._font_size))
        self.canvas.set_workspace_bg_color(palette.canvas_pasteboard)

        if hasattr(self, "_theme_actions") and self._theme_key in self._theme_actions:
            self._theme_actions[self._theme_key].setChecked(True)

        self._settings.setValue("ui/theme", self._theme_key)
        self._settings.setValue("ui/custom_accent", self._custom_accent)
        self._settings.setValue("ui/font_size", self._font_size)

    def _pick_custom_accent_color(self) -> None:
        col = QColorDialog.getColor(QColor("#0D99FF"), self, "Choose Custom Studio Accent Color")
        if col.isValid():
            self.apply_theme(self._theme_key, col.name().upper(), self._font_size)
            self.status_label.setText(f"Applied custom accent color {col.name().upper()}.")

    def apply_workspace_preset(self, preset_id: str) -> None:
        if preset_id == "minimal":
            self.dock_tools.setVisible(True)
            self.dock_bg.setVisible(False)
            self.dock_edit.setVisible(False)
            self.dock_svg.setVisible(False)
            self.dock_history.setVisible(False)
            self.status_label.setText("Switched to Minimal Clean Converter workspace.")
            return

        # Ensure docks are docked and visible first
        for d in (self.dock_tools, self.dock_bg, self.dock_edit, self.dock_svg, self.dock_history):
            d.setFloating(False)
            d.setVisible(True)

        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock_tools)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_bg)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_edit)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_svg)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_history)

        self.tabifyDockWidget(self.dock_bg, self.dock_edit)
        self.tabifyDockWidget(self.dock_edit, self.dock_svg)

        if preset_id == "laser":
            self.dock_svg.raise_()
            self.combo_format.setCurrentIndex(0)  # SVG
            self.status_label.setText("Switched to Laser Engraving & SVG Focus workspace.")
        elif preset_id == "cutout":
            self.dock_bg.raise_()
            self._select_tool("cutout")
            self.status_label.setText("Switched to Photo Cutout & Retouch workspace.")
        else:
            self.dock_bg.raise_()
            self.status_label.setText("Restored All-in-One Studio workspace.")

    def _save_workspace_settings(self) -> None:
        self._settings.setValue("ui/geometry", self.saveGeometry())
        self._settings.setValue("ui/windowState", self.saveState())
        self.status_label.setText("Saved workspace layout & theme preferences.")

    def _restore_saved_workspace(self) -> None:
        geom = self._settings.value("ui/geometry")
        state = self._settings.value("ui/windowState")
        if geom is not None:
            self.restoreGeometry(geom)
        if state is not None:
            self.restoreState(state)

    def closeEvent(self, event) -> None:
        self._save_workspace_settings()
        super().closeEvent(event)

    def _setup_shortcuts(self) -> None:
        # Single-key Photoshop tool shortcuts
        for key, _, _, sc, _ in self._tool_defs:
            QShortcut(QKeySequence(sc), self, activated=lambda k=key: self._select_tool(k))
        QShortcut(QKeySequence("V"), self, activated=lambda: self._select_tool("pan"))
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, activated=self.redo)

    # ------------------------------------------------------------------
    # File Import & Export
    # ------------------------------------------------------------------
    def prompt_open_file(self) -> None:
        exts = " ".join(
            f"*{ext}"
            for ext in sorted(
                EXPORT_FORMATS[i][1]
                for i in range(len(EXPORT_FORMATS))
                if EXPORT_FORMATS[i][1] != ".pdf"
            )
            + ["*.jpeg", "*.tif", "*.gif"]
        )
        filter_str = f"Supported Images ({exts});;All Files (*)"
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Image or SVG File to Convert / Edit",
            os.path.expanduser("~"),
            filter_str,
        )
        if path:
            self.load_file(path)

    def load_file(self, path: str) -> None:
        try:
            rgba = load_image_rgba(path)
        except Exception as exc:
            QMessageBox.critical(self, "Failed to Load File", f"Could not open {path}:\n{exc}")
            return

        self._current_file_path = path
        self._original_rgba = rgba.copy()
        self._base_rgba = rgba.copy()
        self._svg_params.manual_paths.clear()
        self._cached_svg_str = None
        self.reset_adjustment_sliders(silent=True)

        # Initialize Photoshop-style History List
        self._history = [(rgba.copy(), f"Open: {os.path.basename(path)}")]
        self._history_index = 0
        self._rebuild_history_widget()

        h, w = rgba.shape[:2]
        fname = os.path.basename(path)
        self.lbl_file_info.setText(f"{fname}  •  {w} × {h} px")
        self.status_label.setText(f"Loaded {fname} ({w} × {h} px)")

        self._refresh_pipeline(reset_view=True)
        self._update_action_states()

    def prompt_export_file(self) -> None:
        if self._display_rgba is None:
            return

        fmt_code = self.combo_format.currentData() or "SVG"
        ext_map = {code: ext for code, ext, _ in EXPORT_FORMATS}
        target_ext = ext_map.get(fmt_code, ".svg")

        if self._current_file_path:
            base_dir = os.path.dirname(self._current_file_path)
            stem = os.path.splitext(os.path.basename(self._current_file_path))[0]
            default_path = os.path.join(base_dir, f"{stem}_converted{target_ext}")
        else:
            default_path = os.path.expanduser(f"~/converted{target_ext}")

        out_path, _ = QFileDialog.getSaveFileName(
            self,
            f"Save Converted {fmt_code} File",
            default_path,
            f"{fmt_code} File (*{target_ext});;All Files (*)",
        )
        if not out_path:
            return
        if not out_path.lower().endswith(target_ext):
            out_path += target_ext

        try:
            self.status_label.setText(f"Exporting {fmt_code} to {os.path.basename(out_path)}...")
            QApplication.processEvents()
            export_converted_file(
                self._display_rgba,
                out_path,
                fmt_code,
                svg_params=self._svg_params,
                quality=self.slider_quality.value(),
                bg_color=self._export_bg_color,
                cached_svg=self._cached_svg_str if fmt_code == "SVG" else None,
            )
            self.status_label.setText(f"Saved successfully: {out_path}")
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", f"Failed to export file:\n{exc}")
            self.status_label.setText("Export failed.")

    # ------------------------------------------------------------------
    # Photoshop-Style Interactive History Management
    # ------------------------------------------------------------------
    def _record_state(self, new_rgba: np.ndarray, label: str) -> None:
        """Record a new state in the history stack after applying an operation."""
        self._base_rgba = new_rgba.copy()
        if self._history_index < len(self._history) - 1:
            self._history = self._history[: self._history_index + 1]
        self._history.append((new_rgba.copy(), label))
        if len(self._history) > 30:
            self._history.pop(0)
        self._history_index = len(self._history) - 1
        self._rebuild_history_widget()
        self._update_action_states()

    def _rebuild_history_widget(self) -> None:
        self.history_list.blockSignals(True)
        self.history_list.clear()
        for idx, (arr, label) in enumerate(self._history):
            h, w = arr.shape[:2]
            item = QListWidgetItem(f"{idx + 1}. {label}  ({w}×{h})")
            self.history_list.addItem(item)
        if 0 <= self._history_index < self.history_list.count():
            self.history_list.setCurrentRow(self._history_index)
        self.history_list.blockSignals(False)

    def _on_history_row_clicked(self, row: int) -> None:
        if 0 <= row < len(self._history) and row != self._history_index:
            self._history_index = row
            arr, label = self._history[row]
            self._base_rgba = arr.copy()
            self.status_label.setText(f"History state: {label}")
            self._refresh_pipeline()
            self._update_action_states()

    def undo(self) -> None:
        if self._history_index > 0:
            self._history_index -= 1
            arr, label = self._history[self._history_index]
            self._base_rgba = arr.copy()
            self._rebuild_history_widget()
            self.status_label.setText(f"Undo → {label}")
            self._refresh_pipeline()
            self._update_action_states()

    def redo(self) -> None:
        if self._history_index < len(self._history) - 1:
            self._history_index += 1
            arr, label = self._history[self._history_index]
            self._base_rgba = arr.copy()
            self._rebuild_history_widget()
            self.status_label.setText(f"Redo → {label}")
            self._refresh_pipeline()
            self._update_action_states()

    def reset_to_original(self) -> None:
        if self._original_rgba is None:
            return
        self._svg_params.manual_paths.clear()
        self.reset_adjustment_sliders(silent=True)
        self._record_state(self._original_rgba.copy(), "Reset to Original")
        self.status_label.setText("Reset image to original import.")
        self._refresh_pipeline(reset_view=True)

    def _update_action_states(self) -> None:
        has_img = self._base_rgba is not None
        busy = self._worker is not None
        can_undo = self._history_index > 0 and not busy
        can_redo = self._history_index < len(self._history) - 1 and not busy

        self.btn_undo.setEnabled(can_undo)
        self.btn_redo.setEnabled(can_redo)
        self.btn_reset.setEnabled(has_img and not busy)
        self.btn_export.setEnabled(has_img and not busy)
        self.btn_export_bottom.setEnabled(has_img and not busy)
        self.btn_smart_border.setEnabled(has_img and not busy)
        self.btn_ai_remove.setEnabled(has_img and not busy)
        self.btn_start_cutout.setEnabled(has_img and not busy)
        has_cutout = len(self.canvas.get_cutout_points()) >= 3
        self.btn_cut_keep.setEnabled(has_img and has_cutout and not busy)
        self.btn_cut_smart.setEnabled(has_img and has_cutout and not busy)
        self.btn_cut_hole.setEnabled(has_img and has_cutout and not busy)
        self.btn_rm_white.setEnabled(has_img and not busy)
        self.btn_rm_black.setEnabled(has_img and not busy)
        self.btn_apply_picked_color.setEnabled(has_img and not busy)
        self.btn_autotrim.setEnabled(has_img and not busy)
        self.btn_up_2x_art.setEnabled(has_img and not busy)
        self.btn_up_2x_photo.setEnabled(has_img and not busy)
        self.btn_up_4x.setEnabled(has_img and not busy)
        self.btn_up_1x.setEnabled(has_img and not busy)
        self.btn_undo_trace.setEnabled(bool(self._svg_params.manual_paths))
        self.btn_clear_trace.setEnabled(bool(self._svg_params.manual_paths))

    def _refresh_pipeline(self, reset_view: bool = False) -> None:
        if self._base_rgba is None:
            self.canvas.set_images(None, None, None, None)
            return

        self._display_rgba = apply_adjustments(self._base_rgba, self._adj)
        self._cached_svg_str = None
        h, w = self._display_rgba.shape[:2]
        if self._current_file_path:
            fname = os.path.basename(self._current_file_path)
            self.lbl_file_info.setText(f"{fname}  •  {w} × {h} px")

        self.canvas.set_images(
            self._original_rgba,
            self._display_rgba,
            self._display_rgba,
            svg_qimg=None,
            reset_view=reset_view,
        )

        if (
            self.btn_view_svg.isChecked()
            or self.chk_trace_overlay.isChecked()
            or (self.btn_view_split.isChecked() and self.combo_format.currentData() == "SVG")
        ):
            self._svg_timer.start()

    def _recompute_svg_preview(self) -> None:
        if self._display_rgba is None:
            return
        try:
            svg_str, stats = generate_svg(self._display_rgba, self._svg_params)
            self._cached_svg_str = svg_str
            self._cached_svg_stats = stats
            h, w = self._display_rgba.shape[:2]
            svg_qimg = render_svg_to_qimage(svg_str, w, h)
            self.canvas.set_svg_preview_image(svg_qimg)

            if self.chk_trace_overlay.isChecked():
                contours = extract_interactive_trace_contours(self._display_rgba, self._svg_params)
            else:
                contours = []
            self.canvas.set_trace_overlay_data(
                self.chk_trace_overlay.isChecked(),
                auto_contours=contours,
                manual_paths=self._svg_params.manual_paths,
            )

            summary = f"SVG Vector: {stats['paths']} paths  •  {stats['nodes']} nodes"
            self.lbl_svg_detail_box.setText(summary)
            self.svg_stats_badge.setText(summary)
        except Exception as exc:
            self.lbl_svg_detail_box.setText(f"SVG Error: {exc}")

    # ------------------------------------------------------------------
    # Studio Background Removal & Cutout Actions
    # ------------------------------------------------------------------
    def run_smart_border_bg_removal(self) -> None:
        if self._display_rgba is None:
            return
        tol = self.slider_tolerance.value()
        feather = self.slider_feather.value()
        result = remove_bg_smart_border(self._display_rgba, tolerance=tol, feather=feather)
        self.reset_adjustment_sliders(silent=True)
        self._record_state(result, "Auto-Border BG Remove")
        self.status_label.setText(f"Auto-removed border background (tolerance {tol}%).")
        self._refresh_pipeline()

    def run_ai_bg_removal(self) -> None:
        if self._display_rgba is None or self._worker is not None:
            return
        self.status_label.setText("Running Studio AI Background Removal (BRIA RMBG-1.4 HD)...")
        self.progress_bar.setVisible(True)

        input_arr = self._display_rgba.copy()
        self._worker = WorkerThread(remove_bg_ai, input_arr)
        self._worker.finishedSuccess.connect(self._on_ai_bg_done)
        self._worker.finishedError.connect(self._on_worker_error)
        self._update_action_states()
        self._worker.start()

    def _on_ai_bg_done(self, result_rgba: np.ndarray) -> None:
        self._worker = None
        self.progress_bar.setVisible(False)
        self.reset_adjustment_sliders(silent=True)
        self._record_state(result_rgba, "Studio AI BG Removal")
        self.status_label.setText("Studio AI Background Removal complete.")
        self._refresh_pipeline()
        self._update_action_states()

    def _on_worker_error(self, err_msg: str) -> None:
        self._worker = None
        self.progress_bar.setVisible(False)
        self._update_action_states()
        QMessageBox.warning(self, "Operation Failed", f"An error occurred:\n{err_msg}")
        self.status_label.setText("Operation failed.")

    def _on_cutout_selected(self, points: list[tuple[float, float]]) -> None:
        self.context_stack.setCurrentIndex(1)
        self._update_action_states()
        self.status_label.setText(
            "Cutout region selected — Click 'Keep Selected', 'Smart AI Object Snap', or 'Punch Hole' in the top bar."
        )

    def _clear_cutout_selection(self) -> None:
        self.canvas.clear_cutout_points()
        self._update_action_states()
        self.status_label.setText("Cleared cutout selection.")

    def execute_cutout(self, mode: str) -> None:
        pts = self.canvas.get_cutout_points()
        if self._display_rgba is None or len(pts) < 3:
            return
        feather = self.slider_feather.value()
        if mode == "smart":
            self.status_label.setText("Running Smart AI Object Cutout inside selection...")
            QApplication.processEvents()
            res = apply_smart_object_cutout(self._display_rgba, pts)
            label = "Smart Object Cutout"
        elif mode == "keep":
            res = apply_cutout_polygon(self._display_rgba, pts, mode="keep", feather=feather)
            label = "Isolate Cutout"
        else:
            res = apply_cutout_polygon(self._display_rgba, pts, mode="remove", feather=feather)
            label = "Punch Hole Cutout"

        self.reset_adjustment_sliders(silent=True)
        self._record_state(res, label)
        self._clear_cutout_selection()
        self.status_label.setText(f"Applied {label}.")
        self._refresh_pipeline()

    def run_color_bg_removal(
        self, target_rgb: tuple[int, int, int], seed_pt: tuple[int, int] | None
    ) -> None:
        if self._display_rgba is None:
            return
        tol = self.slider_tolerance.value()
        feather = self.slider_feather.value()
        contiguous = self.chk_contiguous.isChecked()

        result = remove_bg_color(
            self._display_rgba,
            target_rgb=target_rgb,
            tolerance=tol,
            feather=feather,
            contiguous_only=contiguous,
            seed_point=seed_pt,
        )
        self.reset_adjustment_sliders(silent=True)
        hex_col = "#{:02X}{:02X}{:02X}".format(*target_rgb)
        self._record_state(result, f"Remove Color {hex_col}")
        self.status_label.setText(f"Removed background color {hex_col} (tolerance {tol}%).")
        self._refresh_pipeline()

    def _on_canvas_color_picked(
        self, rgb: tuple[int, int, int], pt: tuple[int, int]
    ) -> None:
        self._picked_bg_color = rgb
        self._picked_seed_pt = pt
        hex_col = "#{:02X}{:02X}{:02X}".format(*rgb)
        lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        text_col = "#0F172A" if lum > 140 else "#F8FAFC"
        self.lbl_color_swatch.setText(f"  {hex_col}  ")
        self.lbl_color_swatch.setStyleSheet(
            f"background-color: {hex_col}; color: {text_col}; border-radius: 4px; font-weight: 700; padding: 4px;"
        )
        self.run_color_bg_removal(rgb, pt)

    def run_auto_trim(self) -> None:
        if self._display_rgba is None:
            return
        trimmed = auto_trim_transparent(self._display_rgba, padding=6)
        self.reset_adjustment_sliders(silent=True)
        self._record_state(trimmed, "Auto-Trim Borders")
        self.status_label.setText("Trimmed transparent margins.")
        self._refresh_pipeline(reset_view=True)

    # ------------------------------------------------------------------
    # Resolution Upgrading / Super-Resolution
    # ------------------------------------------------------------------
    def run_upscale(self, scale: int, mode: str) -> None:
        if self._display_rgba is None or self._worker is not None:
            return
        self.status_label.setText(f"Upgrading resolution ({scale}× {mode.upper()} enhancement)...")
        self.progress_bar.setVisible(True)

        input_arr = self._display_rgba.copy()
        self._worker = WorkerThread(upscale_and_enhance, input_arr, scale, mode)
        self._worker.finishedSuccess.connect(self._on_upscale_done)
        self._worker.finishedError.connect(self._on_worker_error)
        self._update_action_states()
        self._worker.start()

    def _on_upscale_done(self, result_rgba: np.ndarray) -> None:
        self._worker = None
        self.progress_bar.setVisible(False)
        self.reset_adjustment_sliders(silent=True)
        nh, nw = result_rgba.shape[:2]
        self._record_state(result_rgba, f"Upscale ({nw}×{nh})")
        self.status_label.setText(f"Resolution upgraded to {nw} × {nh} px.")
        self._refresh_pipeline(reset_view=True)
        self._update_action_states()

    # ------------------------------------------------------------------
    # Interactive Tracing Actions
    # ------------------------------------------------------------------
    def _sync_trace_overlay_toggle(self, checked: bool) -> None:
        if self.chk_trace_overlay.isChecked() != checked:
            self.chk_trace_overlay.setChecked(checked)

    def _on_trace_overlay_toggled(self, checked: bool) -> None:
        if self.chk_top_overlay.isChecked() != checked:
            self.chk_top_overlay.blockSignals(True)
            self.chk_top_overlay.setChecked(checked)
            self.chk_top_overlay.blockSignals(False)
        if checked:
            self._recompute_svg_preview()
        else:
            self.canvas.set_trace_overlay_data(
                False, auto_contours=[], manual_paths=self._svg_params.manual_paths
            )

    def _on_manual_trace_added(self, pts: list[tuple[float, float]], closed: bool) -> None:
        self._svg_params.manual_paths.append((pts, closed))
        self._update_action_states()
        self.canvas.set_trace_overlay_data(
            self.chk_trace_overlay.isChecked(), manual_paths=self._svg_params.manual_paths
        )
        self._svg_timer.start()
        self.status_label.setText(
            f"Added traced vector path ({len(pts)} nodes). Total manual paths: {len(self._svg_params.manual_paths)}."
        )

    def _on_magic_trace_clicked(self, seed_pt: tuple[int, int]) -> None:
        if self._display_rgba is None:
            return
        tol = self.slider_tolerance.value()
        pts = magic_wand_trace_region(self._display_rgba, seed_pt, tolerance=tol)
        if len(pts) >= 3:
            self._svg_params.manual_paths.append((pts, True))
            self._update_action_states()
            self.canvas.set_trace_overlay_data(
                self.chk_trace_overlay.isChecked(), manual_paths=self._svg_params.manual_paths
            )
            self._svg_timer.start()
            self.status_label.setText(f"Magic Trace outlined shape ({len(pts)} vector nodes).")
        else:
            self.status_label.setText("Could not find a distinct contour at that point.")

    def _undo_last_manual_trace(self) -> None:
        if self._svg_params.manual_paths:
            self._svg_params.manual_paths.pop()
            self._update_action_states()
            self.canvas.set_trace_overlay_data(
                self.chk_trace_overlay.isChecked(), manual_paths=self._svg_params.manual_paths
            )
            self._svg_timer.start()
            self.status_label.setText("Removed last manual traced vector path.")

    def _clear_manual_traces(self) -> None:
        self._svg_params.manual_paths.clear()
        self._update_action_states()
        self.canvas.set_trace_overlay_data(
            self.chk_trace_overlay.isChecked(), manual_paths=self._svg_params.manual_paths
        )
        self._svg_timer.start()
        self.status_label.setText("Cleared all manual traced paths.")

    # ------------------------------------------------------------------
    # Editor & Adjustments Actions
    # ------------------------------------------------------------------
    def _on_adjustments_changed(self) -> None:
        self._adj.bw_mode = self.chk_bw_mode.isChecked()
        self._adj.threshold = self.slider_bw_thresh.value()
        self._adj.adaptive_threshold = self.chk_adaptive.isChecked()
        self._adj.transparent_white_in_bw = self.chk_bw_trans.isChecked()
        self._adj.brightness = self.slider_bright.value()
        self._adj.contrast = self.slider_contrast.value()
        self._adj.despeckle = self.slider_despeckle.value()
        self._adj.blur = self.slider_blur.value()
        self._adj.invert = self.chk_invert.isChecked()

        self.lbl_bw_thresh.setText(str(self._adj.threshold))
        self.lbl_bright.setText(str(self._adj.brightness))
        self.lbl_contrast.setText(str(self._adj.contrast))
        self.lbl_despeckle.setText(str(self._adj.despeckle))
        self.lbl_blur.setText(str(self._adj.blur))

        self._refresh_pipeline()

    def reset_adjustment_sliders(self, silent: bool = False) -> None:
        widgets = [
            self.chk_bw_mode,
            self.slider_bw_thresh,
            self.chk_adaptive,
            self.chk_bw_trans,
            self.slider_bright,
            self.slider_contrast,
            self.slider_despeckle,
            self.slider_blur,
            self.chk_invert,
        ]
        for w in widgets:
            w.blockSignals(True)

        self.chk_bw_mode.setChecked(False)
        self.slider_bw_thresh.setValue(140)
        self.chk_adaptive.setChecked(False)
        self.chk_bw_trans.setChecked(False)
        self.slider_bright.setValue(0)
        self.slider_contrast.setValue(0)
        self.slider_despeckle.setValue(0)
        self.slider_blur.setValue(0)
        self.chk_invert.setChecked(False)

        for w in widgets:
            w.blockSignals(False)

        self._adj = AdjustmentParams()
        self.lbl_bw_thresh.setText("140")
        self.lbl_bright.setText("0")
        self.lbl_contrast.setText("0")
        self.lbl_despeckle.setText("0")
        self.lbl_blur.setText("0")

        if not silent:
            self._refresh_pipeline()

    def bake_adjustments(self) -> None:
        if self._display_rgba is None or self._adj.is_identity():
            return
        committed = self._display_rgba.copy()
        self.reset_adjustment_sliders(silent=True)
        self._record_state(committed, "Commit Adjustments")
        self.status_label.setText("Committed adjustments to image layer.")
        self._refresh_pipeline()

    def _on_canvas_stroke_committed(self, updated_rgba: np.ndarray, desc: str) -> None:
        self.reset_adjustment_sliders(silent=True)
        self._record_state(updated_rgba, desc)
        self.status_label.setText(f"Applied {desc}.")
        self._refresh_pipeline()

    def transform_image(self, op: str) -> None:
        if self._display_rgba is None:
            return
        arr = self._display_rgba.copy()
        if op == "rot_ccw":
            arr = np.rot90(arr, k=1)
        elif op == "rot_cw":
            arr = np.rot90(arr, k=3)
        elif op == "flip_h":
            arr = np.fliplr(arr)
        elif op == "flip_v":
            arr = np.flipud(arr)
        self.reset_adjustment_sliders(silent=True)
        self._record_state(np.ascontiguousarray(arr), f"Transform ({op})")
        self._refresh_pipeline(reset_view=True)

    def _on_crop_rect_changed(self, rect: tuple[int, int, int, int]) -> None:
        self.context_stack.setCurrentIndex(5)
        x0, y0, x1, y1 = rect
        self.status_label.setText(
            f"Crop area selected: {x1 - x0} × {y1 - y0} px — Click 'Apply Crop' in the top bar."
        )

    def _apply_crop(self) -> None:
        rect = self.canvas.get_crop_rect()
        if rect is None or self._display_rgba is None:
            return
        x0, y0, x1, y1 = rect
        cropped = self._display_rgba[y0:y1, x0:x1].copy()
        self.reset_adjustment_sliders(silent=True)
        self._record_state(cropped, f"Crop ({x1 - x0}×{y1 - y0})")
        self.canvas.clear_crop_rect()
        self._select_tool("pan")
        self.status_label.setText(f"Cropped image to {x1 - x0} × {y1 - y0} px.")
        self._refresh_pipeline(reset_view=True)

    # ------------------------------------------------------------------
    # Tool & Preview Mode Selection
    # ------------------------------------------------------------------
    def _select_tool(self, tool_key: str) -> None:
        for k, btn in self._tool_buttons.items():
            btn.setChecked(k == tool_key)

        for key, _, title, _, page_idx in self._tool_defs:
            if key == tool_key:
                self.lbl_active_tool.setText(f"┃  {title.split('—')[0].strip()}")
                self.context_stack.setCurrentIndex(page_idx)
                break

        self.canvas.set_tool(tool_key)

    def _on_brush_size_changed(self, size: int) -> None:
        self.lbl_brush.setText(f"Size: {size}px")
        self.canvas.set_brush_size(size)

    def _on_zoom_changed(self, zoom: float) -> None:
        self.lbl_zoom.setText(f"{int(round(zoom * 100))}%")

    def _on_cursor_info_changed(
        self, x: int, y: int, rgba: tuple[int, int, int, int]
    ) -> None:
        r, g, b, a = rgba
        self.lbl_cursor_info.setText(f"X: {x:4d}  Y: {y:4d}   RGB: ({r:3d},{g:3d},{b:3d})  A: {a:3d}")

    def _set_preview_mode(self, mode: str) -> None:
        self.btn_view_edited.setChecked(mode == "edited")
        self.btn_view_svg.setChecked(mode == "svg")
        self.btn_view_split.setChecked(mode == "split")
        self.canvas.set_view_mode(mode)
        if mode in ("svg", "split"):
            self._recompute_svg_preview()

    # ------------------------------------------------------------------
    # SVG & Format Settings
    # ------------------------------------------------------------------
    def _on_format_changed(self) -> None:
        fmt = self.combo_format.currentData()
        if fmt == "SVG" and self._display_rgba is not None:
            self._svg_timer.start()

    def _on_svg_params_changed(self) -> None:
        self._svg_params.trace_mode = self.combo_trace_mode.currentData() or "silhouette"
        self._svg_params.threshold = self.slider_svg_thresh.value()
        self._svg_params.turdsize = self.slider_svg_speckle.value()
        self._svg_params.smoothness = self.slider_svg_smooth.value() / 100.0
        self._svg_params.stroke_width = self.slider_svg_stroke.value() / 10.0
        self._svg_params.invert_trace = self.chk_svg_invert.isChecked()

        self.lbl_svg_thresh.setText(str(self._svg_params.threshold))
        self.lbl_svg_speckle.setText(f"{self._svg_params.turdsize} px")
        self.lbl_svg_smooth.setText(f"{self._svg_params.smoothness:.2f}")
        self.lbl_svg_stroke.setText(f"{self._svg_params.stroke_width:.1f} px")

        if (
            not self.btn_view_svg.isChecked()
            and not self.btn_view_split.isChecked()
            and not self.chk_trace_overlay.isChecked()
        ):
            self.btn_view_svg.setChecked(True)
            self.canvas.set_view_mode("svg")
        self._svg_timer.start()

    def _choose_export_bg_color(self) -> None:
        initial = QColor(*self._export_bg_color)
        col = QColorDialog.getColor(initial, self, "Select Background Fill Color for JPG/BMP")
        if col.isValid():
            self._export_bg_color = (col.red(), col.green(), col.blue())
            hex_str = col.name().upper()
            self.btn_pick_export_bg.setText(hex_str)
