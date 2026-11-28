"""Studio Home Screen — Editorial Creative Hub with Quick Presets, Recents, Workflows & Theme Strip."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lasercraft import __version__
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS

from . import icons, preferences, theme
from .widgets.common import button, escape_amp, hint, kbd_badge, section_title, separator


class _HeroCanvasBanner(QFrame):
    """Custom-painted editorial studio hero surface with subtle laser-vector precision motif & drop feedback."""

    fileDropped = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomeHero")
        self.setAcceptDrops(True)
        self._drag_hover = False
        self.setMinimumHeight(192)
        self.setMaximumHeight(214)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = url.toLocalFile().lower()
                    if p.endswith(".lcproj") or any(p.endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                        self._drag_hover = True
                        self.update()
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drag_hover = False
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:
        self._drag_hover = False
        self.update()
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if p.lower().endswith(".lcproj") or any(p.lower().endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                    self.fileDropped.emit(p)
                    event.acceptProposedAction()
                    return

    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = max(8, pal.corner_radius + 4)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)

        # Base layered surface
        painter.setBrush(QColor(pal.panel))
        border_col = QColor(pal.accent if self._drag_hover else pal.border)
        painter.setPen(QPen(border_col, 2.0 if self._drag_hover else 1.0))
        painter.drawRoundedRect(rect, r, r)

        # Clip subtle architectural artwork inside hero right side
        clip = QPainterPath()
        clip.addRoundedRect(rect.adjusted(1, 1, -1, -1), r - 1, r - 1)
        painter.setClipPath(clip)

        # Ambient soft accent bloom in top-right corner
        if pal.ambient_glow or not pal.dark:
            rad = QRadialGradient(self.width() * 0.84, self.height() * 0.28, max(self.width(), self.height()) * 0.55)
            c1 = QColor(pal.accent)
            c1.setAlpha(42 if pal.dark else 20)
            c2 = QColor(pal.accent)
            c2.setAlpha(0)
            rad.setColorAt(0.0, c1)
            rad.setColorAt(1.0, c2)
            painter.fillRect(rect, rad)

        # Precision geometric laser-optics vector rings on far right (signature LaserCraft identity)
        cx = self.width() - 96.0
        cy = self.height() * 0.52
        grid_col = QColor(pal.border_strong)
        grid_col.setAlpha(48 if pal.dark else 65)
        painter.setPen(QPen(grid_col, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for radius in (42.0, 74.0, 110.0):
            painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # Precision crosshair & vector curve accent
        acc = QColor(pal.accent)
        acc.setAlpha(90 if pal.dark else 70)
        painter.setPen(QPen(acc, 1.2, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(cx - 125, cy), QPointF(cx + 125, cy))
        painter.drawLine(QPointF(cx, cy - 115), QPointF(cx, cy + 115))

        # Vector bezier node motif
        curve = QPainterPath()
        curve.moveTo(cx - 86, cy + 44)
        curve.cubicTo(cx - 32, cy - 68, cx + 26, cy + 62, cx + 82, cy - 38)
        painter.setPen(QPen(QColor(pal.accent), 1.8))
        painter.drawPath(curve)
        for nx, ny in ((cx - 86, cy + 44), (cx, cy), (cx + 82, cy - 38)):
            painter.setBrush(QColor(pal.panel))
            painter.setPen(QPen(QColor(pal.accent), 1.6))
            painter.drawRect(QRectF(nx - 3.5, ny - 3.5, 7, 7))

        # Drag-and-drop highlight overlay
        if self._drag_hover:
            veil = QColor(pal.accent)
            veil.setAlpha(28)
            painter.fillRect(rect, veil)

        painter.end()


class _ThemeQuickSwatch(QPushButton):
    """Compact miniature visual theme swatch button for the Home Screen strip."""

    def __init__(self, spec: theme.ThemeSpec, active: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setCheckable(True)
        self.setChecked(active)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(112, 42)
        self.setToolTip(f"{spec.name} — {spec.description}")

    def paintEvent(self, event) -> None:
        p = self.spec
        cur = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = max(5, cur.corner_radius)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        painter.setBrush(QColor(p.window))
        bcol = QColor(cur.accent if self.isChecked() else (cur.border_strong if self.underMouse() else p.border_strong))
        painter.setPen(QPen(bcol, 1.8 if self.isChecked() else 1.0))
        painter.drawRoundedRect(rect, r, r)

        # Miniature left rail + accent bar
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.panel))
        painter.drawRoundedRect(QRectF(5, 5, 16, self.height() - 10), 3, 3)
        painter.setBrush(QColor(p.accent))
        painter.drawEllipse(QRectF(9, 9, 8, 8))

        f = QFont()
        f.setPointSize(8)
        f.setBold(self.isChecked())
        painter.setFont(f)
        painter.setPen(QColor(p.text))
        name = painter.fontMetrics().elidedText(p.name, Qt.TextElideMode.ElideRight, self.width() - 32)
        painter.drawText(QRectF(26, 6, self.width() - 31, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)

        f2 = QFont()
        f2.setPointSize(7)
        painter.setFont(f2)
        painter.setPen(QColor(p.text_faint))
        painter.drawText(QRectF(26, 22, self.width() - 31, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Dark" if p.dark else "Light")
        painter.end()


class _PresetAspectIcon(QWidget):
    """Draws a proportional miniature frame depicting the canvas aspect ratio."""

    def __init__(self, w: int, h: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._w = w
        self._h = h
        self.setFixedSize(28, 24)

    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ratio = self._w / max(1, self._h)
        if ratio >= 1.0:
            rw = 22.0
            rh = max(9.0, 22.0 / ratio)
        else:
            rh = 18.0
            rw = max(9.0, 18.0 * ratio)
        rect = QRectF((self.width() - rw) / 2.0, (self.height() - rh) / 2.0, rw, rh)
        painter.setBrush(QColor(pal.field))
        painter.setPen(QPen(QColor(pal.accent), 1.3))
        painter.drawRoundedRect(rect, 2.5, 2.5)
        painter.end()


class StudioHomeScreen(QScrollArea):
    """Boutique creative studio Home Hub — fits comfortably on one screen without repetitive cards."""

    newDocumentRequested = pyqtSignal()
    newPresetRequested = pyqtSignal(str, int, int, int)  # name, w, h, dpi
    openFileRequested = pyqtSignal()
    recentFileRequested = pyqtSignal(str)
    sampleArtworkRequested = pyqtSignal()
    workflowRequested = pyqtSignal(str)
    themeSelected = pyqtSignal(str)
    themeStudioRequested = pyqtSignal()
    commandPaletteRequested = pyqtSignal()

    QUICK_PRESETS: list[tuple[str, str, int, int, int]] = [
        ("Laser Bed 300×200", "300×200 mm · 96 DPI", 1134, 756, 96),
        ("Full HD Canvas", "1920 × 1080 px", 1920, 1080, 96),
        ("Square Artwork", "1080 × 1080 px", 1080, 1080, 96),
        ("A4 Print Sheet", "2480 × 3508 · 300 DPI", 2480, 3508, 300),
        ("Icon & Emblem", "512 × 512 px", 512, 512, 96),
    ]

    FEATURED_WORKFLOWS: list[tuple[str, str, str, str]] = [
        ("cutout", "AI Background Remover", "Isolate subjects, refine hair edges & swap backdrops", "ws_cutout"),
        ("trace", "SVG Vector Tracer", "Convert raster logos & sketches into clean Bézier paths", "ws_trace"),
        ("laser", "Laser Cut Workshop", "Validate paths, remove duplicates & optimize cut order", "ws_laser"),
        ("convert", "Quick Format Converter", "Convert PNG, WebP, AVIF, JPG, SVG, PDF with live size", "convert"),
        ("enhance", "AI Upscale & Enhance", "2×/4× super-resolution, restoration & deblurring", "ws_enhance"),
        ("batch", "Batch Automation", "Run multi-step processing pipelines over entire folders", "ws_batch"),
    ]

    FEATURED_THEMES: tuple[str, ...] = (
        "laser_forge",
        "studio_slate",
        "midnight_studio",
        "aurora",
        "warm_minimal",
        "alabaster_atelier",
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomeSurface")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(True)

        self._theme_swatches: list[_ThemeQuickSwatch] = []
        self._thumb_cache: dict[tuple[str, float, str], QPixmap] = {}

        outer = QWidget()
        outer.setObjectName("HomeSurface")
        self._outer_lay = QVBoxLayout(outer)
        self._outer_lay.setContentsMargins(24, 16, 24, 14)
        self._outer_lay.setSpacing(12)

        # Constrain max width cleanly on ultrawide monitors while filling standard screens
        self._content = QWidget()
        self._content.setMaximumWidth(1240)
        main = QVBoxLayout(self._content)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(13)

        # ==================== 1. Top Asymmetric Studio Hero + Quick-Start Presets ====================
        top_row = QHBoxLayout()
        top_row.setSpacing(16)

        self.hero = _HeroCanvasBanner()
        self.hero.fileDropped.connect(self.recentFileRequested.emit)
        hlay = QVBoxLayout(self.hero)
        hlay.setContentsMargins(24, 18, 24, 16)
        hlay.setSpacing(8)

        eyebrow_row = QHBoxLayout()
        eyebrow_row.setSpacing(8)
        self.lbl_hero_emblem = QLabel()
        self.lbl_hero_emblem.setFixedSize(20, 20)
        eyebrow_row.addWidget(self.lbl_hero_emblem)
        eyebrow = QLabel(f"LASERCRAFT STUDIO  ·  v{__version__}")
        eyebrow.setObjectName("SectionTitle")
        eyebrow_row.addWidget(eyebrow)
        eyebrow_row.addStretch(1)
        hlay.addLayout(eyebrow_row)

        lbl_hero = QLabel("Precision Craft for Pixels, Vectors & Laser.")
        lbl_hero.setObjectName("HeroTitle")
        lbl_hero.setWordWrap(True)
        hlay.addWidget(lbl_hero)

        lbl_sub = hint("Drop any image, SVG, RAW photo, or .lcproj project onto this canvas — or start a new studio document.")
        lbl_sub.setMaximumWidth(520)
        hlay.addWidget(lbl_sub)

        hlay.addSpacing(4)
        cta_row = QHBoxLayout()
        cta_row.setSpacing(8)
        cta_row.addWidget(button("New Project", "new", self.newDocumentRequested.emit, primary=True))
        cta_row.addWidget(button("Open File...", "open", self.openFileRequested.emit))
        cta_row.addWidget(button("Try Sample Design", "sample", self.sampleArtworkRequested.emit, tertiary=True))
        cta_row.addStretch(1)
        hlay.addLayout(cta_row)

        hlay.addStretch(1)
        fmt_cap = hint("Supports PNG · JPG · WebP · AVIF · TIFF · SVG · PDF · Camera RAW · .lcproj")
        hlay.addWidget(fmt_cap)
        top_row.addWidget(self.hero, 62)

        # Right column: Open Quick-Start Presets (no outer card wrapper!)
        presets_col = QVBoxLayout()
        presets_col.setSpacing(6)
        phdr = QHBoxLayout()
        phdr.addWidget(section_title("Quick-Start Canvases"))
        phdr.addStretch(1)
        phdr.addWidget(button("Custom...", None, self.newDocumentRequested.emit, tertiary=True))
        presets_col.addLayout(phdr)

        pgrid = QGridLayout()
        pgrid.setSpacing(7)
        for idx, (pname, psub, pw, ph, pdpi) in enumerate(self.QUICK_PRESETS):
            tile = QPushButton()
            tile.setObjectName("PresetTile")
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tl = QHBoxLayout(tile)
            tl.setContentsMargins(8, 6, 8, 6)
            tl.setSpacing(8)
            tl.addWidget(_PresetAspectIcon(pw, ph))
            tt = QVBoxLayout()
            tt.setSpacing(1)
            l1 = QLabel(pname)
            l1.setStyleSheet("font-weight: 600;")
            l2 = hint(psub, wrap=False)
            tt.addWidget(l1)
            tt.addWidget(l2)
            tl.addLayout(tt, 1)
            tile.clicked.connect(lambda _=False, n=pname, w=pw, h=ph, d=pdpi: self.newPresetRequested.emit(n, w, h, d))
            if idx == 4:
                pgrid.addWidget(tile, 2, 0, 1, 2)
            else:
                pgrid.addWidget(tile, idx // 2, idx % 2)
        presets_col.addLayout(pgrid)
        presets_col.addStretch(1)
        top_row.addLayout(presets_col, 38)
        main.addLayout(top_row)

        main.addWidget(separator())

        # ==================== 2. Middle Asymmetric Row: Recent Projects | Creative Workflows ====================
        mid_row = QHBoxLayout()
        mid_row.setSpacing(26)

        # Left: Recent Projects (56%)
        rec_col = QVBoxLayout()
        rec_col.setSpacing(8)
        rhdr = QHBoxLayout()
        rhdr.addWidget(section_title("Recent Projects"))
        rhdr.addStretch(1)
        self.lbl_rec_count = hint("")
        rhdr.addWidget(self.lbl_rec_count)
        rec_col.addLayout(rhdr)

        self.recent_container = QVBoxLayout()
        self.recent_container.setSpacing(5)
        rec_col.addLayout(self.recent_container)
        rec_col.addStretch(1)
        mid_row.addLayout(rec_col, 55)

        # Right: Creative Workflows & Favorite Tools (45%)
        wf_col = QVBoxLayout()
        wf_col.setSpacing(6)
        wfhdr = QHBoxLayout()
        wfhdr.addWidget(section_title("Creative Workflows & Favorites"))
        wfhdr.addStretch(1)
        wf_col.addLayout(wfhdr)

        self.wf_container = QVBoxLayout()
        self.wf_container.setSpacing(3)
        wf_col.addLayout(self.wf_container)
        wf_col.addStretch(1)
        mid_row.addLayout(wf_col, 45)

        main.addLayout(mid_row, 1)

        main.addWidget(separator())

        # ==================== 3. Bottom Strip: Live Theme Swatches + Studio Tips ====================
        bot_row = QHBoxLayout()
        bot_row.setSpacing(22)

        # Theme Quick Preview Strip
        th_col = QVBoxLayout()
        th_col.setSpacing(7)
        th_hdr = QHBoxLayout()
        th_hdr.addWidget(section_title("Studio Atmosphere"))
        th_hdr.addStretch(1)
        th_hdr.addWidget(button("Open Theme Studio →", "palette", self.themeStudioRequested.emit, tertiary=True))
        th_col.addLayout(th_hdr)

        self.swatch_row = QHBoxLayout()
        self.swatch_row.setSpacing(8)
        for tkey in self.FEATURED_THEMES:
            spec = theme.BUILTIN_THEMES.get(tkey)
            if not spec:
                continue
            sw = _ThemeQuickSwatch(spec, active=(spec.key == theme.current().key))
            sw.clicked.connect(lambda _=False, k=spec.key: self.themeSelected.emit(k))
            self.swatch_row.addWidget(sw)
            self._theme_swatches.append(sw)
        self.swatch_row.addStretch(1)
        th_col.addLayout(self.swatch_row)
        bot_row.addLayout(th_col, 65)

        # Compact Shortcuts & Tips Strip
        self.tips_widget = QWidget()
        tips_lay = QVBoxLayout(self.tips_widget)
        tips_lay.setContentsMargins(0, 0, 0, 0)
        tips_lay.setSpacing(7)
        th2 = QHBoxLayout()
        th2.addWidget(section_title("Quick Shortcuts"))
        th2.addStretch(1)
        btn_cmd = button("Search...", "search", self.commandPaletteRequested.emit, tertiary=True)
        th2.addWidget(btn_cmd)
        tips_lay.addLayout(th2)

        sc_grid = QGridLayout()
        sc_grid.setSpacing(6)
        tips_data = [
            ("Ctrl+K", "Command Palette"),
            ("Space", "Hold to Pan Canvas"),
            ("Ctrl+0", "Fit Canvas to View"),
            ("V / P", "Select / Bézier Pen"),
        ]
        for idx, (k, desc) in enumerate(tips_data):
            cell = QHBoxLayout()
            cell.setSpacing(6)
            cell.addWidget(kbd_badge(k))
            cell.addWidget(hint(desc, wrap=False), 1)
            w = QWidget()
            w.setLayout(cell)
            sc_grid.addWidget(w, idx // 2, idx % 2)
        tips_lay.addLayout(sc_grid)
        bot_row.addWidget(self.tips_widget, 35)

        main.addLayout(bot_row)

        center_row = QHBoxLayout()
        center_row.addStretch(1)
        center_row.addWidget(self._content, 100)
        center_row.addStretch(1)
        self._outer_lay.addLayout(center_row, 1)

        self.setWidget(outer)
        self.refresh()

    # ------------------------------------------------------------------
    def _thumbnail_for(self, path: str) -> QPixmap:
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0.0
        key = (path, mtime, theme.current().key)
        if key in self._thumb_cache:
            return self._thumb_cache[key]
        ext = os.path.splitext(path)[1].lower()
        pm = QPixmap()
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".ico"):
            raw = QPixmap(path)
            if not raw.isNull():
                pm = raw.scaled(42, 32, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        if pm.isNull():
            ic_name = "layer_vector" if ext == ".svg" else ("layers" if ext == ".lcproj" else "image")
            pm = icons.pixmap(ic_name, 20, theme.current().accent)
        if len(self._thumb_cache) > 64:
            self._thumb_cache.clear()
        self._thumb_cache[key] = pm
        return pm

    def refresh(self) -> None:
        """Reload recents, favorite workflows, tips visibility & active theme highlight."""
        pal = theme.current()
        self.lbl_hero_emblem.setPixmap(icons.pixmap("brand_laser", 19, pal.accent))
        self.tips_widget.setVisible(preferences.current().show_home_tips)

        # Update theme swatches
        for sw in self._theme_swatches:
            sw.setChecked(sw.spec.key == pal.key)
            sw.update()

        # Populate recent files (detach & hide immediately so old widgets never overlap at 0,0!)
        while self.recent_container.count():
            it = self.recent_container.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        recents = [p for p in preferences.current().recent_files if os.path.isfile(p)][:5]
        self.lbl_rec_count.setText(f"{len(recents)} recent" if recents else "")
        if not recents:
            empty = QFrame()
            empty.setObjectName("SurfaceSubtle")
            el = QVBoxLayout(empty)
            el.setContentsMargins(16, 18, 16, 18)
            el.setSpacing(6)
            t = QLabel("Your studio shelf is clear")
            t.setObjectName("SubHeading")
            el.addWidget(t)
            el.addWidget(
                hint(
                    "Open an image, SVG, or .lcproj project, drag a file onto the banner above, "
                    "or load a ready-made vector & laser badge to explore every tool immediately."
                )
            )
            erow = QHBoxLayout()
            erow.setSpacing(8)
            erow.addWidget(button("Load Sample Laser Badge", "sample", self.sampleArtworkRequested.emit))
            erow.addWidget(button("Browse Files...", "open", self.openFileRequested.emit, tertiary=True))
            erow.addStretch(1)
            el.addLayout(erow)
            self.recent_container.addWidget(empty)
        else:
            for fpath in recents:
                btn = QPushButton()
                btn.setObjectName("RecentItemBtn")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedHeight(48)
                rl = QHBoxLayout(btn)
                rl.setContentsMargins(8, 6, 10, 6)
                rl.setSpacing(10)

                thumb = QLabel()
                thumb.setFixedSize(42, 32)
                thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
                thumb.setPixmap(self._thumbnail_for(fpath))
                rl.addWidget(thumb)

                info = QVBoxLayout()
                info.setSpacing(1)
                fname = QLabel(os.path.basename(fpath))
                fname.setStyleSheet("font-weight: 600;")
                folder = os.path.basename(os.path.dirname(fpath)) or os.path.dirname(fpath)
                try:
                    mtime = datetime.fromtimestamp(os.path.getmtime(fpath)).strftime("%b %d, %H:%M")
                except OSError:
                    mtime = ""
                meta = hint(f"{folder}  ·  {mtime}", wrap=False)
                info.addWidget(fname)
                info.addWidget(meta)
                rl.addLayout(info, 1)

                ext_badge = QLabel(os.path.splitext(fpath)[1].lstrip(".").upper() or "FILE")
                ext_badge.setObjectName("Badge")
                rl.addWidget(ext_badge)

                btn.clicked.connect(lambda _=False, p=fpath: self.recentFileRequested.emit(p))
                self.recent_container.addWidget(btn)

        # Populate workflows (favorites pinned first)
        while self.wf_container.count():
            it = self.wf_container.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        favs = set(preferences.current().favorite_workflows)
        ordered = sorted(self.FEATURED_WORKFLOWS, key=lambda item: (0 if item[0] in favs else 1))
        for wid, title, desc, ic_name in ordered:
            is_fav = wid in favs
            row_w = QPushButton()
            row_w.setObjectName("WorkflowRowBtn")
            row_w.setCursor(Qt.CursorShape.PointingHandCursor)
            row_w.setFixedHeight(40)
            wl = QHBoxLayout(row_w)
            wl.setContentsMargins(8, 4, 8, 4)
            wl.setSpacing(10)

            lic = QLabel()
            lic.setPixmap(icons.pixmap(ic_name, 17, pal.accent if is_fav else pal.text_dim))
            wl.addWidget(lic)

            txt = QVBoxLayout()
            txt.setSpacing(0)
            lt = QLabel(title)
            lt.setStyleSheet("font-weight: 600;")
            ld = hint(desc, wrap=False)
            txt.addWidget(lt)
            txt.addWidget(ld)
            wl.addLayout(txt, 1)

            pin = QToolButton()
            pin.setObjectName("Flat")
            pin.setIcon(icons.icon("star_fill" if is_fav else "star", "accent" if is_fav else None))
            pin.setIconSize(QSize(13, 13))
            pin.setFixedSize(22, 22)
            pin.setToolTip("Unpin from favorites" if is_fav else "Pin as favorite workflow")
            pin.clicked.connect(lambda _=False, w=wid: self._toggle_fav(w))
            wl.addWidget(pin)

            row_w.clicked.connect(lambda _=False, w=wid: self.workflowRequested.emit(w))
            self.wf_container.addWidget(row_w)

        self.hero.update()

    def _toggle_fav(self, wid: str) -> None:
        favs = list(preferences.current().favorite_workflows)
        if wid in favs:
            favs.remove(wid)
        else:
            favs.insert(0, wid)
        preferences.current().favorite_workflows = favs
        preferences.manager().save(emit=False)
        self.refresh()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = url.toLocalFile().lower()
                    if p.endswith(".lcproj") or any(p.endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        accepted = False
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if p.lower().endswith(".lcproj") or any(p.lower().endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                    self.recentFileRequested.emit(p)
                    accepted = True
        if accepted:
            event.acceptProposedAction()
