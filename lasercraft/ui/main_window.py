"""LaserCraft Studio — Modern Customizable Creative Studio Main Window."""

from __future__ import annotations

import base64
import os
from dataclasses import replace
from typing import Callable

from PyQt6.QtCore import QByteArray, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStatusBar,
    QTabBar,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lasercraft import APP_NAME, ORG_NAME, PROJECT_EXTENSION, __version__
from lasercraft.core.controller import DocumentController
from lasercraft.core.document import Document, RasterLayer, VectorLayer
from lasercraft.core.project import clear_autosave, list_recovery_files, load_project, save_project, write_autosave
from lasercraft.core.tasks import TaskManager
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS, load_image
from lasercraft.ui import animations, icons, preferences, theme
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.dialogs import (
    ExportDialog,
    NewDocumentDialog,
    ResizeDialog,
    RotateStraightenDialog,
)
from lasercraft.ui.panels.adjustments_panel import AdjustmentsPanel
from lasercraft.ui.panels.batch_panel import BatchWorkspace
from lasercraft.ui.panels.cutout_panel import CutoutPanel
from lasercraft.ui.panels.enhance_panel import EnhancePanel
from lasercraft.ui.panels.history_panel import HistoryPanel
from lasercraft.ui.panels.laser_panel import LaserPanel
from lasercraft.ui.panels.layers_panel import LayersPanel
from lasercraft.ui.panels.properties_panel import PropertiesPanel
from lasercraft.ui.panels.trace_panel import TracePanel
from lasercraft.ui.preferences_dialog import StudioPreferencesDialog
from lasercraft.ui.theme_studio import ThemeStudioDialog
from lasercraft.ui.toolbar_editor import ToolbarEditorDialog
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.tools.raster_tools import (
    BrushSelectTool,
    BrushTool,
    CropTool,
    EllipseSelectTool,
    EraserTool,
    EyedropperTool,
    HandTool,
    LassoSelectTool,
    MagicWandTool,
    MoveLayerTool,
    ObjectSelectTool,
    PolygonSelectTool,
    RectSelectTool,
    ZoomTool,
)
from lasercraft.ui.tools.vector_tools import (
    EllipseTool,
    FreehandTool,
    LineTool,
    NodeEditTool,
    PenTool,
    PolygonTool,
    RectTool,
    StarTool,
    TextTool,
    VectorSelectTool,
)
from lasercraft.ui.widgets.common import button, tool_button


