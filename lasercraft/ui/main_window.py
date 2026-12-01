"""LaserCraft Studio V2 — Ground-Up Redesigned Creative Studio Shell & Main Window."""

from __future__ import annotations

import base64
import os
from dataclasses import replace
from typing import Callable

import numpy as np
from PyQt6.QtCore import QByteArray, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PyQt6.QtWidgets import (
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
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QTabBar,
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
from lasercraft.ui.command_palette import CommandItem, CommandPaletteDialog
from lasercraft.ui.dialogs import (
    ExportDialog,
    NewDocumentDialog,
    ResizeDialog,
    RotateStraightenDialog,
)
from lasercraft.ui.home_screen import StudioHomeScreen
from lasercraft.ui.inspector import StudioInspector
from lasercraft.ui.panels.adjustments_panel import AdjustmentsPanel
from lasercraft.ui.panels.batch_panel import BatchWorkspace
from lasercraft.ui.panels.convert_panel import ConvertWorkspace
from lasercraft.ui.panels.cutout_panel import CutoutPanel
from lasercraft.ui.panels.enhance_panel import EnhancePanel
from lasercraft.ui.panels.history_panel import HistoryPanel
from lasercraft.ui.panels.laser_panel import LaserPanel
from lasercraft.ui.panels.layers_panel import LayersPanel
from lasercraft.ui.panels.properties_panel import PropertiesPanel
from lasercraft.ui.panels.trace_panel import TracePanel
from lasercraft.ui.preferences_dialog import StudioPreferencesDialog
from lasercraft.ui.shortcut_bindings import register_studio_shortcuts
from lasercraft.ui.shortcut_dialog import ShortcutManagerDialog
from lasercraft.ui.shortcuts import ShortcutManager, display_shortcut
from lasercraft.ui.theme_studio import ThemeStudioDialog
from lasercraft.ui.tool_rail import StudioToolRail
from lasercraft.ui.toolbar_editor import ToolbarEditorDialog
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.tools.raster_tools import (
    AirbrushTool,
    BackgroundEraserTool,
    BrushSelectTool,
    BrushTool,
    CloneStampTool,
    ColorSelectTool,
    CropTool,
    EllipseSelectTool,
    EraserTool,
    EyedropperTool,
    HandTool,
    HealingBrushTool,
    LassoSelectTool,
    MagicWandTool,
    MeasureTool,
    MoveLayerTool,
    ObjectEraserTool,
    ObjectSelectTool,
    PencilTool,
    PerspectiveCropTool,
    PolygonSelectTool,
    RectSelectTool,
    RotateCanvasTool,
    SpotRemovalTool,
    StraightenTool,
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
    RoundedRectTool,
    StarTool,
    TextOnPathTool,
    TextTool,
    TraceTool,
    VectorSelectTool,
    VerticalTextTool,
)
from lasercraft.ui.widgets.common import button, tool_button, vdivider
from lasercraft.ui.workspaces import MODE_BY_ID, WORKSPACE_MODES, WorkspaceModeBar, resolve_mode_id
from lasercraft.ui.workspaces.export_workspace import ExportWorkspace
from lasercraft.ui.workspaces.motion_workspace import MotionWorkspace
from lasercraft.ui.workspaces.photo_panel import PhotoPanel
from lasercraft.ui.workspaces.video_workspace import VideoWorkspace
from lasercraft.vector.model import EllipseShape, RectShape, StarShape, Style, TextShape


class LaserCraftWindow(QMainWindow):
    """LaserCraft Studio V2 main shell: sleek top bar, vertical workflow rail, calm canvas & unified inspector."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        from lasercraft.core.paths import app_icon_path

        _ic_path = app_icon_path()
        if _ic_path:
            self.setWindowIcon(QIcon(_ic_path))
        self.setMinimumSize(880, 580)
        self.resize(1460, 880)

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
        self._menu_actions: dict[str, QAction] = {}
        self._clipboard_shapes: list = []
        self._clipboard_raster = None
        self._saved_trace_overlay = None
        self._trace_studio = None
        self._workspace_id: str = "home"
        self._active_mode: str = "raster"
        self._previous_mode: str | None = None
        self._mode_last_tool: dict[str, str] = {}
        self._compact_mode: bool = False
        self._inspector_visible_pref: bool = p.inspector_visible

        self._build_ui()
        self._build_tools()
        self._build_menus()
        self._build_shortcuts()
        self._build_status_bar()
        self._bind_tasks()

        self.toasts = animations.ToastManager(self)

        self._apply_all_preferences(animate_theme=False)
        self._restore_layout()
        self.switch_workspace("home")

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(max(15, p.autosave_interval_sec) * 1000)
        self._autosave_timer.timeout.connect(self._run_autosave)
        self._autosave_timer.start()

        if p.crash_recovery_prompt:
            QTimer.singleShot(200, self._check_recovery)
        if p.check_updates_on_startup and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QTimer.singleShot(3000, lambda: self.check_updates(silent=True))

    # ------------------------------------------------------------------
    # Shell Construction (4-Zone Creative Studio Architecture)
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ==================== 1. Minimal Essential Top Application Bar (38px) ====================
        top_bar = QWidget()
        top_bar.setObjectName("StudioTopBar")
        top_bar.setFixedHeight(38)
        tlay = QHBoxLayout(top_bar)
        tlay.setContentsMargins(8, 0, 8, 0)
        tlay.setSpacing(5)

        # Compact App/Home emblem button
        brand_btn = QToolButton()
        brand_btn.setObjectName("Flat")
        brand_btn.setIconSize(QSize(18, 18))
        brand_btn.setFixedSize(28, 28)
        brand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        brand_btn.setToolTip("LaserCraft Home Hub (Ctrl+Shift+H)")
        brand_btn.clicked.connect(lambda: self.switch_workspace("home"))
        self.btn_brand = brand_btn
        tlay.addWidget(brand_btn)

        self._top_div_1 = vdivider(16)
        tlay.addWidget(self._top_div_1)

        # Undo / Redo cluster
        self.btn_undo = tool_button("undo", "Undo (Ctrl+Z)", lambda: self.active_controller.undo() if self.active_controller else None, size=15)
        self.btn_redo = tool_button("redo", "Redo (Ctrl+Y)", lambda: self.active_controller.redo() if self.active_controller else None, size=15)
        self.btn_undo.setEnabled(False)
        self.btn_redo.setEnabled(False)
        for b in (self.btn_undo, self.btn_redo):
            b.setFixedSize(26, 26)
            tlay.addWidget(b)

        self._top_div_2 = vdivider(16)
        tlay.addWidget(self._top_div_2)

        # Integrated Document Tabs (File Name + Save Status) + New Tab
        self.doc_tabs = QTabBar()
        self.doc_tabs.setObjectName("DocTabs")
        self.doc_tabs.setTabsClosable(True)
        self.doc_tabs.setMovable(True)
        self.doc_tabs.setExpanding(False)
        self.doc_tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.doc_tabs.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.doc_tabs.currentChanged.connect(self._on_doc_tab_changed)
        self.doc_tabs.tabCloseRequested.connect(self.close_document)
        self.doc_tabs.tabBarClicked.connect(self._on_doc_tab_clicked)
        self.doc_tabs.tabMoved.connect(self._on_doc_tab_moved)
        tlay.addWidget(self.doc_tabs)

        self.btn_new_tab = tool_button("plus", "New Document (Ctrl+N)", self.new_document_dialog, size=14)
        self.btn_new_tab.setFixedSize(24, 24)
        tlay.addWidget(self.btn_new_tab)

        self.lbl_save_status = QLabel("")
        self.lbl_save_status.setObjectName("SaveStatus")
        self.lbl_save_status.setVisible(False)
        tlay.addWidget(self.lbl_save_status)

        tlay.addStretch(1)

        # Right: Essential File Actions | Workspace Preset | Command Search | Inspector | Preferences
        self.btn_open_top = tool_button("open", "Open File (Ctrl+O)", self.open_file_dialog, size=15)
        self.btn_save_top = tool_button("save", "Save Project (Ctrl+S)", self.save_current_project, size=15)
        self.btn_save_top.setEnabled(False)
        for b in (self.btn_open_top, self.btn_save_top):
            b.setFixedSize(26, 26)
            tlay.addWidget(b)

        self.btn_export = button("Export", "export", self.export_dialog, primary=True, tooltip="Export Artwork (Ctrl+E)")
        self.btn_export.setFixedHeight(26)
        tlay.addWidget(self.btn_export)

        self._top_div_3 = vdivider(16)
        tlay.addWidget(self._top_div_3)

        self.btn_layout = QPushButton("Standard")
        self.btn_layout.setObjectName("ThemePill")
        self.btn_layout.setIcon(icons.icon("layout"))
        self.btn_layout.setIconSize(QSize(13, 13))
        self.btn_layout.setFixedHeight(26)
        self.btn_layout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_layout.setToolTip("Switch Workspace Layout or Save Custom Layout")
        self.btn_layout.clicked.connect(self._show_layout_menu)
        tlay.addWidget(self.btn_layout)

        self.btn_cmd_search = QPushButton("Search  Ctrl+Shift+P")
        self.btn_cmd_search.setObjectName("CommandSearchBtn")
        self.btn_cmd_search.setIcon(icons.icon("search"))
        self.btn_cmd_search.setIconSize(QSize(13, 13))
        self.btn_cmd_search.setFixedHeight(26)
        self.btn_cmd_search.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cmd_search.setToolTip("Search Commands, Tools & Workspaces (Ctrl+Shift+P / Ctrl+K)")
        self.btn_cmd_search.clicked.connect(self.open_command_palette)
        tlay.addWidget(self.btn_cmd_search)

        self.btn_toggle_inspector = tool_button("panel_right", "Toggle Side Panel (Ctrl+\\)", self._toggle_inspector_visible, checkable=True, size=15)
        self.btn_toggle_inspector.setFixedSize(26, 26)
        self.btn_toggle_inspector.setChecked(self._inspector_visible_pref)
        tlay.addWidget(self.btn_toggle_inspector)

        self.btn_prefs_top = tool_button("settings", "Preferences (Ctrl+,)", self.preferences_dialog, size=15)
        self.btn_prefs_top.setFixedSize(26, 26)
        tlay.addWidget(self.btn_prefs_top)

        self._editor_top_widgets = (
            self._top_div_1,
            self.btn_undo,
            self.btn_redo,
            self._top_div_2,
            self.btn_save_top,
            self.btn_export,
            self._top_div_3,
            self.btn_layout,
            self.btn_toggle_inspector,
        )

        root.addWidget(top_bar)

        # ==================== 1b. Modular Creative Suite Mode Switcher (32px) ====================
        self.mode_bar = WorkspaceModeBar()
        self.mode_bar.modeSelected.connect(self.switch_workspace)
        self.mode_bar.previousModeRequested.connect(self.return_to_previous_mode)
        self.mode_bar.sendToRequested.connect(self.send_to_workspace)
        self.mode_bar.setVisible(False)
        root.addWidget(self.mode_bar)

        # ==================== 2. Clean Workspace Stack (Zero Double Left Rails!) ====================
        body = QWidget()
        blay = QHBoxLayout(body)
        blay.setContentsMargins(0, 0, 0, 0)
        blay.setSpacing(0)

        # Main Animated View Stack:
        # 0 = Home Hub | 1 = Studio Editor (Compact Tool Rail + Canvas + Contextual Inspector) | 2 = Quick Converter | 3 = Batch Pipeline
        self.main_stack = animations.AnimatedStackedWidget()

        # Page 0: Studio Home Screen
        self.home_screen = StudioHomeScreen()
        self.home_screen.newDocumentRequested.connect(self.new_document_dialog)
        self.home_screen.newPresetRequested.connect(self._create_preset_document)
        self.home_screen.openFileRequested.connect(self.open_file_dialog)
        self.home_screen.recentFileRequested.connect(self.open_path)
        self.home_screen.sampleArtworkRequested.connect(self.load_sample_artwork)
        self.home_screen.workflowRequested.connect(self._launch_workflow_from_home)
        self.home_screen.themeSelected.connect(self._switch_theme_animated)
        self.home_screen.themeStudioRequested.connect(self.open_theme_studio)
        self.home_screen.commandPaletteRequested.connect(self.open_command_palette)
        self.main_stack.addWidget(self.home_screen)

        # Page 1: Studio Editor Page
        editor_page = QWidget()
        ed_root = QHBoxLayout(editor_page)
        ed_root.setContentsMargins(0, 0, 0, 0)
        ed_root.setSpacing(0)

        # Left Grouped Tool Rail
        self.tool_rail = StudioToolRail()
        self.tool_rail.toolSelected.connect(self.select_tool)
        self.tool_rail.actionTriggered.connect(self._on_toolbar_action)
        self.tool_rail.customizeRequested.connect(self.open_toolbar_editor)
        ed_root.addWidget(self.tool_rail)

        # Center Canvas + Right Inspector inside smooth QSplitter
        self.editor_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.editor_splitter.setHandleWidth(2)

        canvas_col = QWidget()
        cclay = QVBoxLayout(canvas_col)
        cclay.setContentsMargins(0, 0, 0, 0)
        cclay.setSpacing(0)

        # Auto-hiding Contextual Tool Options Bar (ONLY shown when active tool has controls!)
        self.options_bar = QWidget()
        self.options_bar.setObjectName("ContextStrip")
        self.options_bar.setFixedHeight(34)
        ob_lay = QHBoxLayout(self.options_bar)
        ob_lay.setContentsMargins(10, 0, 10, 0)
        ob_lay.setSpacing(8)
        self.lbl_tool_name = QLabel("Select")
        self.lbl_tool_name.setObjectName("ToolNameBadge")
        ob_lay.addWidget(self.lbl_tool_name)
        ob_lay.addWidget(vdivider(16))
        self.options_host = QWidget()
        self.options_host_layout = QHBoxLayout(self.options_host)
        self.options_host_layout.setContentsMargins(0, 0, 0, 0)
        self.options_host_layout.setSpacing(8)
        ob_lay.addWidget(self.options_host, 1)
        self.options_bar.setVisible(False)
        cclay.addWidget(self.options_bar)

        # Interactive Studio Canvas
        self.canvas = StudioCanvas()
        self.canvas.grid_spacing = self._grid_spacing
        self.canvas.fileDropped.connect(self.open_path)
        self.canvas.emptyClicked.connect(self.open_file_dialog)
        self.canvas.newDocumentRequested.connect(self.new_document_dialog)
        self.canvas.themeStudioRequested.connect(self.open_theme_studio)
        self.canvas.homeRequested.connect(lambda: self.switch_workspace("home"))
        self.canvas.recentFileClicked.connect(self.open_path)
        self.canvas.zoomChanged.connect(self._on_zoom_changed)
        self.canvas.cursorMoved.connect(self._on_cursor_moved)
        self.canvas.exportRequested.connect(self.export_dialog)
        self.canvas.quickActionRequested.connect(self._on_canvas_quick_action)
        self.canvas.viewFlagsChanged.connect(self._sync_view_menu_actions)
        cclay.addWidget(self.canvas, 1)
        self.editor_splitter.addWidget(canvas_col)

        # Build Inspector Panels
        self.photo_panel = PhotoPanel(self.canvas)
        self.photo_panel.toolRequested.connect(self.select_tool)
        self.photo_panel.batchRequested.connect(lambda: self.switch_workspace("batch"))
        self.photo_panel.chk_compare.toggled.connect(lambda on: self.tool_rail.set_action_checked("act:compare", on))
        self.properties_panel = PropertiesPanel(self.canvas)
        self.properties_panel.actionRequested.connect(self._on_canvas_quick_action)
        self.adjustments_panel = AdjustmentsPanel()
        self.cutout_panel = CutoutPanel(self.canvas, self.tasks)
        self.enhance_panel = EnhancePanel(self.tasks)
        self.trace_panel = TracePanel(self.canvas, self.tasks)
        self.trace_panel.sendToVectorRequested.connect(lambda: self.send_to_workspace("vector"))
        self.trace_panel.openStudioRequested.connect(lambda mode: self.open_trace_studio(initial_mode=mode))
        self.laser_panel = LaserPanel(self.canvas, tasks=self.tasks)
        self.layers_panel = LayersPanel()
        self.history_panel = HistoryPanel()

        self.inspector = StudioInspector(
            panels={
                "photo": self.photo_panel,
                "properties": self.properties_panel,
                "adjustments": self.adjustments_panel,
                "cutout": self.cutout_panel,
                "enhance": self.enhance_panel,
                "trace": self.trace_panel,
                "laser": self.laser_panel,
            },
            layers_widget=self.layers_panel,
            history_widget=self.history_panel,
        )
        self.inspector.collapseRequested.connect(lambda: self._set_inspector_visible(False))
        self.editor_splitter.addWidget(self.inspector)
        self.editor_splitter.setStretchFactor(0, 1)
        self.editor_splitter.setStretchFactor(1, 0)
        self.editor_splitter.setSizes([1040, preferences.current().inspector_width])

        ed_root.addWidget(self.editor_splitter, 1)
        self.main_stack.addWidget(editor_page)

        # Page 2: Dedicated Export & Conversion Workspace
        self.export_workspace = ExportWorkspace()
        self.export_workspace.backRequested.connect(lambda: self.switch_workspace("raster" if self.controllers else "home"))
        self.export_workspace.batchPipelineRequested.connect(lambda: self.switch_workspace("batch"))
        self.export_workspace.exported.connect(lambda p: self.toasts.show_toast("Export Complete", os.path.basename(p), "success"))
        self.convert_workspace = self.export_workspace  # backward-compatible alias
        self.main_stack.addWidget(self.export_workspace)

        # Page 3: Batch Automation Pipeline
        self.batch_workspace = BatchWorkspace(self.tasks)
        self.batch_workspace.backRequested.connect(lambda: self.switch_workspace("raster" if self.controllers else "home"))
        self.main_stack.addWidget(self.batch_workspace)

        # Page 4: After Effects-inspired Motion Graphics Workspace
        self.motion_workspace = MotionWorkspace(self.tasks)
        self.motion_workspace.exported.connect(lambda p: self.toasts.show_toast("Animation Exported", os.path.basename(p), "success"))
        self.motion_workspace.editCanvasRequested.connect(lambda: self.switch_workspace("vector"))
        self.main_stack.addWidget(self.motion_workspace)

        # Page 5: DaVinci Resolve-inspired Video Editing Workspace
        self.video_workspace = VideoWorkspace(self.tasks)
        self.video_workspace.exported.connect(lambda p: self.toasts.show_toast("Video Rendered", os.path.basename(p), "success"))
        self.main_stack.addWidget(self.video_workspace)

        blay.addWidget(self.main_stack, 1)
        root.addWidget(body, 1)

    def _build_mode_placeholder(self, title: str, subtitle: str, icon_name: str) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(10)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("AppTitle")
        lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_s = QLabel(subtitle)
        lbl_s.setObjectName("Hint")
        lbl_s.setWordWrap(True)
        lbl_s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_s.setMaximumWidth(460)
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_s)
        lay.addWidget(
            button("Return to Canvas", "chevron_left", lambda: self.switch_workspace("raster"), primary=False),
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )
        return w

    def _build_tools(self) -> None:
        tool_classes = [
            VectorSelectTool, NodeEditTool, HandTool, ZoomTool, RotateCanvasTool,
            MoveLayerTool, RectSelectTool, EllipseSelectTool, LassoSelectTool, PolygonSelectTool,
            MagicWandTool, ColorSelectTool, ObjectSelectTool, BrushSelectTool,
            BrushTool, PencilTool, AirbrushTool,
            EraserTool, BackgroundEraserTool, ObjectEraserTool,
            SpotRemovalTool, HealingBrushTool, CloneStampTool,
            CropTool, PerspectiveCropTool, StraightenTool, EyedropperTool,
            PenTool, FreehandTool, LineTool, RectTool, RoundedRectTool, EllipseTool, PolygonTool, StarTool,
            TextTool, VerticalTextTool, TextOnPathTool,
            TraceTool, MeasureTool,
        ]
        self._tool_act_group = QActionGroup(self)
        self._tool_act_group.setExclusive(True)

        for cls in tool_classes:
            tool = cls(self.canvas)
            tool.statusMessage.connect(lambda m: self.status_msg.setText(m))
            if isinstance(tool, EyedropperTool):
                tool.colorSampled.connect(self._on_eyedropper_sampled)
            elif isinstance(tool, TraceTool):
                tool.openStudioRequested.connect(self.open_trace_studio)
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
            act.triggered.connect(lambda _=False, tid=tool.id: self.select_tool(tid))
            self._tool_act_group.addAction(act)
            self._tool_actions[tool.id] = act

        self.tool_rail.set_catalog(self._tool_catalog)
        self._rebuild_toolbar()
        self.select_tool("vec_select", record_recent=False)

    def _rebuild_toolbar(
        self,
        items: list[str] | None = None,
        display_mode: str | None = None,
        icon_size: int | None = None,
        button_size: int | None = None,
    ) -> None:
        """Rebuild the left tool rail dynamically from preferences or live Toolbar Editor."""
        self.tool_rail.rebuild(
            items=items,
            display_mode=display_mode,
            icon_size=icon_size,
            button_size=button_size,
        )

    def _build_menus(self) -> None:
        mb = self.menuBar()

        # File
        m_file = mb.addMenu("&File")
        self._act(m_file, "Studio Home", "Ctrl+Shift+H", "home", lambda: self.switch_workspace("home"), action_id="app.home")
        m_file.addSeparator()
        self._act(m_file, "New Document...", "Ctrl+N", "new", self.new_document_dialog, action_id="file.new")
        self._act(m_file, "Open Image / SVG / Project...", "Ctrl+O", "open", self.open_file_dialog, action_id="file.open")
        self._act(m_file, "Open Project (.lcproj)...", "Ctrl+Shift+O", "folder", self.open_project_dialog, action_id="file.open_project")
        self._act(m_file, "Import Image as Layer...", "Ctrl+Shift+I", "import", self.import_image_as_layer, action_id="file.import_layer")
        self._act(m_file, "Load Sample Laser Design", None, "sample", self.load_sample_artwork)
        m_file.addSeparator()
        self._act(m_file, "Save Project (.lcproj)", "Ctrl+S", "save", self.save_current_project, action_id="file.save")
        self._act(m_file, "Save Project As...", "Ctrl+Shift+S", "save", self.save_project_as, action_id="file.save_as")
        self._act(m_file, "Export / Convert...", "Ctrl+E", "export", self.export_dialog, action_id="file.export")
        m_send = m_file.addMenu(icons.icon("send"), "Send Document to Workspace")
        for mode in WORKSPACE_MODES:
            self._act(m_send, f"Open in {mode.label}", None, mode.icon, lambda m=mode.id: self.send_to_workspace(m))
        m_file.addSeparator()
        self._act(m_file, "Close Tab", "Ctrl+W", "close", lambda: self.close_document(self._active_idx), action_id="file.close")
        self._act(m_file, "Quit", "Ctrl+Q", None, self.close, action_id="file.quit")

        # Edit
        m_edit = mb.addMenu("&Edit")
        self._act(m_edit, "Undo", "Ctrl+Z", "undo", lambda: self.active_controller.undo() if self.active_controller else None, action_id="edit.undo")
        self._act(m_edit, "Redo", "Ctrl+Shift+Z", "redo", lambda: self.active_controller.redo() if self.active_controller else None, action_id="edit.redo")
        m_edit.addSeparator()
        self._act(m_edit, "Cut", "Ctrl+X", "scissors", lambda: self.shortcuts.trigger_shortcut("Ctrl+X"), action_id="edit.cut")
        self._act(m_edit, "Copy", "Ctrl+C", "copy", lambda: self.shortcuts.trigger_shortcut("Ctrl+C"), action_id="edit.copy")
        self._act(m_edit, "Paste", "Ctrl+V", "copy", lambda: self.shortcuts.trigger_shortcut("Ctrl+V"), action_id="edit.paste")
        self._act(m_edit, "Duplicate", "Ctrl+D", "duplicate", lambda: self.shortcuts.trigger_shortcut("Ctrl+D"), action_id="edit.duplicate")
        self._act(m_edit, "Delete", "Delete", "trash", lambda: self.shortcuts.trigger_shortcut("Delete"), action_id="edit.delete")
        m_edit.addSeparator()
        self._act(m_edit, "Command Search...", "Ctrl+Shift+P", "search", self.open_command_palette, action_id="app.command_palette")
        self._act(m_edit, "Keyboard Shortcuts...", "Ctrl+Alt+K", "keyboard", self.open_shortcut_manager, action_id="app.shortcuts")
        self._act(m_edit, "Theme Studio...", "Ctrl+Shift+T", "palette", self.open_theme_studio, action_id="app.theme_studio")
        self._act(m_edit, "Customize Toolbar...", None, "toolbar", self.open_toolbar_editor)
        self._act(m_edit, "Preferences...", "Ctrl+,", "settings", self.preferences_dialog, action_id="app.preferences")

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
        self._act(m_sel, "Select All", "Ctrl+A", "select_all", self._select_all, action_id="sel.all")
        self._act(m_sel, "Deselect", "Ctrl+Shift+A", "deselect", self._deselect, action_id="sel.deselect")
        self._act(m_sel, "Invert Selection", "Ctrl+Shift+V", "selection_invert", lambda: self.cutout_panel._mod_sel("invert"), action_id="sel.invert")
        self._act(m_sel, "Select Subject (AI)", None, "subject", self.cutout_panel._select_subject)

        # Tools (all specialized creative & automation workflows cleanly accessible)
        m_tools = mb.addMenu("&Tools")
        self._act(m_tools, "Background Removal", None, "ws_cutout", lambda: self.switch_workspace("cutout"))
        self._act(m_tools, "Adjust Tone & Color", None, "adjust", lambda: self._focus_inspector_panel("adjustments"))
        self._act(m_tools, "Trace Studio...", "Ctrl+Alt+T", "ws_trace", self.open_trace_studio, action_id="trace.open_studio")
        self._act(m_tools, "Image-to-Vector Trace Workspace", None, "ws_trace", lambda: self.switch_workspace("trace"))
        self._act(m_tools, "Upscale & AI Enhance", None, "ws_enhance", lambda: self.switch_workspace("enhance"))
        self._act(m_tools, "Laser Cut & Engrave Prep", None, "ws_laser", lambda: self.switch_workspace("laser"))
        m_tools.addSeparator()
        self._act(m_tools, "Quick Format Converter", None, "convert", lambda: self.switch_workspace("convert"))
        self._act(m_tools, "Batch Automation", None, "ws_batch", lambda: self.switch_workspace("batch"))

        # View
        m_view = mb.addMenu("&View")
        self._act(m_view, "Zoom In", "Ctrl+=", "zoom_in", lambda: self._zoom_step(1.25), action_id="canvas.zoom_in")
        self._act(m_view, "Zoom Out", "Ctrl+-", "zoom_out", lambda: self._zoom_step(1.0 / 1.25), action_id="canvas.zoom_out")
        self._act(m_view, "Fit to Screen", "Ctrl+0", "fit", lambda: self.canvas.fit_to_screen(animate=True), action_id="canvas.fit")
        self._act(m_view, "Actual Size (100%)", "Ctrl+1", "actual_size", lambda: self.canvas.set_zoom(1.0, animate=True), action_id="canvas.actual_size")
        self._act(m_view, "Fit Selection", "Ctrl+2", "fit", self.canvas.fit_selection, action_id="canvas.fit_selection")
        m_view.addSeparator()
        self._view_actions: dict[str, QAction] = {
            "show_rulers": self._toggle_act(m_view, "Show Rulers", "Ctrl+R", self.canvas.show_rulers, lambda v: self._set_canvas_flag("show_rulers", v), action_id="canvas.rulers"),
            "show_grid": self._toggle_act(m_view, "Show Grid", "Ctrl+'", self.canvas.show_grid, lambda v: self._set_canvas_flag("show_grid", v), action_id="canvas.grid"),
            "show_guides": self._toggle_act(m_view, "Show Guides", "Ctrl+;", self.canvas.show_guides, lambda v: self._set_canvas_flag("show_guides", v), action_id="canvas.guides"),
            "snap_to_grid": self._toggle_act(m_view, "Snap to Grid", None, self.canvas.snap_to_grid, lambda v: self._set_canvas_flag("snap_to_grid", v)),
            "snap_to_objects": self._toggle_act(m_view, "Snap to Objects", "Ctrl+Shift+;", self.canvas.snap_to_objects, lambda v: self._set_canvas_flag("snap_to_objects", v), action_id="canvas.snap"),
            "show_hud": self._toggle_act(m_view, "Show Canvas Zoom Controls", None, self.canvas.show_hud, self._toggle_floating_hud),
        }

        # Workspace & Themes
        m_ws = mb.addMenu("&Workspace")
        m_modes = m_ws.addMenu(icons.icon("mode_raster"), "Creative Modes")
        for mode in WORKSPACE_MODES:
            self._act(m_modes, f"{mode.label}", mode.shortcut, mode.icon, lambda m=mode.id: self.switch_workspace(m), action_id=f"app.mode_{mode.id}")
        m_modes.addSeparator()
        self._act(m_modes, "Return to Previous Mode", "Alt+Left", "chevron_left", self.return_to_previous_mode, action_id="app.mode_prev")
        m_ws.addSeparator()

        m_presets = m_ws.addMenu(icons.icon("layout"), "Workspace Presets")
        for key, cfg in preferences.WORKSPACE_PRESETS.items():
            self._act(m_presets, cfg["name"], None, "layout", lambda k=key: self.apply_workspace_preset(k))
        m_presets.addSeparator()
        self._act(m_presets, "Save Custom Workspace...", None, "save", self._prompt_save_workspace)
        self._act(m_presets, "Restore Default Layout", None, "reset", self.restore_default_layout)

        m_panels = m_ws.addMenu(icons.icon("panel_right"), "Side Panels")
        self._act(m_panels, "Toggle Side Panel", "Ctrl+\\", "panel_right", self._toggle_inspector_visible, action_id="app.toggle_inspector")
        m_panels.addSeparator()
        for pid, (label, ic_name) in StudioInspector.PANEL_META.items():
            self._act(m_panels, label, None, ic_name, lambda p=pid: self._focus_inspector_panel(p))
        m_panels.addSeparator()
        self._act(m_panels, "Layers", None, "layers", lambda: (self._set_inspector_visible(True), self.inspector.set_active_bottom("layers")))
        self._act(m_panels, "History", None, "history", lambda: (self._set_inspector_visible(True), self.inspector.set_active_bottom("history")))

        m_ws.addSeparator()
        self._act(m_ws, "Theme Studio...", None, "palette", self.open_theme_studio)
        self._act(m_ws, "Customize Toolbar...", None, "toolbar", self.open_toolbar_editor)
        m_ws.addSeparator()

        self.menu_themes = m_ws.addMenu(icons.icon("theme"), "Switch Theme")
        self._populate_theme_menu(self.menu_themes)

        # Help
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
            act = menu.addAction(QIcon(pm), spec.name)
            act.setCheckable(True)
            act.setChecked(spec.key == theme.current().key)
            act.triggered.connect(lambda _=False, k=spec.key: self._switch_theme_animated(k))
        menu.addSeparator()
        menu.addAction(icons.icon("palette"), "Open Theme Studio...", self.open_theme_studio)

    def _act(
        self,
        menu,
        text: str,
        shortcut: str | None,
        icon_name: str | None,
        fn: Callable,
        *,
        action_id: str | None = None,
    ) -> QAction:
        a = QAction(icons.icon(icon_name) if icon_name else QIcon(), text, self)
        if shortcut:
            a.setShortcut(shortcut)
            a.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        a.triggered.connect(lambda _=False: fn())
        menu.addAction(a)
        if action_id:
            self._menu_actions[action_id] = a
        return a

    def _toggle_act(
        self,
        menu,
        text: str,
        shortcut: str | None,
        checked: bool,
        fn: Callable[[bool], None],
        *,
        action_id: str | None = None,
    ) -> QAction:
        a = QAction(text, self, checkable=True)
        a.setChecked(checked)
        if shortcut:
            a.setShortcut(shortcut)
            a.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        a.toggled.connect(fn)
        menu.addAction(a)
        if action_id:
            self._menu_actions[action_id] = a
        return a

    def _build_shortcuts(self) -> None:
        self.shortcuts = ShortcutManager(
            self,
            lambda: self._workspace_id if self._workspace_id in ("home", "export", "batch") else self._active_mode,
        )
        register_studio_shortcuts(self, self.shortcuts)
        for aid, qa in self._menu_actions.items():
            self.shortcuts.bind_qaction(aid, qa)
        self.shortcuts.set_tool_passthrough_predicate(self._tool_consumes_key)
        self.shortcuts.shortcutsChanged.connect(self._on_shortcuts_changed)
        # Keep one WidgetShortcut Ctrl+K registration for discoverability & test contract without double-firing
        self._sc_cmd_k = QShortcut(QKeySequence("Ctrl+K"), self)
        self._sc_cmd_k.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._sc_cmd_k.activated.connect(self.open_command_palette)
        self.shortcuts.install()
        self._on_shortcuts_changed()

    def _tool_consumes_key(self, event) -> bool:
        """Let active interactive canvas tools (Crop / Perspective / Pen / Polygon) consume Enter/Esc while mid-edit."""
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
            return False
        tool = self.canvas._tool
        if tool is None:
            return False
        if tool.id == "crop" and getattr(tool, "_rect", None) is not None:
            return True
        if tool.id == "perspective_crop" and getattr(tool, "_pts", None):
            return True
        if tool.id in ("vec_pen", "select_polygon") and getattr(tool, "_points", None):
            return True
        return False

    def _on_shortcuts_changed(self) -> None:
        # Update live shortcut labels across tool catalog, rail hover previews & top-bar search pill
        for tid, info in self._tool_catalog.items():
            sc = self.shortcuts.display_for_tool(tid, info.get("shortcut", ""))
            info["shortcut"] = sc
        cmd_sc = self.shortcuts.display_for("app.command_palette") or "Ctrl+Shift+P"
        self.btn_cmd_search.setText("" if self._compact_mode else f"Search  {cmd_sc}")
        self.btn_cmd_search.setToolTip(f"Search Commands, Tools & Workspaces ({cmd_sc})")
        self.tool_rail.rebuild()

    def open_shortcut_manager(self) -> None:
        dlg = ShortcutManagerDialog(self.shortcuts, parent=self)
        if dlg.exec():
            self.toasts.show_toast("Shortcuts Saved", "Keyboard shortcut profile updated.", "success")

    def _build_status_bar(self) -> None:
        sb = QStatusBar()
        sb.setFixedHeight(22)
        self.setStatusBar(sb)
        self.status_msg = QLabel("Ready")
        sb.addWidget(self.status_msg, 1)

        self.task_progress = QProgressBar()
        self.task_progress.setFixedWidth(120)
        self.task_progress.setVisible(False)
        sb.addPermanentWidget(self.task_progress)

        self.btn_cancel_task = button("Cancel", "stop", self.tasks.cancel_all, danger=True)
        self.btn_cancel_task.setVisible(False)
        sb.addPermanentWidget(self.btn_cancel_task)

        self.lbl_dims = QLabel("")
        self.lbl_dims.setObjectName("StatusPill")
        sb.addPermanentWidget(self.lbl_dims)

        self.lbl_swatch = QLabel()
        self.lbl_swatch.setFixedSize(11, 11)
        self.lbl_swatch.setVisible(False)
        sb.addPermanentWidget(self.lbl_swatch)

        self.lbl_cursor = QLabel("")
        self.lbl_cursor.setObjectName("StatusMono")
        sb.addPermanentWidget(self.lbl_cursor)

    def _show_layout_menu(self) -> None:
        menu = QMenu(self)
        cur_preset, _ = preferences.resolve_workspace_preset(self.prefs_mgr.prefs.workspace_preset)
        for key, cfg in preferences.WORKSPACE_PRESETS.items():
            a = menu.addAction(icons.icon("layout"), cfg["name"])
            a.setCheckable(True)
            a.setChecked(cur_preset == key)
            a.setToolTip(cfg["description"])
            a.triggered.connect(lambda _=False, k=key: self.apply_workspace_preset(k))
        if self.prefs_mgr.prefs.custom_workspaces:
            menu.addSeparator()
            for name in sorted(self.prefs_mgr.prefs.custom_workspaces.keys()):
                a = menu.addAction(icons.icon("dock"), name)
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
                raw_lbl = self.tasks.active[-1].label
                lbl = f"{raw_lbl}..."
                self.task_progress.setRange(0, 0)
                self.status_msg.setText(lbl)
                if "update" not in raw_lbl.lower():
                    self.canvas.set_processing_state(True, lbl)
            else:
                self.status_msg.setText("Ready")
                self.canvas.set_processing_state(False)

        def _prog(f: float, txt: str):
            self.task_progress.setRange(0, 100)
            self.task_progress.setValue(int(round(f * 100)))
            if txt:
                self.status_msg.setText(txt)
                self.canvas.set_processing_state(True, txt)

        self.tasks.activityChanged.connect(_act)
        self.tasks.progressChanged.connect(_prog)

    # ------------------------------------------------------------------
    # Command Search Palette (Ctrl+Shift+P / Ctrl+K)
    # ------------------------------------------------------------------
    def open_command_palette(self) -> None:
        cmds: list[CommandItem] = []
        seen_titles: set[str] = set()

        # 1. All centralized keyboard-accessible actions (with live custom shortcuts & descriptions!)
        for act in self.shortcuts.all_actions():
            if act.handler is None:
                continue
            sc = self.shortcuts.display_for(act.id)
            cmds.append(
                CommandItem(
                    title=act.title,
                    category=act.category,
                    icon_name=act.icon,
                    action=act.handler,
                    shortcut=sc,
                    keywords=f"{act.keywords} {' '.join(act.contexts)}",
                    description=act.description,
                )
            )
            seen_titles.add(act.title.lower())

        # 2. High-value quick creative workflows & export helpers
        extras = [
            CommandItem("Remove Background (AI Cutout)", "Workflow", "ws_cutout", lambda: self.switch_workspace("cutout"), "", "cutout background remove subject", "Automatically isolate subject from background."),
            CommandItem("AI Upscale & Enhance", "Workflow", "ws_enhance", lambda: self.switch_workspace("enhance"), "", "enhance upscale denoise sharpen", "Upscale resolution and enhance fine detail."),
            CommandItem("Batch Automation Pipeline", "Workflow", "ws_batch", lambda: self.switch_workspace("batch"), "", "batch folder convert automate", "Process multiple files automatically."),
            CommandItem("Export PNG / SVG / PDF / DXF...", "Export", "export", self.export_dialog, self.shortcuts.display_for("file.export"), "export png jpg svg pdf dxf webp", "Export artwork in raster or vector formats."),
            CommandItem("Open Layers Panel", "Layers", "layers", lambda: (self._set_inspector_visible(True), self.inspector.set_active_bottom("layers")), "", "layers panel stack", "Focus the Layers stack in the inspector."),
            CommandItem("Open History Panel", "Edit", "history", lambda: (self._set_inspector_visible(True), self.inspector.set_active_bottom("history")), "", "undo redo history timeline", "View and jump to any step in undo history."),
            CommandItem("Customize Toolbar...", "Workspace", "toolbar", self.open_toolbar_editor, "", "tools rail favorites", "Customize visible tools per workspace."),
            CommandItem("Load Sample Laser Badge", "File", "sample", self.load_sample_artwork, "", "demo example sample", "Open built-in multi-layer demo artwork."),
            CommandItem("Resize Image...", "Image", "resize", self.resize_image_dialog, "", "scale dimensions pixels", "Resize document pixel dimensions."),
            CommandItem("Auto-Trim Transparent Borders", "Image", "crop", self.auto_trim_active, "", "trim transparent crop", "Crop away transparent margin pixels."),
        ]
        for c in extras:
            if c.title.lower() not in seen_titles:
                cmds.append(c)
                seen_titles.add(c.title.lower())

        # 3. Workspace Presets
        for key, cfg in preferences.WORKSPACE_PRESETS.items():
            cmds.append(CommandItem(f"Layout Preset: {cfg['name']}", "Layout", "layout", lambda k=key: self.apply_workspace_preset(k), "", cfg["description"], cfg["description"]))

        # 4. Every Studio Tool
        for tid, info in self._tool_catalog.items():
            title = f"Tool: {info['name']}"
            if title.lower() not in seen_titles:
                cmds.append(
                    CommandItem(
                        title,
                        "Tools",
                        info["icon"],
                        lambda t=tid: self._select_tool_and_edit(t),
                        info.get("shortcut", ""),
                        f"{info.get('group', '')} {tid}",
                        info.get("tooltip", ""),
                    )
                )

        # 5. All Themes
        for spec in self.theme_mgr.all_themes():
            cmds.append(CommandItem(f"Theme: {spec.name}", "Theme", "theme", lambda k=spec.key: self._switch_theme_animated(k), "", spec.description, spec.description))

        dlg = CommandPaletteDialog(cmds, parent=self)
        center = self.mapToGlobal(self.rect().center())
        dlg.move(center.x() - dlg.width() // 2, self.mapToGlobal(self.rect().topLeft()).y() + 86)
        dlg.exec()

    def _select_tool_and_edit(self, tid: str) -> None:
        if self._workspace_id in ("home", "convert", "export", "batch", "motion", "video"):
            self.switch_workspace("raster")
        self.select_tool(tid)

    # ------------------------------------------------------------------
    # Creative Suite Modes, Layout Memory & Cross-Workspace Handoffs
    # ------------------------------------------------------------------
    def _launch_workflow_from_home(self, wid: str) -> None:
        self.switch_workspace(wid)

    def _sync_top_bar_context(self) -> None:
        on_home = self._workspace_id == "home"
        in_canvas = self._workspace_id not in ("home", "convert", "export", "batch", "motion", "video")
        self.mode_bar.setVisible(not on_home)
        for w in self._editor_top_widgets:
            w.setVisible(in_canvas)
        self.btn_new_tab.setVisible(in_canvas or bool(self.controllers))
        self._sync_save_status()

    def _save_mode_layout(self, mode_id: str) -> None:
        if mode_id not in ("photo", "raster", "vector", "trace", "laser"):
            return
        sizes = self.editor_splitter.sizes()
        iw = sizes[1] if len(sizes) == 2 and sizes[1] >= 240 else self.prefs_mgr.prefs.inspector_width
        layouts = self.prefs_mgr.prefs.workspace_mode_layouts
        if layouts is None:
            layouts = {}
            self.prefs_mgr.prefs.workspace_mode_layouts = layouts
        layouts[mode_id] = {
            "inspector_visible": self.inspector.isVisible(),
            "inspector_width": int(iw),
            "layers_collapsed": bool(self.inspector._layers_collapsed),
            "show_rulers": bool(self.canvas.show_rulers),
            "last_tool": self._mode_last_tool.get(mode_id, self.canvas._tool.id if self.canvas._tool else "vec_select"),
        }

    def return_to_previous_mode(self) -> None:
        if self._previous_mode and self._previous_mode != self._active_mode:
            self.switch_workspace(self._previous_mode)

    def send_to_workspace(self, target_mode: str) -> None:
        """Cross-workspace handoff preserving the active document & selection without reloading."""
        canonical = resolve_mode_id(target_mode)
        if canonical not in MODE_BY_ID:
            return
        if canonical == "photo" and self.active_controller and not self.active_controller.doc.active_raster():
            # Ensure a raster target exists if user sends a pure vector doc to Photo
            for lyr in reversed(self.active_controller.doc.all_layers()):
                if isinstance(lyr, RasterLayer):
                    self.active_controller.set_active(lyr.id)
                    break
        self.switch_workspace(canonical)
        if canonical == "laser":
            self.laser_panel.ops_widget.refresh()
        elif canonical == "photo":
            self.photo_panel.refresh()
        elif canonical == "video" and self.active_controller is not None:
            self.video_workspace.import_active_canvas_graphic()
        spec = MODE_BY_ID[canonical]
        self.toasts.show_toast("Workspace Handoff", f"Document active in {spec.label} workspace.", "info")

    def switch_workspace(self, wid: str) -> None:
        prev_wid = self._workspace_id
        prev_mode = self._active_mode if prev_wid != "home" else None

        if prev_wid == "motion" and wid != "motion" and hasattr(self, "motion_workspace"):
            self.motion_workspace.stop_play()
        if prev_wid == "video" and wid != "video" and hasattr(self, "video_workspace"):
            self.video_workspace.stop_play()

        if prev_mode in ("photo", "raster", "vector", "trace", "laser"):
            self._save_mode_layout(prev_mode)

        if wid in ("edit", "design", "pixel"):
            wid = "raster"
        elif wid == "convert":
            wid = "export"

        was_non_canvas = prev_wid in ("home", "convert", "export", "batch", "motion", "video")
        self._workspace_id = wid

        if wid == "home":
            self.home_screen.refresh()
            self.main_stack.setCurrentIndex(0)
            self._sync_top_bar_context()
            return

        # Determine canonical top-bar mode for mode_bar highlight
        if wid in ("cutout", "enhance"):
            canonical_mode = "raster"
        elif wid == "batch":
            canonical_mode = "export"
        else:
            canonical_mode = resolve_mode_id(wid)

        if prev_mode and prev_mode != canonical_mode and prev_mode in MODE_BY_ID:
            self._previous_mode = prev_mode
            self.mode_bar.set_can_go_back(True, MODE_BY_ID[prev_mode].label)

        if canonical_mode in MODE_BY_ID:
            self._active_mode = canonical_mode
            self.mode_bar.set_active_mode(canonical_mode)
            self.prefs_mgr.prefs.workspace_mode = canonical_mode

        if wid == "export":
            self.convert_workspace.set_controller(self.active_controller)
            self.main_stack.setCurrentIndex(2)
            self._sync_top_bar_context()
            return
        if wid == "batch":
            self.main_stack.setCurrentIndex(3)
            self._sync_top_bar_context()
            return
        if wid == "motion":
            self.motion_workspace.set_controller(self.active_controller)
            self.main_stack.setCurrentIndex(4)
            self._sync_top_bar_context()
            return
        if wid == "video":
            self.video_workspace.set_controller(self.active_controller)
            self.main_stack.setCurrentIndex(5)
            self._sync_top_bar_context()
            return

        # Canvas Editor Modes (photo | raster | vector | trace | laser | cutout | enhance)
        self.main_stack.setCurrentIndex(1)
        self._sync_top_bar_context()

        spec = MODE_BY_ID.get(canonical_mode, MODE_BY_ID["raster"])
        cur_preset, cfg = preferences.resolve_workspace_preset(self.prefs_mgr.prefs.workspace_preset)

        # Workspace-specific grouped tool rail & subtle workspace personality atmosphere
        self.tool_rail.set_workspace_accent(spec.accent_color)
        self.inspector.set_workspace_accent(spec.accent_color)
        self.canvas.set_workspace_atmosphere(canonical_mode, spec.accent_color)
        self.tool_rail.set_workspace_mode(canonical_mode, spec.tool_groups or None)

        # Contextual inspector panels for the active mode / sub-workflow
        if wid == "cutout":
            visible_tabs, focus_tab = ["properties", "cutout"], "cutout"
        elif wid == "enhance":
            visible_tabs, focus_tab = ["properties", "enhance"], "enhance"
        else:
            visible_tabs = list(spec.inspector_panels)
            focus_tab = spec.focus_panel

        self.inspector.set_visible_panels(visible_tabs)
        self.inspector.set_active_panel(focus_tab, animate=True)

        # Restore per-mode saved layout (or mode defaults on first entry)
        saved_m = (self.prefs_mgr.prefs.workspace_mode_layouts or {}).get(canonical_mode)
        if saved_m and wid not in ("cutout", "enhance"):
            want_insp = bool(saved_m.get("inspector_visible", True))
            if cur_preset == "minimal" and canonical_mode == "raster":
                want_insp = False
            self._set_inspector_visible(want_insp)
            self.inspector.set_layers_collapsed(bool(saved_m.get("layers_collapsed", not spec.show_layers_drawer)))
            iw = int(saved_m.get("inspector_width", spec.inspector_width))
            self.editor_splitter.setSizes([max(400, self.width() - iw), iw])
            self.canvas.show_rulers = bool(saved_m.get("show_rulers", spec.show_rulers))
        else:
            if wid in ("photo", "cutout", "trace", "laser", "enhance", "vector"):
                self._set_inspector_visible(True)
            elif cur_preset != "minimal" and self._inspector_visible_pref:
                self._set_inspector_visible(True)
            else:
                self._sync_floating_chrome()
            self.inspector.set_layers_collapsed(not spec.show_layers_drawer)
            iw = spec.inspector_width
            self.editor_splitter.setSizes([max(400, self.width() - iw), iw])
            self.canvas.show_rulers = bool(spec.show_rulers)

        self.canvas._sync_overlays()
        self._sync_view_menu_actions()

        # Select mode-appropriate tool (preserving last-used tool for that mode)
        desired_tool = self._mode_last_tool.get(canonical_mode) or (saved_m.get("last_tool") if saved_m else None) or spec.default_tool
        if wid == "trace":
            desired_tool = "trace_tool"
        elif wid == "vector" and self.canvas._tool and self.canvas._tool.group != "vector":
            desired_tool = "vec_select"
        if desired_tool in self._tools:
            self.select_tool(desired_tool, record_recent=False)

        if canonical_mode == "photo":
            self.photo_panel.refresh()
            self.tool_rail.set_action_checked("act:compare", self.photo_panel.chk_compare.isChecked())
        elif canonical_mode == "laser":
            self.laser_panel.ops_widget.refresh()
        elif canonical_mode != "photo" and self.photo_panel.chk_compare.isChecked():
            self.photo_panel.chk_compare.setChecked(False)

        if was_non_canvas:
            self.canvas._reposition_overlays()
            QTimer.singleShot(0, self.canvas._reposition_overlays)

    def _focus_inspector_panel(self, pid: str) -> None:
        if self._workspace_id in ("home", "convert", "export", "batch", "motion", "video"):
            self.switch_workspace("raster")
        self._set_inspector_visible(True)
        self.inspector.set_active_panel(pid)

    def _sync_floating_chrome(self) -> None:
        """Keep floating canvas selection bar & tool options strip strictly non-redundant."""
        insp_open = self.inspector.isVisible()
        self.canvas.show_floating_selection_bar = not insp_open
        self.canvas._rebuild_context_bar()
        self._sync_options_bar_visibility()

    def _sync_options_bar_visibility(self) -> None:
        tool = self.canvas._tool
        if not tool:
            self.options_bar.setVisible(False)
            return
        has_widget = self.options_host_layout.count() > 0
        if not has_widget:
            self.options_bar.setVisible(False)
            return
        cur_preset, cfg = preferences.resolve_workspace_preset(self.prefs_mgr.prefs.workspace_preset)
        # Show the horizontal options strip ONLY when the side inspector is hidden (Minimal mode),
        # in Advanced workspace, or for tools with inline Apply/Reset action bars.
        needs_bar = (
            (not self.inspector.isVisible())
            or bool(cfg.get("show_options", False))
            or tool.id in ("crop", "perspective_crop", "rotate_canvas")
        )
        self.options_bar.setVisible(needs_bar)

    def _set_inspector_visible(self, visible: bool) -> None:
        self._inspector_visible_pref = visible
        self.inspector.setVisible(visible)
        self.btn_toggle_inspector.setChecked(visible)
        self.prefs_mgr.prefs.inspector_visible = visible
        self.prefs_mgr.save(emit=False)
        self._sync_floating_chrome()

    def _toggle_inspector_visible(self) -> None:
        self._set_inspector_visible(not self.inspector.isVisible())

    def apply_workspace_preset(self, preset_key: str) -> None:
        """Apply a workspace preset (Minimal, Standard, Advanced, Vector, Laser, or Custom)."""
        if preset_key.startswith("custom:"):
            cname = preset_key[7:]
            entry = self.prefs_mgr.prefs.custom_workspaces.get(cname)
            if entry:
                try:
                    if entry.get("state"):
                        self.restoreState(QByteArray(base64.b64decode(entry["state"])))
                    if "inspector_visible" in entry:
                        self._set_inspector_visible(bool(entry["inspector_visible"]))
                    if "inspector_width" in entry:
                        iw = int(entry["inspector_width"])
                        self.editor_splitter.setSizes([max(400, self.width() - iw), iw])
                    if "layers_collapsed" in entry:
                        self.inspector.set_layers_collapsed(bool(entry["layers_collapsed"]))
                    if "show_rulers" in entry:
                        self.canvas.show_rulers = bool(entry["show_rulers"])
                    if "show_hud" in entry:
                        self.canvas.show_hud = bool(entry["show_hud"])
                    if "show_status" in entry:
                        self.statusBar().setVisible(bool(entry["show_status"]))
                    if "panels" in entry and isinstance(entry["panels"], list):
                        self.inspector.set_visible_panels(entry["panels"])
                    self.canvas._sync_overlays()
                    self._sync_view_menu_actions()
                    self._sync_floating_chrome()
                    self.btn_layout.setText(cname[:14])
                    self.toasts.show_toast("Workspace Applied", f"Loaded '{cname}'.", "info")
                except Exception:
                    pass
            return

        resolved_key, cfg = preferences.resolve_workspace_preset(preset_key)
        self.prefs_mgr.prefs.workspace_preset = resolved_key
        self.prefs_mgr.save(emit=False)

        self.btn_layout.setText(cfg.get("short", cfg["name"]))
        self.tool_rail.setVisible(bool(cfg.get("show_toolbar", True)))
        show_insp = bool(cfg.get("show_inspector", True))
        self._inspector_visible_pref = show_insp
        self.inspector.setVisible(show_insp)
        self.btn_toggle_inspector.setChecked(show_insp)
        self.inspector.set_layers_collapsed(not bool(cfg.get("show_layers_drawer", True)))
        self.inspector.set_visible_panels(cfg.get("panels", ["properties", "adjustments"]))
        if cfg.get("focus_top"):
            self.inspector.set_active_panel(cfg["focus_top"], animate=True)
        if cfg.get("focus_bottom") and cfg.get("show_layers_drawer", True):
            self.inspector.set_active_bottom(cfg["focus_bottom"], animate=True)
        iw = int(cfg.get("inspector_width", 296))
        self.editor_splitter.setSizes([max(400, self.width() - iw), iw])
        self.canvas.show_hud = bool(cfg.get("show_hud", True))
        if "show_rulers" in cfg:
            self.canvas.show_rulers = bool(cfg["show_rulers"])
        self.canvas._sync_overlays()
        self._sync_view_menu_actions()
        self.statusBar().setVisible(bool(cfg.get("show_status", True)))
        self._sync_floating_chrome()

        if resolved_key == "vector" and self.canvas._tool and self.canvas._tool.group != "vector":
            self.select_tool("vec_select")

        self.toasts.show_toast("Workspace", f"Switched to {cfg['name']}.", "info")

    def _prompt_save_workspace(self) -> None:
        name, ok = QInputDialog.getText(self, "Save Custom Workspace", "Workspace Layout Name:")
        if ok and name.strip():
            self.save_custom_workspace(name.strip())

    def save_custom_workspace(self, name: str) -> None:
        geom_b64 = base64.b64encode(bytes(self.saveGeometry())).decode("ascii")
        state_b64 = base64.b64encode(bytes(self.saveState())).decode("ascii")
        sizes = self.editor_splitter.sizes()
        iw = sizes[1] if len(sizes) == 2 and sizes[1] > 100 else 296
        self.prefs_mgr.save_custom_workspace(
            name,
            geom_b64,
            state_b64,
            extra={
                "inspector_visible": self.inspector.isVisible(),
                "inspector_width": iw,
                "layers_collapsed": self.inspector._layers_collapsed,
                "show_rulers": self.canvas.show_rulers,
                "show_hud": self.canvas.show_hud,
                "show_status": self.statusBar().isVisible(),
                "panels": list(self.inspector._visible_panels),
            },
        )
        self.toasts.show_toast("Workspace Saved", f"Saved custom layout '{name}'.", "success")

    def restore_default_layout(self) -> None:
        self.apply_workspace_preset("standard")
        self.toasts.show_toast("Layout Restored", "Default Standard layout restored.", "info")

    def select_tool(self, tool_id: str, *, record_recent: bool = True) -> None:
        tool = self._tools.get(tool_id)
        if not tool:
            return
        if tool_id in self._tool_actions:
            self._tool_actions[tool_id].setChecked(True)
        self._mode_last_tool[self._active_mode] = tool_id
        self.tool_rail.set_active_tool(tool_id)
        if record_recent:
            self.tool_rail.record_recent_tool(tool_id)
        self.canvas.set_tool(tool)
        self.lbl_tool_name.setText(tool.name)
        while self.options_host_layout.count():
            item = self.options_host_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        opt_w = tool.build_options_widget()
        if opt_w is not None:
            self.options_host_layout.addWidget(opt_w)

        # Contextual adaptation: update Properties panel for active tool, or open Trace for TraceTool
        if hasattr(self.properties_panel, "set_active_tool"):
            self.properties_panel.set_active_tool(tool)
        if tool_id == "trace_tool":
            self._focus_inspector_panel("trace")
        elif self.inspector.isVisible() and self.inspector._active_top == "trace" and tool_id != "trace_tool":
            self.inspector.set_active_panel("properties", animate=True)

        self._sync_options_bar_visibility()

    # ------------------------------------------------------------------
    # Themes & Preferences Application
    # ------------------------------------------------------------------
    def _effective_theme_spec(self, base: theme.ThemeSpec, font_px_override: int | None = None) -> theme.ThemeSpec:
        p = self.prefs_mgr.prefs
        scaled_font = (
            font_px_override
            if font_px_override is not None
            else max(9, min(20, int(round(p.font_size * (p.ui_scale_percent / 100.0)))))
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
            opacity = 1.0 - (max(0, min(25, spec.transparency)) / 100.0) if not p.minimal_effects_mode else 1.0
            self.setWindowOpacity(opacity)
            self._update_brand_and_pill(spec)
            self.canvas.refresh_theme()
            self.home_screen.refresh()
            self.mode_bar.refresh_icons()
            self.tool_rail.update()
            if hasattr(self, "menu_themes"):
                self._populate_theme_menu(self.menu_themes)

        if animate:
            animations.crossfade_widget(self, _do, duration_ms=190)
        else:
            _do()

    def _update_brand_and_pill(self, spec: theme.ThemeSpec) -> None:
        self.btn_brand.setIcon(icons.icon("brand_laser", "accent"))

    def apply_theme(self, key: str, font_px: int = 12, *, animate: bool = False) -> None:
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
        self.canvas.show_hud = p.show_floating_hud
        self._sync_view_menu_actions()

        for ctrl in self.controllers:
            ctrl.history.max_steps = max(2, int(p.undo_history_limit))

        resolved_ws, cfg = preferences.resolve_workspace_preset(p.workspace_preset)
        self.btn_layout.setText(cfg.get("short", cfg["name"]))
        self.inspector.set_layers_collapsed(p.layers_drawer_collapsed)

        self._rebuild_toolbar()
        if hasattr(self, "_autosave_timer"):
            self._autosave_timer.setInterval(max(15, p.autosave_interval_sec) * 1000)

        base = self.theme_mgr.get(p.theme_key, system_dark=p.system_dark_theme, system_light=p.system_light_theme)
        eff = self._effective_theme_spec(base)
        self._apply_theme_spec(eff, animate=animate_theme)

    def open_theme_studio(self) -> None:
        p = self.prefs_mgr.prefs
        base = self.theme_mgr.get(p.theme_key, system_dark=p.system_dark_theme, system_light=p.system_light_theme)
        dlg = ThemeStudioDialog(
            base,
            on_live_preview=lambda spec: self._apply_theme_spec(spec, animate=False),
            parent=self,
        )
        if dlg.exec():
            chosen = dlg.result_theme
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
            self._apply_theme_spec(self._effective_theme_spec(chosen), animate=True)
            self.toasts.show_toast("Theme Applied", f"'{chosen.name}' is now active.", "success")
        else:
            self._apply_all_preferences(animate_theme=False)

    def _workspace_default_toolbar_tokens(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for mode in WORKSPACE_MODES:
            if mode.page_kind != "canvas" or not mode.tool_groups:
                continue
            toks: list[str] = []
            for grp in mode.tool_groups:
                if grp.get("separator"):
                    toks.append("---")
                else:
                    tools = grp.get("tools") or []
                    if tools:
                        toks.append(str(tools[0]))
            out[mode.id] = toks
        return out

    def open_toolbar_editor(self) -> None:
        p = self.prefs_mgr.prefs
        ws_defaults = self._workspace_default_toolbar_tokens()
        cur_ws = self._active_mode if self._active_mode in ws_defaults else None
        dlg = ToolbarEditorDialog(
            self._tool_catalog,
            p.toolbar_items,
            p.toolbar_display_mode,
            p.toolbar_icon_size,
            p.toolbar_button_size,
            on_live_apply=self._rebuild_toolbar,
            parent=self,
            workspace_mode=cur_ws,
            workspace_defaults=ws_defaults,
            workspace_custom=dict(p.workspace_toolbars or {}),
            favorite_tools=list(p.favorite_tools or []),
            show_previews=getattr(p, "show_tool_previews", True),
            show_recents=getattr(p, "show_recent_tools", True),
        )
        if dlg.exec():
            ext = dlg.extended_values()
            p.toolbar_items = ext["global_items"]
            p.workspace_toolbars = ext["workspace_toolbars"]
            p.favorite_tools = ext["favorite_tools"]
            p.show_tool_previews = ext["show_tool_previews"]
            p.show_recent_tools = ext["show_recent_tools"]
            p.toolbar_display_mode = ext["display_mode"]
            p.toolbar_icon_size = ext["icon_size"]
            p.toolbar_button_size = ext["button_size"]
            # Clear hidden-tool overrides for any workspace explicitly edited/reset via dialog
            if ext["scope"] != "global" and ext["scope"] in (p.workspace_hidden_tools or {}):
                ws_hidden = dict(p.workspace_hidden_tools)
                ws_hidden.pop(ext["scope"], None)
                p.workspace_hidden_tools = ws_hidden
            self.prefs_mgr.save(emit=False)
            self._rebuild_toolbar()
            self.toasts.show_toast("Toolbar Updated", "Custom toolbar layout saved.", "success")
        else:
            self._rebuild_toolbar()

    def preferences_dialog(self, section: int = 0) -> None:
        dlg = StudioPreferencesDialog(
            on_apply=lambda: self._apply_all_preferences(animate_theme=False),
            on_open_theme_studio=self.open_theme_studio,
            on_open_toolbar_editor=self.open_toolbar_editor,
            on_open_shortcuts=self.open_shortcut_manager,
            on_apply_workspace_preset=self.apply_workspace_preset,
            on_save_custom_workspace=self.save_custom_workspace,
            on_restore_default_layout=self.restore_default_layout,
            initial_section=section,
            parent=self,
        )
        dlg.exec()

    def _zoom_step(self, factor: float) -> None:
        base = self.canvas._target_zoom if getattr(self.canvas, "_zoom_anim_active", False) else self.canvas.zoom
        self.canvas.set_zoom(base * factor, animate=True)

    def _sync_view_menu_actions(self) -> None:
        if not hasattr(self, "_view_actions"):
            return
        for attr, act in self._view_actions.items():
            val = bool(getattr(self.canvas, attr, False))
            act.blockSignals(True)
            act.setChecked(val)
            act.blockSignals(False)

    def _on_eyedropper_sampled(self, hex_col: str) -> None:
        qc = QColor(hex_col)
        if not qc.isValid():
            return
        hex_norm = qc.name().lower()
        brush = self._tools.get("brush")
        if brush is not None and hasattr(brush, "color"):
            brush.color = hex_norm
        for tid, tool in self._tools.items():
            if hasattr(tool, "fill_color") and getattr(tool, "fill_color") is not None:
                tool.fill_color = hex_norm
            elif hasattr(tool, "stroke_color") and getattr(tool, "stroke_color") is not None:
                tool.stroke_color = hex_norm
        self.lbl_swatch.setVisible(True)
        self.lbl_swatch.setStyleSheet(
            f"background: {hex_norm}; border-radius: 3px; border: 1px solid {theme.current().border_strong};"
        )
        if hasattr(self, "properties_panel"):
            self.properties_panel.refresh()

    def _set_canvas_flag(self, attr: str, val: bool) -> None:
        setattr(self.canvas, attr, val)
        if hasattr(self.prefs_mgr.prefs, attr):
            setattr(self.prefs_mgr.prefs, attr, val)
            self.prefs_mgr.save(emit=False)
        self.canvas._sync_overlays()
        self.canvas.update()
        self._sync_view_menu_actions()

    def _toggle_floating_hud(self, val: bool) -> None:
        self.canvas.show_hud = val
        self.prefs_mgr.prefs.show_floating_hud = val
        self.prefs_mgr.save(emit=False)
        self.canvas._sync_overlays()
        self._sync_view_menu_actions()

    # ------------------------------------------------------------------
    # Multi-Document Management & Undo/Redo Sync
    # ------------------------------------------------------------------
    @property
    def active_controller(self) -> DocumentController | None:
        if 0 <= self._active_idx < len(self.controllers):
            return self.controllers[self._active_idx]
        return None

    @staticmethod
    def _autosave_key(ctrl: DocumentController) -> str:
        return f"{ctrl.doc.name}_{ctrl.doc.id}"

    def add_document(self, doc: Document, label: str = "Open") -> DocumentController:
        max_steps = max(2, int(self.prefs_mgr.prefs.undo_history_limit))
        ctrl = DocumentController(doc, label=label, max_history_steps=max_steps, parent=self)
        self.controllers.append(ctrl)
        self.doc_tabs.blockSignals(True)
        idx = self.doc_tabs.addTab(ctrl.title)
        close_btn = QToolButton()
        close_btn.setObjectName("Flat")
        close_btn.setIcon(icons.icon("close"))
        close_btn.setIconSize(QSize(11, 11))
        close_btn.setFixedSize(16, 16)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("Close Tab (Ctrl+W)")
        close_btn.clicked.connect(lambda _=False, c=ctrl: self.close_document(self.controllers.index(c)) if c in self.controllers else None)
        self.doc_tabs.setTabButton(idx, QTabBar.ButtonPosition.RightSide, close_btn)
        self.doc_tabs.setCurrentIndex(idx)
        self.doc_tabs.blockSignals(False)

        ctrl.dirtyChanged.connect(lambda _d, c=ctrl: self._refresh_tab_title(c))
        ctrl.titleChanged.connect(lambda _t, c=ctrl: self._refresh_tab_title(c))
        ctrl.historyChanged.connect(self._sync_undo_redo)
        ctrl.changed.connect(lambda c=ctrl: self._on_doc_changed(c))
        if self._workspace_id == "home":
            self.switch_workspace("design")
        self._set_active_index(idx)
        QTimer.singleShot(0, lambda: (self.canvas.fit_to_screen(animate=False), self.canvas._reposition_overlays()))
        return ctrl

    def _on_doc_changed(self, ctrl: DocumentController) -> None:
        if ctrl is self.active_controller:
            self.lbl_dims.setText(f"{ctrl.doc.width} × {ctrl.doc.height} px")

    def _refresh_tab_title(self, ctrl: DocumentController) -> None:
        if ctrl in self.controllers:
            idx = self.controllers.index(ctrl)
            self.doc_tabs.setTabText(idx, f"{ctrl.title}{' •' if ctrl.dirty else ''}")
        if ctrl is self.active_controller:
            self._sync_save_status()

    def _sync_save_status(self) -> None:
        ctrl = self.active_controller
        in_editor = self._workspace_id not in ("home", "convert", "export", "batch", "motion", "video")
        if ctrl is None or not in_editor:
            self.lbl_save_status.setVisible(False)
            self.btn_save_top.setEnabled(ctrl is not None)
            return
        self.btn_save_top.setEnabled(True)
        self.lbl_save_status.setVisible(True)
        if ctrl.dirty:
            self.lbl_save_status.setText("Unsaved")
            self.lbl_save_status.setObjectName("SaveStatusDirty")
        else:
            self.lbl_save_status.setText("Saved")
            self.lbl_save_status.setObjectName("SaveStatus")
        self.lbl_save_status.style().unpolish(self.lbl_save_status)
        self.lbl_save_status.style().polish(self.lbl_save_status)

    def _on_doc_tab_changed(self, idx: int) -> None:
        self._set_active_index(idx)

    def _on_doc_tab_moved(self, from_idx: int, to_idx: int) -> None:
        if not (0 <= from_idx < len(self.controllers) and 0 <= to_idx < len(self.controllers)):
            return
        ctrl = self.controllers.pop(from_idx)
        self.controllers.insert(to_idx, ctrl)
        self._active_idx = self.doc_tabs.currentIndex()

    def _on_doc_tab_clicked(self, idx: int) -> None:
        if idx >= 0 and self._workspace_id == "home":
            self.switch_workspace("design")

    def _sync_undo_redo(self) -> None:
        ctrl = self.active_controller
        if ctrl:
            can_u = ctrl.history.can_undo()
            can_r = ctrl.history.can_redo()
            self.btn_undo.setEnabled(can_u)
            self.btn_redo.setEnabled(can_r)
            if can_u and ctrl.history.index > 0:
                self.btn_undo.setToolTip(f"Undo: {ctrl.history.labels[ctrl.history.index]} (Ctrl+Z)")
            else:
                self.btn_undo.setToolTip("Undo (Ctrl+Z)")
            if can_r and ctrl.history.index + 1 < len(ctrl.history.labels):
                self.btn_redo.setToolTip(f"Redo: {ctrl.history.labels[ctrl.history.index + 1]} (Ctrl+Y)")
            else:
                self.btn_redo.setToolTip("Redo (Ctrl+Y)")
        else:
            self.btn_undo.setEnabled(False)
            self.btn_redo.setEnabled(False)

    def _set_active_index(self, idx: int) -> None:
        self._active_idx = idx
        ctrl = self.active_controller
        self.canvas.set_controller(ctrl, fit=True)
        for panel in (
            self.photo_panel,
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
        self.convert_workspace.set_controller(ctrl)
        if hasattr(self, "motion_workspace") and self._workspace_id == "motion":
            self.motion_workspace.set_controller(ctrl)
        if hasattr(self, "video_workspace") and self._workspace_id == "video":
            self.video_workspace.set_controller(ctrl)
        self._sync_undo_redo()
        self._sync_save_status()
        self.lbl_cursor.setText("")
        self.lbl_swatch.setVisible(False)
        if ctrl:
            self.lbl_dims.setText(f"{ctrl.doc.width} × {ctrl.doc.height} px")
        else:
            self.lbl_dims.setText("")

    def close_document(self, idx: int) -> bool:
        if not (0 <= idx < len(self.controllers)):
            return False
        ctrl = self.controllers[idx]
        if ctrl.dirty:
            res = QMessageBox.question(
                self,
                "Unsaved Changes",
                f"Save changes to '{ctrl.title}' before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if res == QMessageBox.StandardButton.Cancel:
                return False
            if res == QMessageBox.StandardButton.Save:
                self.doc_tabs.setCurrentIndex(idx)
                self._set_active_index(idx)
                if not self.save_current_project():
                    return False
        clear_autosave(self._autosave_key(ctrl))
        self.controllers.pop(idx)
        self.doc_tabs.blockSignals(True)
        self.doc_tabs.removeTab(idx)
        next_idx = self.doc_tabs.currentIndex()
        self.doc_tabs.blockSignals(False)
        self._set_active_index(next_idx)
        try:
            ctrl.disconnect()
        except Exception:
            pass
        ctrl.deleteLater()
        return True

    # ------------------------------------------------------------------
    # Canvas Quick Contextual Bar Actions
    # ------------------------------------------------------------------
    def _on_canvas_quick_action(self, action: str) -> None:
        if action == "align_center":
            ctrl = self.active_controller
            shapes = self.properties_panel._editable_selected()
            if ctrl and shapes:
                from PyQt6.QtCore import QRectF
                from lasercraft.vector.ops import align_shapes

                ref = QRectF(0, 0, ctrl.doc.width, ctrl.doc.height) if len(shapes) == 1 else None
                with ctrl.edit("Center on Canvas", structure=False):
                    align_shapes(shapes, "hcenter", ref)
                    align_shapes(shapes, "vcenter", ref)
        elif action == "flip_h":
            self.properties_panel._mirror(True)
        elif action == "rotate_cw":
            self.properties_panel._rotate(90)
        elif action == "duplicate":
            self.properties_panel._duplicate_shapes()
        elif action == "group":
            self.properties_panel._group_shapes()
        elif action == "delete":
            ctrl = self.active_controller
            if ctrl and self.canvas.selected_shape_ids:
                want = set(self.canvas.selected_shape_ids)
                with ctrl.edit("Delete Selected Shapes"):
                    for lyr in ctrl.doc.all_layers():
                        if isinstance(lyr, VectorLayer) and not ctrl.doc.is_effectively_locked(lyr):
                            lyr.shapes = [s for s in lyr.shapes if s.id not in want]
                self.canvas.set_selected_shapes([])
        elif action == "sel_invert":
            self.cutout_panel._mod_sel("invert")
        elif action == "sel_feather":
            self.cutout_panel._mod_sel("feather")
        elif action == "sel_keep":
            self.cutout_panel._apply_sel_cutout(True)
        elif action == "sel_delete":
            self.cutout_panel._apply_sel_cutout(False)
        elif action == "sel_expand":
            self.cutout_panel._mod_sel("expand")
        elif action == "sel_contract":
            self.cutout_panel._mod_sel("contract")
        elif action == "sel_subject":
            self.cutout_panel._select_subject()
        elif action == "sel_clear":
            self._deselect()
        elif action == "open_cutout":
            self.switch_workspace("cutout")
        elif action == "open_adjust":
            self._focus_inspector_panel("adjustments")
        elif action == "open_trace":
            if self.active_controller is not None:
                self.open_trace_studio()
            else:
                self.switch_workspace("trace")
        elif action == "open_enhance":
            self.switch_workspace("enhance")
        elif action == "open_laser":
            self.switch_workspace("laser")
        elif action == "resize_image":
            self.resize_image_dialog()
        elif action == "auto_trim":
            self.auto_trim_active()
        elif action == "rotate_raster_cw":
            self._transform_raster("rot_cw")
        elif action == "flip_raster_h":
            self._transform_raster("flip_h")
        elif action == "select_crop":
            self.select_tool("crop")
        elif action == "select_rect_tool":
            self.select_tool("vec_rect")

    def _on_toolbar_action(self, act_id: str) -> None:
        """Execute contextual workspace quick-action buttons from the left tool rail."""
        if act_id == "act:cutout":
            self.switch_workspace("cutout")
        elif act_id == "act:adjust":
            self._set_inspector_visible(True)
            if self._active_mode == "photo":
                self.inspector.set_active_panel("photo", animate=True)
                self.photo_panel.refresh()
            else:
                self._focus_inspector_panel("adjustments")
        elif act_id == "act:compare":
            self.photo_panel.chk_compare.setChecked(not self.photo_panel.chk_compare.isChecked())
            self.tool_rail.set_action_checked("act:compare", self.photo_panel.chk_compare.isChecked())
        elif act_id == "act:fill_stroke":
            self._set_inspector_visible(True)
            self.inspector.set_active_panel("properties", animate=True)
            self.properties_panel.refresh()
        elif act_id in ("act:trace_bw", "act:trace_color", "act:trace_center", "act:trace_preview"):
            self._set_inspector_visible(True)
            self.inspector.set_active_panel("trace", animate=True)
            mode_map = {
                "act:trace_bw": "silhouette",
                "act:trace_color": "multicolor",
                "act:trace_center": "centerline",
            }
            target_mode = mode_map.get(act_id)
            if target_mode:
                idx = self.trace_panel.cmb_mode.findData(target_mode)
                if idx >= 0:
                    self.trace_panel.cmb_mode.setCurrentIndex(idx)
            self.trace_panel._preview_trace()
        elif act_id == "act:laser_import":
            self.import_image_as_layer()
        elif act_id == "act:laser_ops":
            self._set_inspector_visible(True)
            self.inspector.set_active_panel("laser", animate=True)
            self.laser_panel.ops_widget.refresh()
        elif act_id == "act:laser_opt":
            self._set_inspector_visible(True)
            self.inspector.set_active_panel("laser", animate=True)
            self.laser_panel._run_optimize()
        elif act_id == "act:laser_check":
            self._set_inspector_visible(True)
            self.inspector.set_active_panel("laser", animate=True)
            self.laser_panel._run_validate()

    # ------------------------------------------------------------------
    # File Operations & Sample Artwork
    # ------------------------------------------------------------------
    def _create_preset_document(self, name: str, w: int, h: int, dpi: int) -> None:
        doc = Document(w, h, name=name)
        doc.dpi = float(dpi)
        doc.add_layer(VectorLayer(name="Vector Layer 1"))
        self.add_document(doc, label=f"New {name}")

    def load_sample_artwork(self) -> None:
        """Create a crisp built-in multi-layer raster + vector laser coaster demo project."""
        w, h = 960, 660
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        # Subtle warm studio slate radial backdrop
        dx = (xx - w / 2.0) / (w * 0.55)
        dy = (yy - h / 2.0) / (h * 0.55)
        dist = np.clip(np.sqrt(dx * dx + dy * dy), 0.0, 1.4)
        r = np.clip(32 + 26 * (1.0 - dist * 0.65) + 12 * np.sin(xx / 90.0), 0, 255).astype(np.uint8)
        g = np.clip(34 + 24 * (1.0 - dist * 0.65) + 8 * np.cos(yy / 110.0), 0, 255).astype(np.uint8)
        b = np.clip(46 + 38 * (1.0 - dist * 0.55), 0, 255).astype(np.uint8)
        a = np.full((h, w), 255, dtype=np.uint8)
        rgba = np.stack([r, g, b, a], axis=-1)

        doc = Document(w, h, name="Laser_Emblem_Studio")
        doc.add_layer(RasterLayer(name="Brushed Slate Base", image=rgba))

        vl = VectorLayer(name="Laser Cut & Engrave")
        vl.shapes.append(EllipseShape(cx=480, cy=330, rx=225, ry=225, name="Outer Cut Ring", style=Style(fill=None, stroke="#ef4444", stroke_width=2.5)))
        vl.shapes.append(EllipseShape(cx=480, cy=330, rx=196, ry=196, name="Score Ring", style=Style(fill=None, stroke="#38bdf8", stroke_width=1.6)))
        vl.shapes.append(StarShape(cx=480, cy=330, outer=158, inner=76, points_count=6, name="Precision Star", style=Style(fill="#f59e0b", stroke="#fde68a", stroke_width=2.0, opacity=0.85)))
        vl.shapes.append(RectShape(x=312, y=286, w=336, h=88, rx=14, name="Banner Plate", style=Style(fill="#14161f", stroke="#f59e0b", stroke_width=2.2, opacity=0.95)))
        vl.shapes.append(TextShape(x=358, y=344, text="LASERCRAFT", font_size=36, bold=True, name="Studio Title", style=Style(fill="#f8fafc", stroke=None)))
        doc.add_layer(vl)

        self.add_document(doc, label="Sample Design")
        self.canvas.set_selected_shapes([vl.shapes[2].id])
        self.toasts.show_toast("Sample Loaded", "Explore vector nodes, layers, and Laser Workshop tools.", "info")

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

    def open_project_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open LaserCraft Project",
            os.path.expanduser("~"),
            f"LaserCraft Project (*{PROJECT_EXTENSION});;All Files (*)",
        )
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext == PROJECT_EXTENSION:
                doc = load_project(path)
                self.add_document(doc, label=f"Open: {os.path.basename(path)}")
                saved_mode = getattr(doc, "active_mode", "")
                if saved_mode in MODE_BY_ID and saved_mode != self._active_mode:
                    self.switch_workspace(saved_mode)
                self.prefs_mgr.add_recent_file(path)
                self.status_msg.setText(f"Opened project: {path}")
                return
            if ext == ".dxf":
                from lasercraft.vector.exporters import import_dxf

                w, h, vlayers = import_dxf(path)
                doc = Document(max(1, int(round(w))), max(1, int(round(h))), name=os.path.splitext(os.path.basename(path))[0])
                doc.source_path = path
                for vl in vlayers:
                    doc.add_layer(vl)
                self.add_document(doc, label=f"Import DXF: {os.path.basename(path)}")
                self.prefs_mgr.add_recent_file(path)
                self.status_msg.setText(f"Imported editable DXF ({len(vlayers)} layer(s)): {os.path.basename(path)}")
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

    def save_current_project(self) -> bool:
        ctrl = self.active_controller
        if not ctrl:
            return False
        if not ctrl.doc.project_path:
            return self.save_project_as()
        try:
            ctrl.doc.active_mode = self._active_mode
            save_project(ctrl.doc, ctrl.doc.project_path)
            ctrl.mark_saved()
            clear_autosave(self._autosave_key(ctrl))
            self.prefs_mgr.add_recent_file(ctrl.doc.project_path)
            self.status_msg.setText(f"Saved project: {ctrl.doc.project_path}")
            self.toasts.show_toast("Project Saved", os.path.basename(ctrl.doc.project_path), "success")
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))
            return False

    def save_project_as(self) -> bool:
        ctrl = self.active_controller
        if not ctrl:
            return False
        default = os.path.expanduser(f"~/{ctrl.doc.name}{PROJECT_EXTENSION}")
        path, _ = QFileDialog.getSaveFileName(self, "Save LaserCraft Project", default, f"LaserCraft Project (*{PROJECT_EXTENSION})")
        if not path:
            return False
        if not path.lower().endswith(PROJECT_EXTENSION):
            path += PROJECT_EXTENSION
        old_path = ctrl.doc.project_path
        ctrl.doc.project_path = path
        if not self.save_current_project():
            ctrl.doc.project_path = old_path
            return False
        return True

    def export_dialog(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            self.toasts.show_toast("No Document Open", "Open or create a canvas before exporting.", "warning")
            return
        comp = ctrl.doc.composite()
        vlayers = ctrl.doc.visible_vector_layers(unlocked_only=False)
        svg_str = None
        if vlayers:
            from lasercraft.vector.svg_io import export_svg

            svg_str = export_svg(ctrl.doc.width, ctrl.doc.height, vlayers, dpi=ctrl.doc.dpi)
        default_dir = os.path.dirname(ctrl.doc.source_path) if ctrl.doc.source_path else os.path.expanduser("~")
        dlg = ExportDialog(
            comp,
            ctrl.doc.name,
            default_dir,
            metadata=ctrl.doc.metadata,
            svg_content=svg_str,
            vector_layers=vlayers,
            parent=self,
        )
        if dlg.exec() and dlg.exported_path:
            self.status_msg.setText(f"Exported: {dlg.exported_path}")
            self.toasts.show_toast("Export Complete", os.path.basename(dlg.exported_path), "success")

    # ------------------------------------------------------------------
    # Image & Selection Operations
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
        if not lyr or ctrl.doc.is_effectively_locked(lyr):
            return
        dlg = RotateStraightenDialog(self)
        if dlg.exec():
            from lasercraft.raster.transforms import rotate_angle, straighten

            ang = dlg.sp_angle.value()
            res = straighten(lyr.rendered(), ang) if dlg.chk_crop.isChecked() else rotate_angle(lyr.rendered(), ang)
            with ctrl.edit(f"Rotate {ang:.1f}°"):
                lyr.image = res
                lyr.mask = None
                lyr.adjustments.clear()
                if len(ctrl.doc.layers) == 1:
                    ctrl.doc.height, ctrl.doc.width = res.shape[:2]
                    ctrl.doc.selection = None

    def _transform_raster(self, op: str) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        lyr = ctrl.doc.active_raster()
        if not lyr or ctrl.doc.is_effectively_locked(lyr):
            return
        from lasercraft.raster.transforms import flip, rotate_90

        src = lyr.rendered()
        op_fn = {
            "rot_cw": lambda a: rotate_90(a, 3),
            "rot_ccw": lambda a: rotate_90(a, 1),
            "flip_h": lambda a: flip(a, True),
            "flip_v": lambda a: flip(a, False),
        }[op]
        res = op_fn(src)
        with ctrl.edit(f"Transform ({op})"):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()
            if len(ctrl.doc.layers) == 1:
                ctrl.doc.height, ctrl.doc.width = res.shape[:2]
                ctrl.doc.selection = None

    def auto_trim_active(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        lyr = ctrl.doc.active_raster()
        if not lyr or ctrl.doc.is_effectively_locked(lyr):
            return
        from lasercraft.raster.transforms import auto_trim_transparent

        res = auto_trim_transparent(lyr.rendered(), padding=6)
        with ctrl.edit("Auto-Trim Transparent"):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()
            if len(ctrl.doc.layers) == 1:
                ctrl.doc.height, ctrl.doc.width = res.shape[:2]
                ctrl.doc.selection = None
                lyr.x = lyr.y = 0
        self.canvas.fit_to_screen(animate=True)

    def _select_all(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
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
    # Responsive Adaptation, Status, Autosave & Persistence
    # ------------------------------------------------------------------
    def _apply_responsive_layout(self) -> None:
        w = self.width()
        if hasattr(self, "mode_bar"):
            self.mode_bar.set_compact(w < 1020)
        is_compact = w < 1040
        if is_compact != self._compact_mode:
            self._compact_mode = is_compact
            if is_compact:
                self.lbl_save_status.setVisible(False)
                self.btn_cmd_search.setText("")
            else:
                self._sync_save_status()
                cmd_sc = self.shortcuts.display_for("app.command_palette") if hasattr(self, "shortcuts") else "Ctrl+Shift+P"
                self.btn_cmd_search.setText(f"Search  {cmd_sc}")
        if w < 960 and self.inspector.isVisible():
            self.inspector.set_layers_collapsed(True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_layout()
        if hasattr(self, "toasts"):
            self.toasts.reposition()

    def _on_zoom_changed(self, z: float) -> None:
        pass

    def _on_cursor_moved(self, x: int, y: int, rgba: tuple) -> None:
        r, g, b, a = rgba
        self.lbl_cursor.setText(f"{x}, {y}")
        self.lbl_swatch.setVisible(True)
        self.lbl_swatch.setStyleSheet(
            f"background: rgba({r},{g},{b},{a}); border-radius: 3px; border: 1px solid {theme.current().border_strong};"
        )

    def _run_autosave(self) -> None:
        for ctrl in self.controllers:
            if ctrl.dirty:
                try:
                    write_autosave(ctrl.doc, self._autosave_key(ctrl))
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
                    ctrl = self.add_document(doc, label="Recovered")
                    ctrl.mark_dirty()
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
            "<p>Precision Creative Studio for Raster Editing, Vector Design &amp; Laser Fabrication.</p>"
            "<p>Offline-first · Theme Studio &amp; Mixer · PyQt6 · OpenCV · BRIA RMBG-1.4 · VTracer</p>",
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

            msg = f"A new version of {APP_NAME} is available!\n\nInstalled: v{info.current_version}\nLatest: v{info.latest_version}\n"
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

    def _restore_layout(self) -> None:
        g = self.settings.value("ui/v2_geometry")
        if g is not None:
            self.restoreGeometry(g)
        iw = self.prefs_mgr.prefs.inspector_width
        self.editor_splitter.setSizes([max(500, self.width() - iw), iw])

    def open_trace_studio(self, initial_mode: str | None = None, modal: bool = False):
        """Launch the dedicated Trace Studio window for the active raster layer or document."""
        ctrl = self.active_controller
        if ctrl is None:
            self.status_msg.setText("Open or import an image first to launch Trace Studio.")
            return None

        doc = ctrl.doc
        active = doc.active_layer
        src_layer: RasterLayer | None = active if isinstance(active, RasterLayer) else None
        if src_layer is None:
            rasters = [lyr for lyr in doc.all_layers() if isinstance(lyr, RasterLayer) and doc.is_effectively_visible(lyr)]
            if rasters:
                src_layer = rasters[-1]

        if src_layer is not None:
            src_name = src_layer.name or doc.name
            src_id = src_layer.id
            lh, lw = src_layer.image.shape[:2]
            ox, oy = int(round(src_layer.x)), int(round(src_layer.y))
            if ox == 0 and oy == 0 and lw == doc.width and lh == doc.height:
                rgba = src_layer.image.copy()
            else:
                rgba = np.zeros((doc.height, doc.width, 4), dtype=np.uint8)
                dx0 = max(0, ox)
                dy0 = max(0, oy)
                sx0 = max(0, -ox)
                sy0 = max(0, -oy)
                cw = min(doc.width - dx0, lw - sx0)
                ch = min(doc.height - dy0, lh - sy0)
                if cw > 0 and ch > 0:
                    rgba[dy0 : dy0 + ch, dx0 : dx0 + cw] = src_layer.image[sy0 : sy0 + ch, sx0 : sx0 + cw]
        else:
            src_name = doc.name
            src_id = None
            rgba = doc.composite()

        if self._trace_studio is not None:
            try:
                self._trace_studio.close()
            except Exception:
                pass
            self._trace_studio = None

        from lasercraft.ui.trace_studio import TraceStudioDialog

        studio = TraceStudioDialog(
            rgba,
            source_name=src_name,
            source_layer_id=src_id,
            controller=ctrl,
            tasks=self.tasks,
            dpi=doc.dpi,
            initial_mode=initial_mode,
            parent=self,
        )

        def _on_applied(new_layers: list, res_mode: str, open_in_laser: bool) -> None:
            self.canvas.set_overlay_image(None)
            self.canvas.update()
            self.layers_panel.refresh()
            self.properties_panel.refresh()
            self.history_panel.refresh()
            total_paths = sum(len(l.shapes) for l in new_layers)
            self.status_msg.setText(f"Trace Studio applied {total_paths} vector path(s) ({res_mode}).")
            if open_in_laser:
                self.send_to_workspace("laser")

        def _on_closed(*_args) -> None:
            if self._trace_studio is studio:
                self._trace_studio = None

        studio.traceApplied.connect(_on_applied)
        studio.finished.connect(_on_closed)
        self._trace_studio = studio
        if modal:
            studio.exec()
        else:
            studio.show()
            studio.raise_()
            studio.activateWindow()
        return studio

    def closeEvent(self, event) -> None:
        if getattr(self, "_trace_studio", None) is not None:
            try:
                self._trace_studio.close()
            except Exception:
                pass
            self._trace_studio = None
        if hasattr(self, "_autosave_timer"):
            self._autosave_timer.stop()
        if hasattr(self, "motion_workspace"):
            self.motion_workspace.stop_play()
        if hasattr(self, "video_workspace"):
            self.video_workspace.shutdown()

        for ctrl in list(self.controllers):
            if ctrl.dirty:
                res = QMessageBox.question(
                    self,
                    "Unsaved Changes",
                    f"Save changes to '{ctrl.title}' before quitting?",
                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                )
                if res == QMessageBox.StandardButton.Cancel:
                    event.ignore()
                    if hasattr(self, "_autosave_timer"):
                        self._autosave_timer.start()
                    return
                if res == QMessageBox.StandardButton.Save:
                    idx = self.controllers.index(ctrl)
                    self.doc_tabs.setCurrentIndex(idx)
                    self._set_active_index(idx)
                    if not self.save_current_project():
                        event.ignore()
                        if hasattr(self, "_autosave_timer"):
                            self._autosave_timer.start()
                        return

        self.settings.setValue("ui/v2_geometry", self.saveGeometry())
        self._save_mode_layout(self._active_mode)
        sizes = self.editor_splitter.sizes()
        if len(sizes) == 2 and sizes[1] >= 240:
            self.prefs_mgr.prefs.inspector_width = sizes[1]
        isizes = self.inspector.splitter.sizes()
        if len(isizes) == 2 and not self.inspector._layers_collapsed and isizes[1] >= 120:
            self.prefs_mgr.prefs.layers_drawer_height = isizes[1]
        self.prefs_mgr.prefs.layers_drawer_collapsed = self.inspector._layers_collapsed
        self.prefs_mgr.save(emit=False)
        for ctrl in self.controllers:
            clear_autosave(self._autosave_key(ctrl))
        self.tasks.shutdown()
        if hasattr(self, "shortcuts"):
            self.shortcuts.uninstall()
        super().closeEvent(event)
