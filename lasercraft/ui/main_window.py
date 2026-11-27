"""LaserCraft Studio 2.0 — Main Application Window."""

from __future__ import annotations

import os
from typing import Callable

from PyQt6.QtCore import QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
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
from lasercraft.ui import icons, theme
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.dialogs import (
    ExportDialog,
    NewDocumentDialog,
    PreferencesDialog,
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


class LaserCraftWindow(QMainWindow):
    """Main studio window supporting multi-document tabs, workspaces, docks, and tools."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1500, 920)
        self.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
        )

        self.settings = QSettings(ORG_NAME, "Studio2")
        self._theme_key: str = str(self.settings.value("ui/theme", theme.DEFAULT_THEME))
        self._font_px: int = int(self.settings.value("ui/font_px", 12))
        self._grid_spacing: int = int(self.settings.value("ui/grid_spacing", 32))

        self.tasks = TaskManager(self)
        self.controllers: list[DocumentController] = []
        self._active_idx: int = -1
        self._tools: dict[str, CanvasTool] = {}
        self._tool_actions: dict[str, QAction] = {}
        self._workspace_id: str = "design"

        self._build_ui()
        self._build_tools()
        self._build_docks()
        self._build_menus()
        self._build_status_bar()
        self._bind_tasks()

        self.apply_theme(self._theme_key, self._font_px)
        self._restore_layout()
        self.switch_workspace("design")

        # Periodic autosave every 90 seconds
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(90_000)
        self._autosave_timer.timeout.connect(self._run_autosave)
        self._autosave_timer.start()

        QTimer.singleShot(200, self._check_recovery)
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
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

        # Workspace Switcher Bar
        ws_bar = QWidget()
        ws_bar.setObjectName("WorkspaceBar")
        ws_lay = QHBoxLayout(ws_bar)
        ws_lay.setContentsMargins(8, 0, 8, 0)
        ws_lay.setSpacing(2)

        self._ws_group = QButtonGroup(self)
        self._ws_group.setExclusive(True)
        self._ws_buttons: dict[str, QToolButton] = {}
        for wid, label, ic in (
            ("design", "Design & Vector", "ws_design"),
            ("cutout", "Cutout & BG", "ws_cutout"),
            ("enhance", "Enhance & AI", "ws_enhance"),
            ("laser", "Trace & Laser", "ws_laser"),
            ("batch", "Batch Converter", "ws_batch"),
        ):
            b = QToolButton()
            b.setObjectName("WorkspaceTab")
            b.setText(label)
            b.setIcon(icons.icon(ic))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, w=wid: self.switch_workspace(w))
            self._ws_group.addButton(b)
            self._ws_buttons[wid] = b
            ws_lay.addWidget(b)

        ws_lay.addStretch(1)

        # Quick header actions
        btn_open = QPushButton("Open")
        btn_open.setIcon(icons.icon("open"))
        btn_open.clicked.connect(self.open_file_dialog)
        ws_lay.addWidget(btn_open)

        btn_export = QPushButton("Export")
        btn_export.setObjectName("Primary")
        btn_export.setIcon(icons.icon("export", "#ffffff"))
        btn_export.clicked.connect(self.export_dialog)
        ws_lay.addWidget(btn_export)
        root.addWidget(ws_bar)

        # Stacked main view: Index 0 = Studio Canvas + Document Tabs; Index 1 = Batch Workspace
        self.main_stack = QStackedWidget()

        editor_page = QWidget()
        ed_lay = QVBoxLayout(editor_page)
        ed_lay.setContentsMargins(0, 0, 0, 0)
        ed_lay.setSpacing(0)

        # Document Tab Bar
        self.doc_tabs = QTabBar()
        self.doc_tabs.setObjectName("DocTabs")
        self.doc_tabs.setTabsClosable(True)
        self.doc_tabs.setMovable(True)
        self.doc_tabs.setExpanding(False)
        self.doc_tabs.currentChanged.connect(self._on_doc_tab_changed)
        self.doc_tabs.tabCloseRequested.connect(self.close_document)
        ed_lay.addWidget(self.doc_tabs)

        # Contextual Tool Options Bar
        self.options_bar = QToolBar("Tool Options")
        self.options_bar.setObjectName("OptionsBar")
        self.options_bar.setMovable(False)
        self.options_bar.setFixedHeight(36)
        self.lbl_tool_name = QLabel("Select")
        self.lbl_tool_name.setStyleSheet("font-weight: 600; padding: 0 8px;")
        self.options_bar.addWidget(self.lbl_tool_name)
        self.options_bar.addSeparator()
        self.options_host = QWidget()
        self.options_host_layout = QHBoxLayout(self.options_host)
        self.options_host_layout.setContentsMargins(4, 0, 4, 0)
        self.options_bar.addWidget(self.options_host)
        ed_lay.addWidget(self.options_bar)

        # Central Interactive Canvas
        self.canvas = StudioCanvas()
        self.canvas.grid_spacing = self._grid_spacing
        self.canvas.fileDropped.connect(self.open_path)
        self.canvas.emptyClicked.connect(self.open_file_dialog)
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
        self.tools_bar.setIconSize(QSize(20, 20))
        self.tools_bar.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.tools_bar)

        tool_classes = [
            VectorSelectTool, NodeEditTool, HandTool, ZoomTool,
            None,
            MoveLayerTool, RectSelectTool, EllipseSelectTool, LassoSelectTool, PolygonSelectTool,
            MagicWandTool, ObjectSelectTool, BrushSelectTool,
            None,
            BrushTool, EraserTool, CropTool, EyedropperTool,
            None,
            PenTool, FreehandTool, LineTool, RectTool, EllipseTool, PolygonTool, StarTool, TextTool,
        ]
        act_group = QActionGroup(self)
        act_group.setExclusive(True)
        for cls in tool_classes:
            if cls is None:
                self.tools_bar.addSeparator()
                continue
            tool = cls(self.canvas)
            tool.statusMessage.connect(lambda m: self.status_msg.setText(m))
            self._tools[tool.id] = tool
            act = QAction(icons.icon(tool.icon_name), tool.name, self)
            act.setCheckable(True)
            act.setToolTip(tool.tooltip or tool.name)
            act.triggered.connect(lambda _=False, tid=tool.id: self.select_tool(tid))
            act_group.addAction(act)
            self.tools_bar.addAction(act)
            self._tool_actions[tool.id] = act
            if tool.shortcut:
                QShortcut(QKeySequence(tool.shortcut), self.canvas, activated=lambda tid=tool.id: self.select_tool(tid))

        self.select_tool("vec_select")

    def _build_docks(self) -> None:
        def _dock(title: str, obj_name: str, widget: QWidget) -> QDockWidget:
            d = QDockWidget(title, self)
            d.setObjectName(obj_name)
            d.setWidget(widget)
            d.setMinimumWidth(285)
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d)
            return d

        self.properties_panel = PropertiesPanel(self.canvas)
        self.adjustments_panel = AdjustmentsPanel()
        self.cutout_panel = CutoutPanel(self.canvas, self.tasks)
        self.enhance_panel = EnhancePanel(self.tasks)
        self.trace_panel = TracePanel(self.canvas, self.tasks)
        self.laser_panel = LaserPanel(self.canvas)
        self.layers_panel = LayersPanel()
        self.history_panel = HistoryPanel()

        self.dock_props = _dock("Properties", "DockProperties", self.properties_panel)
        self.dock_adj = _dock("Adjustments", "DockAdjustments", self.adjustments_panel)
        self.dock_cutout = _dock("Cutout & BG", "DockCutout", self.cutout_panel)
        self.dock_enhance = _dock("Enhance & AI", "DockEnhance", self.enhance_panel)
        self.dock_trace = _dock("Vector Trace", "DockTrace", self.trace_panel)
        self.dock_laser = _dock("Laser Tools", "DockLaser", self.laser_panel)
        self.dock_layers = _dock("Layers", "DockLayers", self.layers_panel)
        self.dock_history = _dock("History", "DockHistory", self.history_panel)

        # Group top inspector docks as tabs, and stack Layers + History below them
        self.tabifyDockWidget(self.dock_props, self.dock_adj)
        self.tabifyDockWidget(self.dock_adj, self.dock_cutout)
        self.tabifyDockWidget(self.dock_cutout, self.dock_enhance)
        self.tabifyDockWidget(self.dock_enhance, self.dock_trace)
        self.tabifyDockWidget(self.dock_trace, self.dock_laser)
        self.splitDockWidget(self.dock_props, self.dock_layers, Qt.Orientation.Vertical)
        self.tabifyDockWidget(self.dock_layers, self.dock_history)
        self.dock_props.raise_()
        self.dock_layers.raise_()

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
        self._act(m_sel, "Invert Selection", "Ctrl+Shift+I", "selection_invert", lambda: self.cutout_panel._mod_sel("invert"))
        self._act(m_sel, "Select Subject (AI)", None, "subject", self.cutout_panel._select_subject)

        # View
        m_view = mb.addMenu("&View")
        self._act(m_view, "Zoom In", "Ctrl+=", "zoom_in", lambda: self.canvas.set_zoom(self.canvas.zoom * 1.25))
        self._act(m_view, "Zoom Out", "Ctrl+-", "zoom_out", lambda: self.canvas.set_zoom(self.canvas.zoom / 1.25))
        self._act(m_view, "Fit to Screen", "Ctrl+0", "fit", self.canvas.fit_to_screen)
        self._act(m_view, "Actual Size (100%)", "Ctrl+1", "actual_size", lambda: self.canvas.set_zoom(1.0))
        self._act(m_view, "Fit Selection", "Ctrl+2", "fit", self.canvas.fit_selection)
        m_view.addSeparator()
        self._toggle_act(m_view, "Show Rulers", "Ctrl+R", self.canvas.show_rulers, lambda v: self._set_canvas_flag("show_rulers", v))
        self._toggle_act(m_view, "Show Grid", "Ctrl+'", self.canvas.show_grid, lambda v: self._set_canvas_flag("show_grid", v))
        self._toggle_act(m_view, "Show Guides", "Ctrl+;", self.canvas.show_guides, lambda v: self._set_canvas_flag("show_guides", v))
        self._toggle_act(m_view, "Snap to Grid", None, self.canvas.snap_to_grid, lambda v: self._set_canvas_flag("snap_to_grid", v))
        self._toggle_act(m_view, "Snap to Objects", None, self.canvas.snap_to_objects, lambda v: self._set_canvas_flag("snap_to_objects", v))

        # Workspace & Panels
        m_ws = mb.addMenu("&Workspace")
        for d in (self.dock_props, self.dock_adj, self.dock_cutout, self.dock_enhance,
                  self.dock_trace, self.dock_laser, self.dock_layers, self.dock_history):
            m_ws.addAction(d.toggleViewAction())
        m_ws.addSeparator()
        for k, pal in theme.THEMES.items():
            self._act(m_ws, f"Theme: {pal.name}", None, "theme", lambda tk=k: self.apply_theme(tk, self._font_px))

        # Help & Updates
        m_help = mb.addMenu("&Help")
        self._act(m_help, "Check for Updates...", None, "download", lambda: self.check_updates(silent=False))
        self._act(m_help, f"About {APP_NAME}", None, "info", self._show_about)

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

        self.btn_cancel_task = QPushButton("Cancel")
        self.btn_cancel_task.setVisible(False)
        self.btn_cancel_task.clicked.connect(self.tasks.cancel_all)
        sb.addPermanentWidget(self.btn_cancel_task)

        self.lbl_dims = QLabel("—")
        sb.addPermanentWidget(self.lbl_dims)
        self.lbl_zoom = QLabel("100%")
        sb.addPermanentWidget(self.lbl_zoom)
        self.lbl_cursor = QLabel("X: —  Y: —  RGBA: —")
        self.lbl_cursor.setStyleSheet("font-family: monospace;")
        sb.addPermanentWidget(self.lbl_cursor)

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
    # Workspaces, Themes & Tools
    # ------------------------------------------------------------------
    def switch_workspace(self, wid: str) -> None:
        self._workspace_id = wid
        if wid in self._ws_buttons:
            self._ws_buttons[wid].setChecked(True)
        is_batch = wid == "batch"
        self.main_stack.setCurrentIndex(1 if is_batch else 0)
        self.tools_bar.setVisible(not is_batch)
        for d in (self.dock_props, self.dock_adj, self.dock_cutout, self.dock_enhance,
                  self.dock_trace, self.dock_laser, self.dock_layers, self.dock_history):
            d.setVisible(not is_batch)
        if not is_batch:
            focus = {
                "design": self.dock_props,
                "cutout": self.dock_cutout,
                "enhance": self.dock_enhance,
                "laser": self.dock_laser,
            }.get(wid, self.dock_props)
            focus.raise_()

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

    def apply_theme(self, key: str, font_px: int = 12) -> None:
        self._theme_key = key
        self._font_px = font_px
        pal = theme.set_current(key)
        icons.clear_cache()
        self.setStyleSheet(theme.build_stylesheet(pal, font_px))
        self.settings.setValue("ui/theme", key)
        self.settings.setValue("ui/font_px", font_px)
        self.canvas.update()

    def _set_canvas_flag(self, attr: str, val: bool) -> None:
        setattr(self.canvas, attr, val)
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
        ctrl.dirtyChanged.connect(lambda _d, c=ctrl: self._refresh_tab_title(c))
        ctrl.titleChanged.connect(lambda _t, c=ctrl: self._refresh_tab_title(c))
        self.doc_tabs.setCurrentIndex(idx)
        self._set_active_index(idx)
        return ctrl

    def _refresh_tab_title(self, ctrl: DocumentController) -> None:
        if ctrl in self.controllers:
            idx = self.controllers.index(ctrl)
            self.doc_tabs.setTabText(idx, f"{ctrl.title}{'*' if ctrl.dirty else ''}")

    def _on_doc_tab_changed(self, idx: int) -> None:
        self._set_active_index(idx)

    def _set_active_index(self, idx: int) -> None:
        self._active_idx = idx
        ctrl = self.active_controller
        self.canvas.set_controller(ctrl, fit=True)
        for panel in (self.layers_panel, self.history_panel, self.properties_panel,
                      self.adjustments_panel, self.cutout_panel, self.enhance_panel,
                      self.trace_panel, self.laser_panel):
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
                self, "Unsaved Changes", f"Save changes to '{ctrl.title}' before closing?",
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
            self, "Open Image, SVG, or Project", os.path.expanduser("~"),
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
                self.status_msg.setText(f"Imported editable SVG ({len(vlayers)} layer(s)): {os.path.basename(path)}")
                return
            rgba, meta = load_image(path)
            doc = Document.from_image(rgba, name=os.path.splitext(os.path.basename(path))[0])
            doc.source_path = path
            doc.metadata = meta
            self.add_document(doc, label=f"Open: {os.path.basename(path)}")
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
                lyr = RasterLayer(name=self.active_controller.doc.unique_layer_name(os.path.splitext(os.path.basename(path))[0]), image=rgba)
                self.active_controller.doc.add_layer(lyr)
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
            self.status_msg.setText(f"Saved project: {ctrl.doc.project_path}")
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
            self.canvas.fit_to_screen()

    def resize_canvas_dialog(self) -> None:
        ctrl = self.active_controller
        if not ctrl:
            return
        dlg = ResizeDialog("Canvas Size", ctrl.doc.width, ctrl.doc.height, self)
        if dlg.exec():
            nw, nh = dlg.sp_w.value(), dlg.sp_h.value()
            with ctrl.edit(f"Resize Canvas ({nw}×{nh})"):
                ctrl.doc.resize_canvas(nw, nh)
            self.canvas.fit_to_screen()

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
        res = {"rot_cw": lambda a: rotate_90(a, 3), "rot_ccw": lambda a: rotate_90(a, 1),
               "flip_h": lambda a: flip(a, True), "flip_v": lambda a: flip(a, False)}[op](src)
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
        self.canvas.fit_to_screen()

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

    def preferences_dialog(self) -> None:
        dlg = PreferencesDialog(self._theme_key, self._font_px, self._grid_spacing, self)
        if dlg.exec():
            self._grid_spacing = dlg.sp_grid.value()
            self.canvas.grid_spacing = self._grid_spacing
            self.settings.setValue("ui/grid_spacing", self._grid_spacing)
            self.apply_theme(dlg.cmb_theme.currentData(), dlg.sp_font.value())

    # ------------------------------------------------------------------
    # Status, Autosave & Layout Persistence
    # ------------------------------------------------------------------
    def _on_zoom_changed(self, z: float) -> None:
        self.lbl_zoom.setText(f"{int(round(z * 100))}%")

    def _on_cursor_moved(self, x: int, y: int, rgba: tuple) -> None:
        r, g, b, a = rgba
        self.lbl_cursor.setText(f"X:{x:4d} Y:{y:4d}  RGBA({r:3d},{g:3d},{b:3d},{a:3d})")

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
            self, "Crash Recovery",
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
            "<p>Professional Graphics, Raster, Vector & Laser Preparation Suite.</p>"
            "<p>Offline-first · PyQt6 · OpenCV · BRIA RMBG-1.4 · Potrace/VTracer</p>",
        )

    def check_updates(self, silent: bool = False) -> None:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from lasercraft.core.updater import UpdateInfo, check_for_updates, download_update_asset, launch_installer

        def _on_done(info: UpdateInfo) -> None:
            if not info.has_update:
                if not silent:
                    QMessageBox.information(
                        self, "Up to Date",
                        f"You are running the latest version of {APP_NAME} (v{info.current_version}).",
                    )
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
                    self, "Update Available",
                    msg + "\nDownload and run the Windows updater now?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if res == QMessageBox.StandardButton.Yes:
                    def _dl_done(path: str) -> None:
                        launch_installer(path)
                        self.close()

                    self.tasks.run(
                        download_update_asset, info.asset_url, info.asset_name,
                        label=f"Downloading {info.asset_name}",
                        on_done=_dl_done,
                        on_error=lambda e: QMessageBox.warning(self, "Download Failed", e),
                    )
            else:
                res = QMessageBox.question(
                    self, "Update Available",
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