class LaserCraftWindow(QMainWindow):
    """Main studio window with customizable themes, animations, workspaces, docks & toolbar."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1520, 930)
        self.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
        )

        self.settings = QSettings(ORG_NAME, "Studio2")
        self.prefs_mgr = preferences.manager()
        self.theme_mgr = theme.manager()

        p = self.prefs_mgr.prefs
        self._theme_key: str = p.theme_key
        self._font_px: int = p.font_size
        self._grid_spacing: int = p.grid_spacing

        self.tasks = TaskManager(self)
        self.controllers: list[DocumentController] = []
        self._active_idx: int = -1
        self._tools: dict[str, CanvasTool] = {}
        self._tool_catalog: dict[str, dict[str, str]] = {}
        self._tool_actions: dict[str, QAction] = {}
        self._tool_shortcuts: list[QShortcut] = []
        self._workspace_id: str = "design"
        self._default_dock_state: QByteArray | None = None

        self._build_ui()
        self._build_tools()
        self._build_docks()
        self._default_dock_state = self.saveState()
        self._build_menus()
        self._build_status_bar()
        self._bind_tasks()

        self.toasts = animations.ToastManager(self)

        # Apply full saved visual preferences without transition on startup
        self._apply_all_preferences(animate_theme=False)
        self._restore_layout()
        self.switch_workspace("design")

        # Periodic autosave
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(max(15, p.autosave_interval_sec) * 1000)
        self._autosave_timer.timeout.connect(self._run_autosave)
        self._autosave_timer.start()

        if p.crash_recovery_prompt:
            QTimer.singleShot(200, self._check_recovery)
        if p.check_updates_on_startup and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QTimer.singleShot(3000, lambda: self.check_updates(silent=True))

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Compact Modern Studio Header Bar ---
        ws_bar = QWidget()
        ws_bar.setObjectName("WorkspaceBar")
        ws_bar.setFixedHeight(48)
        ws_lay = QHBoxLayout(ws_bar)
        ws_lay.setContentsMargins(12, 0, 12, 0)
        ws_lay.setSpacing(10)

        # Brand Emblem & Wordmark
        brand_row = QHBoxLayout()
        brand_row.setSpacing(7)
        self.lbl_brand_icon = QLabel()
        self.lbl_brand_icon.setFixedSize(22, 22)
        brand_row.addWidget(self.lbl_brand_icon)
        lbl_title = QLabel("LaserCraft")
        lbl_title.setObjectName("BrandTitle")
        brand_row.addWidget(lbl_title)
        lbl_ver = QLabel(f"v{__version__}")
        lbl_ver.setObjectName("BrandVersion")
        brand_row.addWidget(lbl_ver)
        ws_lay.addLayout(brand_row)

        # Subtle vertical divider
        div1 = QFrame()
        div1.setFrameShape(QFrame.Shape.VLine)
        div1.setFixedHeight(20)
        div1.setObjectName("Separator")
        ws_lay.addWidget(div1)

        # Animated Workspace Navigation Bar (escape '&' as '&&' for Qt QToolButton)
        self.ws_nav = animations.AnimatedWorkspaceNav(
            [
                ("design", "Design && Vector", "ws_design"),
                ("cutout", "Cutout && BG", "ws_cutout"),
                ("enhance", "Enhance && AI", "ws_enhance"),
                ("laser", "Trace && Laser", "ws_laser"),
                ("batch", "Batch", "ws_batch"),
            ]
        )
        self.ws_nav.workspaceSelected.connect(self.switch_workspace)
        self._ws_buttons = self.ws_nav.buttons()
        ws_lay.addWidget(self.ws_nav)

        ws_lay.addStretch(1)

        # Layout Preset quick menu button
        self.btn_layout = QPushButton("Layout")
        self.btn_layout.setObjectName("Tertiary")
        self.btn_layout.setIcon(icons.icon("layout"))
        self.btn_layout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_layout.setToolTip("Switch or save workspace panel layouts")
        self.btn_layout.clicked.connect(self._show_layout_menu)
        ws_lay.addWidget(self.btn_layout)

        # Quick Theme Pill (swatch + active name + Theme Studio menu)
        self.btn_theme_pill = QPushButton("Midnight Studio")
        self.btn_theme_pill.setObjectName("ThemePill")
        self.btn_theme_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_pill.setToolTip("Quick-switch theme or open Theme Studio (Ctrl+Shift+T)")
        self.btn_theme_pill.clicked.connect(self._show_theme_quick_menu)
        ws_lay.addWidget(self.btn_theme_pill)

        # Quick Customize Toolbar & Preferences icon buttons
        btn_tb = tool_button("toolbar", "Customize Toolbar", self.open_toolbar_editor, size=17)
        ws_lay.addWidget(btn_tb)
        btn_prefs = tool_button("settings", "Preferences (Ctrl+,)", self.preferences_dialog, size=17)
        ws_lay.addWidget(btn_prefs)

        # Primary Header CTAs
        btn_open = button("Open", "open", self.open_file_dialog, tooltip="Open Image, SVG, or Project (Ctrl+O)")
        ws_lay.addWidget(btn_open)

        btn_export = button("Export", "export", self.export_dialog, primary=True, tooltip="Export Artwork (Ctrl+E)")
        ws_lay.addWidget(btn_export)
        root.addWidget(ws_bar)

        # --- Main Animated Stack: Index 0 = Studio Editor; Index 1 = Batch Workspace ---
        self.main_stack = animations.AnimatedStackedWidget()

        editor_page = QWidget()
        ed_lay = QVBoxLayout(editor_page)
        ed_lay.setContentsMargins(0, 0, 0, 0)
        ed_lay.setSpacing(0)

        # Integrated Document Tab Strip (+ inline New Document button)
        tab_strip = QWidget()
        tab_strip.setObjectName("DocTabStrip")
        ts_lay = QHBoxLayout(tab_strip)
        ts_lay.setContentsMargins(8, 0, 8, 0)
        ts_lay.setSpacing(4)

        self.doc_tabs = QTabBar()
        self.doc_tabs.setObjectName("DocTabs")
        self.doc_tabs.setTabsClosable(True)
        self.doc_tabs.setMovable(True)
        self.doc_tabs.setExpanding(False)
        self.doc_tabs.currentChanged.connect(self._on_doc_tab_changed)
        self.doc_tabs.tabCloseRequested.connect(self.close_document)
        ts_lay.addWidget(self.doc_tabs)

        btn_new_tab = tool_button("plus", "New Document (Ctrl+N)", self.new_document_dialog, size=15)
        ts_lay.addWidget(btn_new_tab)
        ts_lay.addStretch(1)
        ed_lay.addWidget(tab_strip)

        # Contextual Tool Options Bar
        self.options_bar = QToolBar("Tool Options")
        self.options_bar.setObjectName("OptionsBar")
        self.options_bar.setMovable(False)
        self.options_bar.setFixedHeight(40)
        self.lbl_tool_name = QLabel("Select")
        self.lbl_tool_name.setObjectName("ToolNameBadge")
        self.options_bar.addWidget(self.lbl_tool_name)
        self.options_bar.addSeparator()
        self.options_host = QWidget()
        self.options_host_layout = QHBoxLayout(self.options_host)
        self.options_host_layout.setContentsMargins(4, 0, 4, 0)
        self.options_host_layout.setSpacing(8)
        self.options_bar.addWidget(self.options_host)
        ed_lay.addWidget(self.options_bar)

        # Central Interactive Canvas
        self.canvas = StudioCanvas()
        self.canvas.grid_spacing = self._grid_spacing
        self.canvas.fileDropped.connect(self.open_path)
        self.canvas.emptyClicked.connect(self.open_file_dialog)
        self.canvas.newDocumentRequested.connect(self.new_document_dialog)
        self.canvas.themeStudioRequested.connect(self.open_theme_studio)
        self.canvas.recentFileClicked.connect(self.open_path)
        self.canvas.zoomChanged.connect(self._on_zoom_changed)
        self.canvas.cursorMoved.connect(self._on_cursor_moved)
        ed_lay.addWidget(self.canvas, 1)

        self.main_stack.addWidget(editor_page)
        self.batch_workspace = BatchWorkspace(self.tasks)
        self.main_stack.addWidget(self.batch_workspace)
        root.addWidget(self.main_stack, 1)

    def _build_tools(self) -> None:
        self.tools_bar = QToolBar("Tools")
        self.tools_bar.setObjectName("ToolsBar")
        self.tools_bar.setMovable(False)
        self.tools_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tools_bar.customContextMenuRequested.connect(self._show_toolbar_context_menu)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.tools_bar)

        tool_classes = [
            VectorSelectTool, NodeEditTool, HandTool, ZoomTool,
            MoveLayerTool, RectSelectTool, EllipseSelectTool, LassoSelectTool, PolygonSelectTool,
            MagicWandTool, ObjectSelectTool, BrushSelectTool,
            BrushTool, EraserTool, CropTool, EyedropperTool,
            PenTool, FreehandTool, LineTool, RectTool, EllipseTool, PolygonTool, StarTool, TextTool,
        ]
        self._tool_act_group = QActionGroup(self)
        self._tool_act_group.setExclusive(True)

        for cls in tool_classes:
            tool = cls(self.canvas)
            tool.statusMessage.connect(lambda m: self.status_msg.setText(m))
            self._tools[tool.id] = tool
            self._tool_catalog[tool.id] = {
                "name": tool.name,
                "icon": tool.icon_name,
                "shortcut": tool.shortcut,
                "group": tool.group,
                "tooltip": tool.tooltip or tool.name,
            }
            act = QAction(icons.icon(tool.icon_name), tool.name, self)
            act.setCheckable(True)
            sc_hint = f" ({tool.shortcut})" if tool.shortcut else ""
            act.setToolTip(f"{tool.tooltip or tool.name}{sc_hint}")
            act.triggered.connect(lambda _=False, tid=tool.id: self.select_tool(tid))
            self._tool_act_group.addAction(act)
            self._tool_actions[tool.id] = act
            if tool.shortcut:
                sc = QShortcut(QKeySequence(tool.shortcut), self.canvas, activated=lambda tid=tool.id: self.select_tool(tid))
                self._tool_shortcuts.append(sc)

        self._rebuild_toolbar()
        self.select_tool("vec_select")

    def _rebuild_toolbar(
        self,
        items: list[str] | None = None,
        display_mode: str | None = None,
        icon_size: int | None = None,
        button_size: int | None = None,
    ) -> None:
        """Populate the left toolbar dynamically from user preferences or live editor state."""
        p = self.prefs_mgr.prefs
        tokens = items if items is not None else p.toolbar_items
        mode = display_mode if display_mode is not None else p.toolbar_display_mode
        ic_sz = icon_size if icon_size is not None else p.toolbar_icon_size
        btn_sz = button_size if button_size is not None else p.toolbar_button_size

        self.tools_bar.clear()
        self.tools_bar.setIconSize(QSize(ic_sz, ic_sz))
        if mode == "icons_and_labels":
            self.tools_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            self.tools_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        for tok in tokens:
            if tok == "---":
                self.tools_bar.addSeparator()
            elif tok.startswith("@"):
                lbl = QLabel(tok[1:].upper())
                lbl.setObjectName("SectionTitle")
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tools_bar.addWidget(lbl)
            elif tok in self._tool_actions:
                act = self._tool_actions[tok]
                self.tools_bar.addAction(act)
                w = self.tools_bar.widgetForAction(act)
                if w is not None:
                    w.setCursor(Qt.CursorShape.PointingHandCursor)
                    if mode == "icons_only":
                        w.setFixedSize(btn_sz, btn_sz)
                    else:
                        w.setMinimumHeight(btn_sz)
                        w.setMaximumWidth(150)

    def _show_toolbar_context_menu(self, pos) -> None:
        menu = QMenu(self)
        menu.addAction(icons.icon("toolbar"), "Customize Toolbar...", self.open_toolbar_editor)
        a_io = menu.addAction("Icons Only")
        a_io.setCheckable(True)
        a_io.setChecked(self.prefs_mgr.prefs.toolbar_display_mode == "icons_only")
        a_io.triggered.connect(lambda: self._set_toolbar_mode("icons_only"))
        a_il = menu.addAction("Icons & Labels")
        a_il.setCheckable(True)
        a_il.setChecked(self.prefs_mgr.prefs.toolbar_display_mode == "icons_and_labels")
        a_il.triggered.connect(lambda: self._set_toolbar_mode("icons_and_labels"))
        menu.exec(self.tools_bar.mapToGlobal(pos))

    def _set_toolbar_mode(self, mode: str) -> None:
        self.prefs_mgr.prefs.toolbar_display_mode = mode
        self.prefs_mgr.save(emit=False)
        self._rebuild_toolbar()

    def _build_docks(self) -> None:
        from PyQt6.QtWidgets import QTabWidget

        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)

        def _dock(title: str, obj_name: str, widget: QWidget) -> QDockWidget:
            d = QDockWidget(title, self)
            d.setObjectName(obj_name)
            d.setWidget(widget)
            d.setMinimumWidth(318)
            return d

        self.properties_panel = PropertiesPanel(self.canvas)
        self.adjustments_panel = AdjustmentsPanel()
        self.cutout_panel = CutoutPanel(self.canvas, self.tasks)
        self.enhance_panel = EnhancePanel(self.tasks)
        self.trace_panel = TracePanel(self.canvas, self.tasks)
        self.laser_panel = LaserPanel(self.canvas)
        self.layers_panel = LayersPanel()
        self.history_panel = HistoryPanel()

        self.dock_props = _dock("Props", "DockProperties", self.properties_panel)
        self.dock_adj = _dock("Adjust", "DockAdjustments", self.adjustments_panel)
        self.dock_cutout = _dock("Cutout", "DockCutout", self.cutout_panel)
        self.dock_enhance = _dock("AI", "DockEnhance", self.enhance_panel)
        self.dock_trace = _dock("Trace", "DockTrace", self.trace_panel)
        self.dock_laser = _dock("Laser", "DockLaser", self.laser_panel)
        self.dock_layers = _dock("Layers", "DockLayers", self.layers_panel)
        self.dock_history = _dock("History", "DockHistory", self.history_panel)

        self._all_docks: dict[str, QDockWidget] = {
            d.objectName(): d
            for d in (
                self.dock_props,
                self.dock_adj,
                self.dock_cutout,
                self.dock_enhance,
                self.dock_trace,
                self.dock_laser,
                self.dock_layers,
                self.dock_history,
            )
        }
        self._arrange_default_docks()

    def _arrange_default_docks(self) -> None:
        top_docks = (self.dock_props, self.dock_adj, self.dock_cutout, self.dock_enhance, self.dock_trace, self.dock_laser)
        bot_docks = (self.dock_layers, self.dock_history)
        for d in top_docks + bot_docks:
            d.setFloating(False)
            d.setVisible(True)
        # Split top inspector area from bottom Layers/History BEFORE tabifying
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_props)
        self.splitDockWidget(self.dock_props, self.dock_layers, Qt.Orientation.Vertical)
        for prev, nxt in zip(top_docks, top_docks[1:]):
            self.tabifyDockWidget(prev, nxt)
        self.tabifyDockWidget(self.dock_layers, self.dock_history)
        self.dock_props.raise_()
        self.dock_layers.raise_()
        self.resizeDocks([self.dock_props], [344], Qt.Orientation.Horizontal)
        self.resizeDocks([self.dock_props, self.dock_layers], [500, 300], Qt.Orientation.Vertical)

    def _build_menus(self) -> None:
        mb = self.menuBar()

        # File
        m_file = mb.addMenu("&File")
        self._act(m_file, "New Document...", "Ctrl+N", "new", self.new_document_dialog)
        self._act(m_file, "Open Image / SVG / Project...", "Ctrl+O", "open", self.open_file_dialog)
        self._act(m_file, "Import Image as Layer...", "Ctrl+Shift+I", "import", self.import_image_as_layer)
        m_file.addSeparator()
        self._act(m_file, "Save Project (.lcproj)", "Ctrl+S", "save", self.save_current_project)
        self._act(m_file, "Save Project As...", "Ctrl+Shift+S", "save", self.save_project_as)
        self._act(m_file, "Export / Convert...", "Ctrl+E", "export", self.export_dialog)
        m_file.addSeparator()
        self._act(m_file, "Close Tab", "Ctrl+W", "close", lambda: self.close_document(self._active_idx))
        self._act(m_file, "Quit", "Ctrl+Q", None, self.close)

        # Edit
        m_edit = mb.addMenu("&Edit")
        self._act(m_edit, "Undo", "Ctrl+Z", "undo", lambda: self.active_controller.undo() if self.active_controller else None)
        self._act(m_edit, "Redo", "Ctrl+Y", "redo", lambda: self.active_controller.redo() if self.active_controller else None)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, activated=lambda: self.active_controller.redo() if self.active_controller else None)
        m_edit.addSeparator()
        self._act(m_edit, "Theme Studio...", "Ctrl+Shift+T", "palette", self.open_theme_studio)
        self._act(m_edit, "Customize Toolbar...", None, "toolbar", self.open_toolbar_editor)
        self._act(m_edit, "Preferences...", "Ctrl+,", "settings", self.preferences_dialog)

        # Image
        m_img = mb.addMenu("&Image")
        self._act(m_img, "Resize Image...", None, "resize", self.resize_image_dialog)
        self._act(m_img, "Canvas Size...", None, "canvas_size", self.resize_canvas_dialog)
        self._act(m_img, "Auto-Trim Transparent Borders", None, "crop", self.auto_trim_active)
        m_img.addSeparator()
        self._act(m_img, "Rotate 90° CW", None, "rotate_cw", lambda: self._transform_raster("rot_cw"))
        self._act(m_img, "Rotate 90° CCW", None, "rotate_ccw", lambda: self._transform_raster("rot_ccw"))
        self._act(m_img, "Rotate / Straighten...", None, "straighten", self.rotate_straighten_dialog)
        self._act(m_img, "Flip Horizontal", None, "flip_h", lambda: self._transform_raster("flip_h"))
        self._act(m_img, "Flip Vertical", None, "flip_v", lambda: self._transform_raster("flip_v"))

        # Select
        m_sel = mb.addMenu("&Select")
        self._act(m_sel, "Select All", "Ctrl+A", "select_all", self._select_all)
        self._act(m_sel, "Deselect", "Ctrl+D", "deselect", self._deselect)
        self._act(m_sel, "Invert Selection", "Ctrl+Shift+V", "selection_invert", lambda: self.cutout_panel._mod_sel("invert"))
        self._act(m_sel, "Select Subject (AI)", None, "subject", self.cutout_panel._select_subject)

        # View
        m_view = mb.addMenu("&View")
        self._act(m_view, "Zoom In", "Ctrl+=", "zoom_in", lambda: self.canvas.set_zoom(self.canvas.zoom * 1.25, animate=True))
        self._act(m_view, "Zoom Out", "Ctrl+-", "zoom_out", lambda: self.canvas.set_zoom(self.canvas.zoom / 1.25, animate=True))
        self._act(m_view, "Fit to Screen", "Ctrl+0", "fit", lambda: self.canvas.fit_to_screen(animate=True))
        self._act(m_view, "Actual Size (100%)", "Ctrl+1", "actual_size", lambda: self.canvas.set_zoom(1.0, animate=True))
        self._act(m_view, "Fit Selection", "Ctrl+2", "fit", self.canvas.fit_selection)
        m_view.addSeparator()
        self._toggle_act(m_view, "Show Rulers", "Ctrl+R", self.canvas.show_rulers, lambda v: self._set_canvas_flag("show_rulers", v))
        self._toggle_act(m_view, "Show Grid", "Ctrl+'", self.canvas.show_grid, lambda v: self._set_canvas_flag("show_grid", v))
        self._toggle_act(m_view, "Show Guides", "Ctrl+;", self.canvas.show_guides, lambda v: self._set_canvas_flag("show_guides", v))
        self._toggle_act(m_view, "Snap to Grid", None, self.canvas.snap_to_grid, lambda v: self._set_canvas_flag("snap_to_grid", v))
        self._toggle_act(m_view, "Snap to Objects", None, self.canvas.snap_to_objects, lambda v: self._set_canvas_flag("snap_to_objects", v))

        # Workspace & Themes
        m_ws = mb.addMenu("&Workspace")
        m_presets = m_ws.addMenu(icons.icon("layout"), "Layout Presets")
        for key, cfg in preferences.WORKSPACE_PRESETS.items():
            self._act(m_presets, cfg["name"], None, "layout", lambda k=key: self.apply_workspace_preset(k))
        m_presets.addSeparator()
        self._act(m_presets, "Save Current Layout...", None, "save", self._prompt_save_workspace)
        self._act(m_presets, "Restore Default Layout", None, "reset", self.restore_default_layout)

        m_panels = m_ws.addMenu(icons.icon("sidebar_right"), "Panels")
        for d in self._all_docks.values():
            m_panels.addAction(d.toggleViewAction())

        m_ws.addSeparator()
        self._act(m_ws, "Theme Studio...", None, "palette", self.open_theme_studio)
        self._act(m_ws, "Customize Toolbar...", None, "toolbar", self.open_toolbar_editor)
        m_ws.addSeparator()

        self.menu_themes = m_ws.addMenu(icons.icon("theme"), "Quick Switch Theme")
        self._populate_theme_menu(self.menu_themes)

        # Help & Updates
        m_help = mb.addMenu("&Help")
        self._act(m_help, "Check for Updates...", None, "download", lambda: self.check_updates(silent=False))
        self._act(m_help, f"About {APP_NAME}", None, "info", self._show_about)

    def _populate_theme_menu(self, menu: QMenu) -> None:
        menu.clear()
        a_sys = menu.addAction(icons.icon("monitor"), "Automatic (System Theme)")
        a_sys.triggered.connect(lambda: self._switch_theme_animated("system"))
        a_rnd = menu.addAction(icons.icon("dice"), "Random Theme Generator")
        a_rnd.triggered.connect(self._apply_random_theme)
        menu.addSeparator()
        for spec in self.theme_mgr.all_themes():
            pm = QPixmap(14, 14)
            pm.fill(Qt.GlobalColor.transparent)
            pt = QPainter(pm)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing)
            pt.setBrush(QColor(spec.window))
            pt.setPen(QColor(spec.accent))
            pt.drawRoundedRect(1, 1, 12, 12, 3, 3)
            pt.setBrush(QColor(spec.accent))
            pt.setPen(Qt.PenStyle.NoPen)
            pt.drawEllipse(4, 4, 6, 6)
            pt.end()
            from PyQt6.QtGui import QIcon

            act = menu.addAction(QIcon(pm), spec.name)
            act.setCheckable(True)
            act.setChecked(spec.key == theme.current().key)
            act.triggered.connect(lambda _=False, k=spec.key: self._switch_theme_animated(k))
        menu.addSeparator()
        menu.addAction(icons.icon("palette"), "Open Theme Studio...", self.open_theme_studio)

    def _act(self, menu, text: str, shortcut: str | None, icon_name: str | None, fn: Callable) -> QAction:
        a = QAction(icons.icon(icon_name) if icon_name else icons.icon("file"), text, self)
        if not icon_name:
            a.setIcon(a.icon().__class__())
        if shortcut:
            a.setShortcut(shortcut)
        a.triggered.connect(lambda _=False: fn())
        menu.addAction(a)
        return a

    def _toggle_act(self, menu, text: str, shortcut: str | None, checked: bool, fn: Callable[[bool], None]) -> QAction:
        a = QAction(text, self, checkable=True)
        a.setChecked(checked)
        if shortcut:
            a.setShortcut(shortcut)
        a.toggled.connect(fn)
        menu.addAction(a)
        return a

    def _build_status_bar(self) -> None:
        sb = QStatusBar()
        self.setStatusBar(sb)
        self.status_msg = QLabel("Ready — Drop an image, SVG, or .lcproj file to start.")
        sb.addWidget(self.status_msg, 1)

        self.task_progress = QProgressBar()
        self.task_progress.setFixedWidth(150)
        self.task_progress.setVisible(False)
        sb.addPermanentWidget(self.task_progress)

        self.btn_cancel_task = button("Cancel", "stop", self.tasks.cancel_all, danger=True)
        self.btn_cancel_task.setVisible(False)
        sb.addPermanentWidget(self.btn_cancel_task)

        self.lbl_dims = QLabel("—")
        self.lbl_dims.setObjectName("StatusPill")
        sb.addPermanentWidget(self.lbl_dims)

        self.btn_zoom = QToolButton()
        self.btn_zoom.setText("100%")
        self.btn_zoom.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_zoom.setToolTip("Click to choose zoom level")
        self.btn_zoom.clicked.connect(self._show_zoom_menu)
        sb.addPermanentWidget(self.btn_zoom)
        self.lbl_zoom = self.btn_zoom  # backward-compatible alias

        # Live sampled pixel color swatch + coordinates
        self.lbl_swatch = QLabel()
        self.lbl_swatch.setFixedSize(14, 14)
        self.lbl_swatch.setStyleSheet("border-radius: 3px; border: 1px solid #444;")
        sb.addPermanentWidget(self.lbl_swatch)

        self.lbl_cursor = QLabel("X: —  Y: —  RGBA: —")
        self.lbl_cursor.setObjectName("StatusMono")
        sb.addPermanentWidget(self.lbl_cursor)

    def _show_zoom_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(icons.icon("fit"), "Fit to Screen (Ctrl+0)", lambda: self.canvas.fit_to_screen(animate=True))
        menu.addSeparator()
        for pct in (25, 50, 100, 150, 200, 400, 800):
            menu.addAction(f"{pct}%", lambda p=pct: self.canvas.set_zoom(p / 100.0, animate=True))
        menu.exec(self.btn_zoom.mapToGlobal(self.btn_zoom.rect().topLeft()))

    def _show_theme_quick_menu(self) -> None:
        menu = QMenu(self)
        self._populate_theme_menu(menu)
        menu.exec(self.btn_theme_pill.mapToGlobal(self.btn_theme_pill.rect().bottomLeft()))

    def _show_layout_menu(self) -> None:
        menu = QMenu(self)
        for key, cfg in preferences.WORKSPACE_PRESETS.items():
            a = menu.addAction(icons.icon("layout"), cfg["name"])
            a.setCheckable(True)
            a.setChecked(self.prefs_mgr.prefs.workspace_preset == key)
            a.triggered.connect(lambda _=False, k=key: self.apply_workspace_preset(k))
        if self.prefs_mgr.prefs.custom_workspaces:
            menu.addSeparator()
            for name in sorted(self.prefs_mgr.prefs.custom_workspaces.keys()):
                a = menu.addAction(icons.icon("dock"), f"Custom: {name}")
                a.triggered.connect(lambda _=False, n=name: self.apply_workspace_preset(f"custom:{n}"))
        menu.addSeparator()
        menu.addAction(icons.icon("save"), "Save Current Layout...", self._prompt_save_workspace)
        menu.addAction(icons.icon("reset"), "Restore Default Layout", self.restore_default_layout)
        menu.exec(self.btn_layout.mapToGlobal(self.btn_layout.rect().bottomLeft()))

    def _bind_tasks(self) -> None:
        def _act():
            busy = bool(self.tasks.active)
            self.task_progress.setVisible(busy)
            self.btn_cancel_task.setVisible(busy)
            if busy:
                self.task_progress.setRange(0, 0)
                self.status_msg.setText(f"{self.tasks.active[-1].label}...")
            else:
                self.status_msg.setText("Ready")

        def _prog(f: float, txt: str):
            self.task_progress.setRange(0, 100)
            self.task_progress.setValue(int(round(f * 100)))
            if txt:
                self.status_msg.setText(txt)

        self.tasks.activityChanged.connect(_act)
        self.tasks.progressChanged.connect(_prog)

    # ------------------------------------------------------------------
    # Workspaces, Themes, Preferences & Tools
    # ------------------------------------------------------------------
    def switch_workspace(self, wid: str) -> None:
        self._workspace_id = wid
        self.ws_nav.set_active(wid, animate=True)
        is_batch = wid == "batch"
        self.main_stack.setCurrentIndex(1 if is_batch else 0)
        self.tools_bar.setVisible(not is_batch)
        if is_batch:
            for d in self._all_docks.values():
                d.setVisible(False)
        else:
            preset = preferences.WORKSPACE_PRESETS.get(self.prefs_mgr.prefs.workspace_preset)
            visible_set = set(preset["docks"]) if preset else set(self._all_docks.keys())
            focus = {
                "design": self.dock_props,
                "cutout": self.dock_cutout,
                "enhance": self.dock_enhance,
                "laser": self.dock_laser,
            }.get(wid, self.dock_props)
            if self.prefs_mgr.prefs.workspace_preset != "minimal":
                visible_set.add(focus.objectName())
            for name, d in self._all_docks.items():
                d.setVisible(name in visible_set)
            if focus.isVisible():
                focus.raise_()

    def apply_workspace_preset(self, preset_key: str) -> None:
        """Apply a built-in workspace layout preset or a user-saved custom workspace."""
        if preset_key.startswith("custom:"):
            cname = preset_key[7:]
            entry = self.prefs_mgr.prefs.custom_workspaces.get(cname)
            if entry:
                try:
                    if entry.get("state"):
                        self.restoreState(QByteArray(base64.b64decode(entry["state"])))
                    self.toasts.show_toast("Workspace Applied", f"Loaded custom layout '{cname}'.", "info")
                except Exception:
                    pass
            return

        cfg = preferences.WORKSPACE_PRESETS.get(preset_key)
        if not cfg:
            return
        self.prefs_mgr.prefs.workspace_preset = preset_key
        self.prefs_mgr.save(emit=False)

        want = set(cfg["docks"])
        for name, d in self._all_docks.items():
            d.setVisible(name in want)
        self.tools_bar.setVisible(bool(cfg.get("show_toolbar", True)) and self._workspace_id != "batch")
        self.options_bar.setVisible(bool(cfg.get("show_options", True)))
        self.statusBar().setVisible(bool(cfg.get("show_status", True)))
        if cfg.get("focus_top") in self._all_docks:
            self._all_docks[cfg["focus_top"]].raise_()
        if cfg.get("focus_bottom") in self._all_docks:
            self._all_docks[cfg["focus_bottom"]].raise_()
        self.toasts.show_toast("Workspace Layout", f"Switched to {cfg['name']}.", "info")

    def _prompt_save_workspace(self) -> None:
        name, ok = QInputDialog.getText(self, "Save Workspace Layout", "Name for this layout:")
        if ok and name.strip():
            self.save_custom_workspace(name.strip())

    def save_custom_workspace(self, name: str) -> None:
        geom_b64 = base64.b64encode(bytes(self.saveGeometry())).decode("ascii")
        state_b64 = base64.b64encode(bytes(self.saveState())).decode("ascii")
        self.prefs_mgr.save_custom_workspace(name, geom_b64, state_b64)
        self.toasts.show_toast("Workspace Saved", f"Saved layout '{name}'.", "success")

    def restore_default_layout(self) -> None:
        self.prefs_mgr.prefs.workspace_preset = "general"
        self.prefs_mgr.save(emit=False)
        self._arrange_default_docks()
        if self._default_dock_state is not None:
            self.restoreState(self._default_dock_state)
        self.options_bar.setVisible(True)
        self.tools_bar.setVisible(self._workspace_id != "batch")
        self.statusBar().setVisible(True)
        self.toasts.show_toast("Layout Restored", "Default studio panel layout restored.", "info")

    def select_tool(self, tool_id: str) -> None:
        tool = self._tools.get(tool_id)
        if not tool:
            return
        if tool_id in self._tool_actions:
            self._tool_actions[tool_id].setChecked(True)
        self.canvas.set_tool(tool)
        self.lbl_tool_name.setText(tool.name)
        while self.options_host_layout.count():
            item = self.options_host_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        opt_w = tool.build_options_widget()
        if opt_w is not None:
            self.options_host_layout.addWidget(opt_w)

    def _effective_theme_spec(self, base: theme.ThemeSpec, font_px_override: int | None = None) -> theme.ThemeSpec:
        """Merge user preferences overrides (density, typography, effects, scale) onto a ThemeSpec."""
        p = self.prefs_mgr.prefs
        scaled_font = font_px_override if font_px_override is not None else max(
            9, min(20, int(round(p.font_size * (p.ui_scale_percent / 100.0))))
        )
        return replace(
            base,
            density=p.ui_density or base.density,
            font_family=p.font_family if p.font_family else base.font_family,
            font_size=scaled_font,
            font_weight=p.font_weight,
            ambient_glow=base.ambient_glow and p.ambient_glow and not p.minimal_effects_mode,
            gradient_enabled=base.gradient_enabled and p.background_gradients and not p.minimal_effects_mode,
            animations_enabled=p.animations_enabled and not p.minimal_effects_mode,
            reduced_motion=p.reduced_motion,
            animation_speed=p.animation_speed,
            animation_intensity=p.animation_intensity,
            transparency=max(base.transparency, p.window_transparency),
        )

    def _apply_theme_spec(self, spec: theme.ThemeSpec, *, animate: bool = False) -> None:
        p = self.prefs_mgr.prefs

        def _do() -> None:
            from PyQt6.QtWidgets import QApplication

            self.theme_mgr.apply(spec, emit=True)
            icons.clear_cache()
            app = QApplication.instance()
            if app is not None:
                app.setPalette(theme.build_qpalette(spec))
            self.setPalette(theme.build_qpalette(spec))
            qss = theme.build_stylesheet(spec, spec.font_size, high_contrast_focus=p.high_contrast_focus)
            self.setStyleSheet(qss)
            # Optional subtle window transparency (clamped safely so app is always readable)
            opacity = 1.0 - (max(0, min(25, spec.transparency)) / 100.0) if not p.minimal_effects_mode else 1.0
            self.setWindowOpacity(opacity)
            self._update_brand_and_pill(spec)
            self.canvas.refresh_theme()
            self.ws_nav.update()
            if hasattr(self, "menu_themes"):
                self._populate_theme_menu(self.menu_themes)

        if animate:
            animations.crossfade_widget(self, _do, duration_ms=210)
        else:
            _do()

    def _update_brand_and_pill(self, spec: theme.ThemeSpec) -> None:
        self.lbl_brand_icon.setPixmap(icons.pixmap("brand_laser", 20, spec.accent))
        # Paint live swatch dot on the Theme Pill button
        pm = QPixmap(14, 14)
        pm.fill(Qt.GlobalColor.transparent)
        pt = QPainter(pm)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setBrush(QColor(spec.accent))
        pt.setPen(QColor(spec.accent_secondary))
        pt.drawEllipse(2, 2, 10, 10)
        pt.end()
        from PyQt6.QtGui import QIcon

        self.setPalette(theme.build_qpalette(theme.current()))
        self.btn_theme_pill.setIcon(QIcon(pm))
        self.btn_theme_pill.setText(spec.name)

    def apply_theme(self, key: str, font_px: int = 12, *, animate: bool = False) -> None:
        """Apply a theme by key (supports built-ins, aliases, custom themes & 'system')."""
        self._theme_key = key
        self._font_px = font_px
        p = self.prefs_mgr.prefs
        p.theme_key = key
        p.font_size = font_px
        self.prefs_mgr.save(emit=False)

        base = self.theme_mgr.get(key, system_dark=p.system_dark_theme, system_light=p.system_light_theme)
        eff = self._effective_theme_spec(base, font_px_override=max(9, int(round(font_px * (p.ui_scale_percent / 100.0)))))
        self._apply_theme_spec(eff, animate=animate)
        self.settings.setValue("ui/theme", key)
        self.settings.setValue("ui/font_px", font_px)

    def _switch_theme_animated(self, key: str) -> None:
        self.apply_theme(key, self.prefs_mgr.prefs.font_size, animate=True)
        self.toasts.show_toast("Theme Changed", f"Active theme: {theme.current().name}", "info")

    def _apply_random_theme(self) -> None:
        spec = theme.generate_random_theme()
        saved = self.theme_mgr.save_custom_theme(spec)
        self._switch_theme_animated(saved.key)

    def _apply_all_preferences(self, *, animate_theme: bool = False) -> None:
        p = self.prefs_mgr.prefs
        self._grid_spacing = p.grid_spacing
        self.canvas.grid_spacing = p.grid_spacing
        self.canvas.backdrop = p.canvas_backdrop
        self.canvas.show_rulers = p.show_rulers
        self.canvas.show_grid = p.show_grid
        self.canvas.show_guides = p.show_guides
        self.canvas.show_pixel_grid = p.show_pixel_grid
        self.canvas.snap_to_grid = p.snap_to_grid
        self.canvas.snap_to_objects = p.snap_to_objects

        # Dock options
        opts = QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowNestedDocks
        if p.allow_tabbed_docks:
            opts |= QMainWindow.DockOption.AllowTabbedDocks
        self.setDockOptions(opts)
        feats = QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetClosable
        if p.allow_floating_docks:
            feats |= QDockWidget.DockWidgetFeature.DockWidgetFloatable
        for d in self._all_docks.values():
            d.setFeatures(feats)

        self._rebuild_toolbar()
        if hasattr(self, "_autosave_timer"):
            self._autosave_timer.setInterval(max(15, p.autosave_interval_sec) * 1000)

        base = self.theme_mgr.get(p.theme_key, system_dark=p.system_dark_theme, system_light=p.system_light_theme)
        eff = self._effective_theme_spec(base)
        self._apply_theme_spec(eff, animate=animate_theme)

    def open_theme_studio(self) -> None:
        """Open the interactive Theme Studio with real-time live preview on the main window."""
        dlg = ThemeStudioDialog(
            theme.current(),
            on_live_preview=lambda spec: self._apply_theme_spec(spec, animate=False),
            parent=self,
        )
        if dlg.exec():
            chosen = dlg.result_theme
            p = self.prefs_mgr.prefs
            p.theme_key = chosen.key
            p.font_family = chosen.font_family
            p.font_size = chosen.font_size
            p.font_weight = chosen.font_weight
            p.ui_density = chosen.density
            p.ambient_glow = chosen.ambient_glow
            p.background_gradients = chosen.gradient_enabled
            p.animations_enabled = chosen.animations_enabled
            p.reduced_motion = chosen.reduced_motion
            p.animation_speed = chosen.animation_speed
            p.animation_intensity = chosen.animation_intensity
            p.window_transparency = chosen.transparency
            self.prefs_mgr.save(emit=False)
            self._apply_theme_spec(chosen, animate=True)
            self.toasts.show_toast("Theme Applied", f"'{chosen.name}' is now active.", "success")

    def open_toolbar_editor(self) -> None:
        p = self.prefs_mgr.prefs
        dlg = ToolbarEditorDialog(
            self._tool_catalog,
            p.toolbar_items,
            p.toolbar_display_mode,
            p.toolbar_icon_size,
            p.toolbar_button_size,
            on_live_apply=self._rebuild_toolbar,
            parent=self,
        )
        if dlg.exec():
            items, mode, ic_sz, btn_sz = dlg.values()
            p.toolbar_items = items
            p.toolbar_display_mode = mode
            p.toolbar_icon_size = ic_sz
            p.toolbar_button_size = btn_sz
            self.prefs_mgr.save(emit=False)
            self._rebuild_toolbar()
            self.toasts.show_toast("Toolbar Updated", "Custom toolbar layout saved.", "success")

    def preferences_dialog(self, section: int = 0) -> None:
        dlg = StudioPreferencesDialog(
            on_apply=lambda: self._apply_all_preferences(animate_theme=False),
            on_open_theme_studio=self.open_theme_studio,
            on_open_toolbar_editor=self.open_toolbar_editor,
            on_apply_workspace_preset=self.apply_workspace_preset,
            on_save_custom_workspace=self.save_custom_workspace,
            on_restore_default_layout=self.restore_default_layout,
            initial_section=section,
            parent=self,
        )
        dlg.exec()

    def _set_canvas_flag(self, attr: str, val: bool) -> None:
        setattr(self.canvas, attr, val)
        if hasattr(self.prefs_mgr.prefs, attr):
            setattr(self.prefs_mgr.prefs, attr, val)
            self.prefs_mgr.save(emit=False)
        self.canvas.update()

    # ------------------------------------------------------------------
    # Multi-Document Management
    # ------------------------------------------------------------------
    @property
    def active_controller(self) -> DocumentController | None:
        if 0 <= self._active_idx < len(self.controllers):
            return self.controllers[self._active_idx]
        return None

    def add_document(self, doc: Document, label: str = "Open") -> DocumentController:
        ctrl = DocumentController(doc, label=label, parent=self)
        self.controllers.append(ctrl)
        idx = self.doc_tabs.addTab(ctrl.title)
        close_btn = QToolButton()
        close_btn.setObjectName("Flat")
        close_btn.setIcon(icons.icon("close"))
        close_btn.setIconSize(QSize(12, 12))
        close_btn.setFixedSize(18, 18)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("Close Tab (Ctrl+W)")
        close_btn.clicked.connect(lambda _=False, c=ctrl: self.close_document(self.controllers.index(c)) if c in self.controllers else None)
        self.doc_tabs.setTabButton(idx, QTabBar.ButtonPosition.RightSide, close_btn)
        ctrl.dirtyChanged.connect(lambda _d, c=ctrl: self._refresh_tab_title(c))
        ctrl.titleChanged.connect(lambda _t, c=ctrl: self._refresh_tab_title(c))
        self.doc_tabs.setCurrentIndex(idx)
        self._set_active_index(idx)
        return ctrl

    def _refresh_tab_title(self, ctrl: DocumentController) -> None:
        if ctrl in self.controllers:
            idx = self.controllers.index(ctrl)
            self.doc_tabs.setTabText(idx, f"{ctrl.title}{' •' if ctrl.dirty else ''}")

    def _on_doc_tab_changed(self, idx: int) -> None:
        self._set_active_index(idx)

    def _set_active_index(self, idx: int) -> None:
        self._active_idx = idx
        ctrl = self.active_controller
        self.canvas.set_controller(ctrl, fit=True)
        for panel in (
            self.layers_panel,
            self.history_panel,
            self.properties_panel,
            self.adjustments_panel,
            self.cutout_panel,
            self.enhance_panel,
            self.trace_panel,
            self.laser_panel,
        ):
            panel.set_controller(ctrl)
        if ctrl:
            self.lbl_dims.setText(f"{ctrl.doc.width} × {ctrl.doc.height} px")
        else:
            self.lbl_dims.setText("—")

    def close_document(self, idx: int) -> None:
        if not (0 <= idx < len(self.controllers)):
            return
        ctrl = self.controllers[idx]
        if ctrl.dirty:
            res = QMessageBox.question(
                self,
                "Unsaved Changes",
                f"Save changes to '{ctrl.title}' before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if res == QMessageBox.StandardButton.Cancel:
                return
            if res == QMessageBox.StandardButton.Save:
                self._set_active_index(idx)
                self.save_current_project()
        clear_autosave(ctrl.doc.name)
        self.controllers.pop(idx)
        self.doc_tabs.removeTab(idx)
        self._set_active_index(self.doc_tabs.currentIndex())

    # ------------------------------------------------------------------
    # File Operations
    # ------------------------------------------------------------------
    def new_document_dialog(self) -> None:
        dlg = NewDocumentDialog(self)
        if dlg.exec():
            name, w, h, dpi, bg = dlg.values()
            doc = Document(w, h, name=name)
            doc.dpi = float(dpi)
            doc.background = bg
            doc.add_layer(VectorLayer(name="Vector Layer 1"))
            self.add_document(doc, label="New Document")

    def open_file_dialog(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_INPUT_EXTENSIONS))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Image, SVG, or Project",
            os.path.expanduser("~"),
            f"All Supported ({exts} *{PROJECT_EXTENSION});;LaserCraft Project (*{PROJECT_EXTENSION});;All Files (*)",
        )
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext == PROJECT_EXTENSION:
                doc = load_project(path)
                self.add_document(doc, label=f"Open: {os.path.basename(path)}")
                self.prefs_mgr.add_recent_file(path)
                self.status_msg.setText(f"Opened project: {path}")
                return
            if ext == ".svg":
                from lasercraft.vector.svg_io import import_svg

                w, h, vlayers = import_svg(path, is_file=True)
                doc = Document(max(1, int(round(w))), max(1, int(round(h))), name=os.path.splitext(os.path.basename(path))[0])
                doc.source_path = path
                for vl in vlayers:
                    doc.add_layer(vl)
                self.add_document(doc, label=f"Import SVG: {os.path.basename(path)}")
                self.prefs_mgr.add_recent_file(path)
                self.status_msg.setText(f"Imported editable SVG ({len(vlayers)} layer(s)): {os.path.basename(path)}")
                return
            rgba, meta = load_image(path)
            doc = Document.from_image(rgba, name=os.path.splitext(os.path.basename(path))[0])
            doc.source_path = path
            doc.metadata = meta
            self.add_document(doc, label=f"Open: {os.path.basename(path)}")
            self.prefs_mgr.add_recent_file(path)
            self.status_msg.setText(f"Loaded {os.path.basename(path)} ({doc.width} × {doc.height} px)")
        except Exception as exc:
            QMessageBox.critical(self, "Failed to Open File", f"Could not open {path}:\n{exc}")

    def import_image_as_layer(self) -> None:
        if not self.active_controller:
            self.open_file_dialog()
            return
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_INPUT_EXTENSIONS))
        path, _ = QFileDialog.getOpenFileName(self, "Import Image as Layer", os.path.expanduser("~"), f"Images ({exts})")
        if not path:
            return
        try:
            rgba, _ = load_image(path)
            with self.active_controller.edit(f"Import {os.path.basename(path)}"):
                lyr = RasterLayer(
                    name=self.active_controller.doc.unique_layer_name(os.path.splitext(os.path.basename(path))[0]),
                    image=rgba,
                )
                self.active_controller.doc.add_layer(lyr)
            self.toasts.show_toast("Layer Imported", os.path.basename(path), "success")
        except Exception as exc:
            QMessageBox.critical(self, "Import Failed", str(exc))

    def save_current_project(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        if not ctrl.doc.project_path:
            self.save_project_as()
            return
        try:
            save_project(ctrl.doc, ctrl.doc.project_path)
            ctrl.mark_saved()
            clear_autosave(ctrl.doc.name)
            self.prefs_mgr.add_recent_file(ctrl.doc.project_path)
            self.status_msg.setText(f"Saved project: {ctrl.doc.project_path}")
            self.toasts.show_toast("Project Saved", os.path.basename(ctrl.doc.project_path), "success")
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))

    def save_project_as(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        default = os.path.expanduser(f"~/{ctrl.doc.name}{PROJECT_EXTENSION}")
        path, _ = QFileDialog.getSaveFileName(self, "Save LaserCraft Project", default, f"LaserCraft Project (*{PROJECT_EXTENSION})")
        if not path:
            return
        if not path.lower().endswith(PROJECT_EXTENSION):
            path += PROJECT_EXTENSION
        ctrl.doc.project_path = path
        self.save_current_project()

    def export_dialog(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        comp = ctrl.doc.composite()
        vlayers = [l for l in ctrl.doc.all_layers() if isinstance(l, VectorLayer) and l.visible]
        svg_str = None
        if vlayers:
            from lasercraft.vector.svg_io import export_svg

            svg_str = export_svg(ctrl.doc.width, ctrl.doc.height, vlayers)
        default_dir = os.path.dirname(ctrl.doc.source_path) if ctrl.doc.source_path else os.path.expanduser("~")
        dlg = ExportDialog(comp, ctrl.doc.name, default_dir, metadata=ctrl.doc.metadata, svg_content=svg_str, parent=self)
        if dlg.exec() and dlg.exported_path:
            self.status_msg.setText(f"Exported: {dlg.exported_path}")
            self.toasts.show_toast("Export Complete", os.path.basename(dlg.exported_path), "success")

    # ------------------------------------------------------------------
    # Image & Selection Actions
    # ------------------------------------------------------------------
    def resize_image_dialog(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        dlg = ResizeDialog("Resize Image", ctrl.doc.width, ctrl.doc.height, self)
        if dlg.exec():
            nw, nh = dlg.sp_w.value(), dlg.sp_h.value()
            sx, sy = nw / max(1, ctrl.doc.width), nh / max(1, ctrl.doc.height)
            from lasercraft.raster.transforms import resize
            from lasercraft.vector.model import scaling

            with ctrl.edit(f"Resize Image ({nw}×{nh})"):
                ctrl.doc.width, ctrl.doc.height = nw, nh
                ctrl.doc.selection = None
                for lyr in ctrl.doc.all_layers():
                    if isinstance(lyr, RasterLayer):
                        lyr.image = resize(lyr.image, max(1, int(round(lyr.width * sx))), max(1, int(round(lyr.height * sy))))
                        lyr.x, lyr.y = int(round(lyr.x * sx)), int(round(lyr.y * sy))
                    elif isinstance(lyr, VectorLayer):
                        m = scaling(sx, sy)
                        for s in lyr.shapes:
                            s.apply_matrix(m)
            self.canvas.fit_to_screen(animate=True)

    def resize_canvas_dialog(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        dlg = ResizeDialog("Canvas Size", ctrl.doc.width, ctrl.doc.height, self)
        if dlg.exec():
            nw, nh = dlg.sp_w.value(), dlg.sp_h.value()
            with ctrl.edit(f"Resize Canvas ({nw}×{nh})"):
                ctrl.doc.resize_canvas(nw, nh)
            self.canvas.fit_to_screen(animate=True)

    def rotate_straighten_dialog(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        lyr = ctrl.doc.active_raster()
        if not lyr:
            return
        dlg = RotateStraightenDialog(self)
        if dlg.exec():
            from lasercraft.raster.transforms import rotate_angle, straighten

            ang = dlg.sp_angle.value()
            res = straighten(lyr.rendered(), ang) if dlg.chk_crop.isChecked() else rotate_angle(lyr.rendered(), ang)
            with ctrl.edit(f"Rotate {ang:.1f}°"):
                lyr.image = res
                lyr.adjustments.clear()
                if len(ctrl.doc.layers) == 1:
                    ctrl.doc.height, ctrl.doc.width = res.shape[:2]

    def _transform_raster(self, op: str) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        lyr = ctrl.doc.active_raster()
        if not lyr:
            return
        from lasercraft.raster.transforms import flip, rotate_90

        src = lyr.rendered()
        res = {
            "rot_cw": lambda a: rotate_90(a, 3),
            "rot_ccw": lambda a: rotate_90(a, 1),
            "flip_h": lambda a: flip(a, True),
            "flip_v": lambda a: flip(a, False),
        }[op](src)
        with ctrl.edit(f"Transform ({op})"):
            lyr.image = res
            lyr.adjustments.clear()
            if len(ctrl.doc.layers) == 1:
                ctrl.doc.height, ctrl.doc.width = res.shape[:2]

    def auto_trim_active(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        lyr = ctrl.doc.active_raster()
        if not lyr:
            return
        from lasercraft.raster.transforms import auto_trim_transparent

        res = auto_trim_transparent(lyr.rendered(), padding=6)
        with ctrl.edit("Auto-Trim Transparent"):
            lyr.image = res
            lyr.adjustments.clear()
            if len(ctrl.doc.layers) == 1:
                ctrl.doc.height, ctrl.doc.width = res.shape[:2]
                lyr.x = lyr.y = 0
        self.canvas.fit_to_screen(animate=True)

    def _select_all(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        import numpy as np

        with ctrl.edit("Select All", structure=False):
            ctrl.doc.selection = np.full((ctrl.doc.height, ctrl.doc.width), 255, dtype=np.uint8)

    def _deselect(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        if ctrl.doc.selection is not None:
            with ctrl.edit("Deselect", structure=False):
                ctrl.doc.selection = None
        self.canvas.set_selected_shapes([])

    # ------------------------------------------------------------------
    # Status, Autosave, Resize & Layout Persistence
    # ------------------------------------------------------------------
    def _on_zoom_changed(self, z: float) -> None:
        self.btn_zoom.setText(f"{int(round(z * 100))}%")

    def _on_cursor_moved(self, x: int, y: int, rgba: tuple) -> None:
        r, g, b, a = rgba
        self.lbl_cursor.setText(f"X:{x:4d}  Y:{y:4d}   RGBA({r:3d},{g:3d},{b:3d},{a:3d})")
        self.lbl_swatch.setStyleSheet(
            f"background: rgba({r},{g},{b},{a}); border-radius: 3px; border: 1px solid {theme.current().border_strong};"
        )

    def _run_autosave(self) -> None:
        for ctrl in self.controllers:
            if ctrl.dirty:
                try:
                    write_autosave(ctrl.doc, ctrl.doc.name)
                except Exception:
                    pass

    def _check_recovery(self) -> None:
        files = list_recovery_files()
        if not files:
            return
        res = QMessageBox.question(
            self,
            "Crash Recovery",
            f"Found {len(files)} autosaved project(s) from a previous session. Recover them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if res == QMessageBox.StandardButton.Yes:
            for p in files:
                try:
                    doc = load_project(p)
                    doc.project_path = None
                    self.add_document(doc, label="Recovered")
                except Exception:
                    pass
        for p in files:
            try:
                os.remove(p)
            except OSError:
                pass

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<h3>{APP_NAME} {__version__}</h3>"
            "<p>Modern, Customizable Graphics, Vector & Laser Preparation Studio.</p>"
            "<p>Offline-first · Theme Studio · PyQt6 · OpenCV · BRIA RMBG-1.4 · Potrace/VTracer</p>",
        )

    def check_updates(self, silent: bool = False) -> None:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from lasercraft.core.updater import UpdateInfo, check_for_updates, download_update_asset, launch_installer

        def _on_done(info: UpdateInfo) -> None:
            if not info.has_update:
                if not silent:
                    self.toasts.show_toast("Up to Date", f"You're running the latest version (v{info.current_version}).", "success")
                return

            msg = (
                f"A new version of {APP_NAME} is available!\n\n"
                f"Installed: v{info.current_version}\n"
                f"Latest: v{info.latest_version}\n"
            )
            if info.notes:
                msg += f"\nRelease notes:\n{info.notes[:400]}\n"

            if info.asset_url and info.asset_name and os.name == "nt":
                res = QMessageBox.question(
                    self,
                    "Update Available",
                    msg + "\nDownload and run the Windows updater now?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if res == QMessageBox.StandardButton.Yes:
                    def _dl_done(path: str) -> None:
                        launch_installer(path)
                        self.close()

                    self.tasks.run(
                        download_update_asset,
                        info.asset_url,
                        info.asset_name,
                        label=f"Downloading {info.asset_name}",
                        on_done=_dl_done,
                        on_error=lambda e: QMessageBox.warning(self, "Download Failed", e),
                    )
            else:
                res = QMessageBox.question(
                    self,
                    "Update Available",
                    msg + "\nOpen the GitHub Release page to download?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if res == QMessageBox.StandardButton.Yes:
                    QDesktopServices.openUrl(QUrl(info.release_url))

        def _on_err(err: str) -> None:
            if not silent:
                QMessageBox.warning(self, "Update Check Failed", f"Could not check GitHub Releases:\n{err}")

        self.tasks.run(check_for_updates, label="Checking for Updates", on_done=_on_done, on_error=_on_err)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "toasts"):
            self.toasts.reposition()

    def _restore_layout(self) -> None:
        g = self.settings.value("ui/geometry")
        s = self.settings.value("ui/state")
        if g is not None:
            self.restoreGeometry(g)
        if s is not None:
            self.restoreState(s)

    def closeEvent(self, event) -> None:
        self.settings.setValue("ui/geometry", self.saveGeometry())
        self.settings.setValue("ui/state", self.saveState())
        for ctrl in self.controllers:
            clear_autosave(ctrl.doc.name)
        super().closeEvent(event)
