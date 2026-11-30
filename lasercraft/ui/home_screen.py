"""Calm, Minimal Studio Home Hub — Fits Cleanly on One Screen with Zero Clutter."""

from __future__ import annotations

import os
from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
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
    QVBoxLayout,
    QWidget,
)

from lasercraft import __version__
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS

from . import icons, preferences, theme
from .widgets.common import button, hint, section_title, separator


class _HeroCanvasBanner(QFrame):
    """Quiet drop-enabled welcome header with subtle laser-vector precision motif."""

    fileDropped = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomeHero")
        self.setAcceptDrops(True)
        self._drag_hover = False
        self.setMinimumHeight(138)
        self.setMaximumHeight(156)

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
        r = max(8, pal.corner_radius + 2)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)

        painter.setBrush(QColor(pal.panel))
        border_col = QColor(pal.accent if self._drag_hover else pal.divider)
        painter.setPen(QPen(border_col, 1.8 if self._drag_hover else 1.0))
        painter.drawRoundedRect(rect, r, r)

        clip = QPainterPath()
        clip.addRoundedRect(rect.adjusted(1, 1, -1, -1), r - 1, r - 1)
        painter.setClipPath(clip)

        if pal.ambient_glow and preferences.current().ambient_glow:
            rad = QRadialGradient(self.width() * 0.88, self.height() * 0.35, max(self.width(), self.height()) * 0.45)
            c1 = QColor(pal.accent)
            c1.setAlpha(28 if pal.dark else 14)
            c2 = QColor(pal.accent)
            c2.setAlpha(0)
            rad.setColorAt(0.0, c1)
            rad.setColorAt(1.0, c2)
            painter.fillRect(rect, rad)

        # Subtle geometric laser-craft precision focal reticle & dual-accent Bézier curve
        cx = self.width() - 96.0
        cy = self.height() * 0.52
        grid_col = QColor(pal.border_strong)
        grid_col.setAlpha(42 if pal.dark else 52)
        painter.setPen(QPen(grid_col, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for radius in (26.0, 52.0, 82.0):
            painter.drawEllipse(QPointF(cx, cy), radius, radius)
        # Optical crosshairs
        painter.drawLine(QPointF(cx - 96, cy), QPointF(cx + 96, cy))
        painter.drawLine(QPointF(cx, cy - 64), QPointF(cx, cy + 64))

        curve = QPainterPath()
        p0 = QPointF(cx - 78, cy + 34)
        c1 = QPointF(cx - 26, cy - 58)
        c2 = QPointF(cx + 24, cy + 50)
        p3 = QPointF(cx + 74, cy - 30)
        curve.moveTo(p0)
        curve.cubicTo(c1, c2, p3)
        acc = QColor(pal.accent)
        acc.setAlpha(185)
        painter.setPen(QPen(acc, 2.0))
        painter.drawPath(curve)

        # Secondary prism-cyan tangent handles + crisp anchor squares
        sec = QColor(pal.accent_secondary)
        sec.setAlpha(165)
        painter.setPen(QPen(sec, 1.1))
        painter.drawLine(p0, c1)
        painter.drawLine(p3, c2)
        painter.setBrush(sec)
        for hp in (c1, c2):
            painter.drawEllipse(hp, 2.8, 2.8)
        painter.setBrush(QColor(pal.panel))
        painter.setPen(QPen(acc, 1.5))
        for ap in (p0, p3):
            painter.drawRect(QRectF(ap.x() - 3.2, ap.y() - 3.2, 6.4, 6.4))
        # Luminous focal spark at center
        painter.setPen(Qt.PenStyle.NoPen)
        glow = QColor(pal.accent)
        glow.setAlpha(90)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(cx, cy), 8.0, 8.0)
        painter.setBrush(QColor(pal.accent))
        painter.drawEllipse(QPointF(cx, cy), 3.0, 3.0)

        if self._drag_hover:
            veil = QColor(pal.accent)
            veil.setAlpha(24)
            painter.fillRect(rect, veil)

        painter.end()


class _PresetAspectIcon(QWidget):
    """Draws a proportional miniature frame depicting the canvas aspect ratio."""

    def __init__(self, w: int, h: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._w = w
        self._h = h
        self.setFixedSize(26, 22)

    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ratio = self._w / max(1, self._h)
        if ratio >= 1.0:
            rw = 20.0
            rh = max(8.0, 20.0 / ratio)
        else:
            rh = 16.0
            rw = max(8.0, 16.0 * ratio)
        rect = QRectF((self.width() - rw) / 2.0, (self.height() - rh) / 2.0, rw, rh)
        painter.setBrush(QColor(pal.field))
        painter.setPen(QPen(QColor(pal.text_dim), 1.2))
        painter.drawRoundedRect(rect, 2.0, 2.0)
        painter.end()


class StudioHomeScreen(QScrollArea):
    """Clean, calm Studio Home Hub with zero clipping and generous breathing room."""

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
        ("Full HD", "1920 × 1080 px", 1920, 1080, 96),
        ("Square", "1080 × 1080 px", 1080, 1080, 96),
        ("A4 Print", "2480 × 3508 · 300 DPI", 2480, 3508, 300),
    ]

    FEATURED_WORKFLOWS: list[tuple[str, str, str]] = [
        ("photo", "Photo Grading", "mode_photo"),
        ("raster", "Raster & Cutout", "mode_raster"),
        ("vector", "Vector Design", "mode_vector"),
        ("trace", "Vector Trace", "mode_trace"),
        ("laser", "Laser Workshop", "mode_laser"),
        ("motion", "Motion Studio", "mode_motion"),
        ("video", "Video Editor", "mode_video"),
        ("export", "Export & Batch", "mode_export"),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomeSurface")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(True)

        self._thumb_cache: dict[tuple[str, float, str], QPixmap] = {}

        outer = QWidget()
        outer.setObjectName("HomeSurface")
        self._outer_lay = QVBoxLayout(outer)
        self._outer_lay.setContentsMargins(28, 22, 28, 22)
        self._outer_lay.setSpacing(16)

        self._content = QWidget()
        self._content.setMaximumWidth(1060)
        main = QVBoxLayout(self._content)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(20)

        # ==================== 1. Clean Welcome / Drop Banner ====================
        self.hero = _HeroCanvasBanner()
        self.hero.fileDropped.connect(self.recentFileRequested.emit)
        hlay = QVBoxLayout(self.hero)
        hlay.setContentsMargins(24, 18, 24, 18)
        hlay.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.lbl_hero_emblem = QLabel()
        self.lbl_hero_emblem.setFixedSize(20, 20)
        title_row.addWidget(self.lbl_hero_emblem)
        lbl_hero = QLabel("LaserCraft Studio")
        lbl_hero.setObjectName("AppTitle")
        title_row.addWidget(lbl_hero)
        ver = QLabel(f"v{__version__}")
        ver.setObjectName("Hint")
        title_row.addWidget(ver)
        title_row.addStretch(1)
        hlay.addLayout(title_row)

        lbl_sub = hint("Drop an image, SVG, or .lcproj project here, or start a new document.")
        hlay.addWidget(lbl_sub)

        hlay.addSpacing(4)
        cta_row = QHBoxLayout()
        cta_row.setSpacing(8)
        cta_row.addWidget(button("New Document", "new", self.newDocumentRequested.emit, primary=True))
        cta_row.addWidget(button("Open File...", "open", self.openFileRequested.emit))
        cta_row.addWidget(button("Open Sample", "sample", self.sampleArtworkRequested.emit, tertiary=True))
        cta_row.addStretch(1)
        hlay.addLayout(cta_row)
        main.addWidget(self.hero)

        # ==================== 2. Clean 2-Column Body: Recent Files | Canvases & Tools ====================
        mid_row = QHBoxLayout()
        mid_row.setSpacing(28)

        # Left column: Recent Projects
        rec_col = QVBoxLayout()
        rec_col.setSpacing(8)
        rhdr = QHBoxLayout()
        rhdr.addWidget(section_title("Recent Projects"))
        rhdr.addStretch(1)
        self.lbl_rec_count = hint("")
        rhdr.addWidget(self.lbl_rec_count)
        rec_col.addLayout(rhdr)

        self.recent_container = QVBoxLayout()
        self.recent_container.setSpacing(6)
        rec_col.addLayout(self.recent_container)
        rec_col.addStretch(1)
        mid_row.addLayout(rec_col, 52)

        # Right column: Quick-Start Canvases + Specialized Tools
        right_col = QVBoxLayout()
        right_col.setSpacing(16)

        # Canvases
        c_box = QVBoxLayout()
        c_box.setSpacing(8)
        chdr = QHBoxLayout()
        chdr.addWidget(section_title("New Canvas"))
        chdr.addStretch(1)
        chdr.addWidget(button("Custom...", None, self.newDocumentRequested.emit, tertiary=True))
        c_box.addLayout(chdr)

        pgrid = QGridLayout()
        pgrid.setSpacing(7)
        for idx, (pname, psub, pw, ph, pdpi) in enumerate(self.QUICK_PRESETS):
            tile = QPushButton()
            tile.setObjectName("PresetTile")
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tl = QHBoxLayout(tile)
            tl.setContentsMargins(9, 7, 9, 7)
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
            pgrid.addWidget(tile, idx // 2, idx % 2)
        c_box.addLayout(pgrid)
        right_col.addLayout(c_box)

        right_col.addWidget(separator())

        # Compact Tools Grid
        w_box = QVBoxLayout()
        w_box.setSpacing(8)
        w_box.addWidget(section_title("Tools & Automation"))
        wgrid = QGridLayout()
        wgrid.setSpacing(6)
        for idx, (wid, title, ic_name) in enumerate(self.FEATURED_WORKFLOWS):
            b = button(title, ic_name, lambda w=wid: self.workflowRequested.emit(w))
            wgrid.addWidget(b, idx // 2, idx % 2)
        w_box.addLayout(wgrid)
        right_col.addLayout(w_box)
        right_col.addStretch(1)
        mid_row.addLayout(right_col, 48)

        main.addLayout(mid_row, 1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)
        center_row.addWidget(self._content, 100)
        center_row.addStretch(1)
        self._outer_lay.addLayout(center_row, 1)

        self.setWidget(outer)
        self.refresh()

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
                pm = raw.scaled(40, 30, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        if pm.isNull():
            ic_name = "layer_vector" if ext == ".svg" else ("layers" if ext == ".lcproj" else "image")
            pm = icons.pixmap(ic_name, 18, theme.current().text_dim)
        if len(self._thumb_cache) > 64:
            self._thumb_cache.clear()
        self._thumb_cache[key] = pm
        return pm

    def refresh(self) -> None:
        pal = theme.current()
        self.lbl_hero_emblem.setPixmap(icons.pixmap("brand_laser", 19, pal.accent))

        while self.recent_container.count():
            it = self.recent_container.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        recents = [p for p in preferences.current().recent_files if os.path.isfile(p)][:6]
        self.lbl_rec_count.setText(f"{len(recents)}" if recents else "")
        if not recents:
            empty = QFrame()
            empty.setObjectName("SurfaceSubtle")
            el = QVBoxLayout(empty)
            el.setContentsMargins(16, 18, 16, 18)
            el.setSpacing(4)
            t = QLabel("No recent files")
            t.setObjectName("SubHeading")
            el.addWidget(t)
            el.addWidget(hint("Recently opened images, SVGs, and projects will appear here."))
            self.recent_container.addWidget(empty)
        else:
            for fpath in recents:
                btn = QPushButton()
                btn.setObjectName("RecentItemBtn")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedHeight(46)
                rl = QHBoxLayout(btn)
                rl.setContentsMargins(8, 5, 10, 5)
                rl.setSpacing(10)

                thumb = QLabel()
                thumb.setFixedSize(40, 30)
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

        self.hero.update()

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
