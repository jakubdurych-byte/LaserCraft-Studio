"""Professional Laser Fabrication Operations & Material Presets model and widget."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer, VectorLayer
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import button, combo, hbox


# Canonical fabrication operation roles & color coding
OPERATION_TYPES: dict[str, tuple[str, str]] = {
    "cut": ("Cut", "#ef4444"),
    "score": ("Score", "#38bdf8"),
    "engrave": ("Engrave", "#f59e0b"),
    "mark": ("Mark", "#a855f7"),
}


@dataclass(frozen=True)
class MaterialPreset:
    key: str
    name: str
    thickness_mm: float
    # op_type -> (power_pct, speed_mm_s, passes)
    settings: dict[str, tuple[int, int, int]]


MATERIAL_PRESETS: dict[str, MaterialPreset] = {
    "birch_3mm": MaterialPreset(
        "birch_3mm", "Birch Plywood (3mm)", 3.0,
        {"cut": (85, 12, 1), "score": (35, 45, 1), "engrave": (40, 180, 1), "mark": (25, 120, 1)},
    ),
    "acrylic_3mm": MaterialPreset(
        "acrylic_3mm", "Cast Acrylic (3mm)", 3.0,
        {"cut": (90, 10, 1), "score": (30, 50, 1), "engrave": (35, 220, 1), "mark": (20, 150, 1)},
    ),
    "basswood_2mm": MaterialPreset(
        "basswood_2mm", "Basswood (2mm)", 2.0,
        {"cut": (75, 18, 1), "score": (28, 55, 1), "engrave": (32, 200, 1), "mark": (20, 140, 1)},
    ),
    "slate": MaterialPreset(
        "slate", "Natural Slate", 6.0,
        {"cut": (100, 5, 3), "score": (55, 40, 1), "engrave": (65, 160, 1), "mark": (45, 140, 1)},
    ),
    "anodized_alu": MaterialPreset(
        "anodized_alu", "Anodized Aluminum", 1.5,
        {"cut": (100, 5, 4), "score": (60, 60, 1), "engrave": (70, 240, 1), "mark": (55, 200, 1)},
    ),
    "leather_2mm": MaterialPreset(
        "leather_2mm", "Veg-Tan Leather (2mm)", 2.0,
        {"cut": (70, 16, 1), "score": (25, 65, 1), "engrave": (30, 210, 1), "mark": (20, 160, 1)},
    ),
    "cardboard": MaterialPreset(
        "cardboard", "Craft Cardboard", 1.5,
        {"cut": (45, 35, 1), "score": (18, 80, 1), "engrave": (20, 260, 1), "mark": (15, 200, 1)},
    ),
}


def _color_swatch_icon(hex_color: str) -> QIcon:
    pm = QPixmap(12, 12)
    pm.fill(Qt.GlobalColor.transparent)
    pt = QPainter(pm)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.setBrush(QColor(hex_color))
    pt.setPen(QColor("#00000044"))
    pt.drawRoundedRect(1, 1, 10, 10, 3, 3)
    pt.end()
    return QIcon(pm)


def _guess_op_type(hex_color: str, has_fill: bool) -> str:
    c = QColor(hex_color)
    r, g, b = c.red(), c.green(), c.blue()
    if not has_fill:
        if r > 180 and g < 110 and b < 110:
            return "cut"
        if b > 170 and r < 120:
            return "score"
        if r > 120 and b > 150 and g < 120:
            return "mark"
        return "cut"
    return "engrave"


class LaserOperationsWidget(QWidget):
    """Color-coded Cut / Score / Engrave / Mark operation manager with material presets."""

    operationsChanged = pyqtSignal()

    def __init__(self, canvas: StudioCanvas, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.ctrl: DocumentController | None = None
        self._ops: list[dict[str, Any]] = []
        self._syncing = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # Material selector
        self.cmb_material = combo([(m.name, k) for k, m in MATERIAL_PRESETS.items()], "birch_3mm", self._apply_material)
        row_mat = QHBoxLayout()
        row_mat.setContentsMargins(0, 0, 0, 0)
        row_mat.setSpacing(6)
        row_mat.addWidget(QLabel("Material"))
        row_mat.addWidget(self.cmb_material, 1)
        lay.addLayout(row_mat)

        # Quick Assign Selected Shape(s) to Cut / Score / Engrave / Mark (clean 2x2 grid — zero clipping)
        assign_top = QHBoxLayout()
        assign_top.setContentsMargins(0, 0, 0, 0)
        assign_top.setSpacing(4)
        assign_bot = QHBoxLayout()
        assign_bot.setContentsMargins(0, 0, 0, 0)
        assign_bot.setSpacing(4)
        for idx, (op_key, (op_label, op_col)) in enumerate(OPERATION_TYPES.items()):
            b = button(op_label, on_click=lambda k=op_key: self._assign_selected(k))
            b.setIcon(_color_swatch_icon(op_col))
            b.setToolTip(f"Assign selected vector shapes to {op_label} ({op_col})")
            (assign_top if idx < 2 else assign_bot).addWidget(b)
        lay.addLayout(assign_top)
        lay.addLayout(assign_bot)

        # Operations list
        self.op_list = QListWidget()
        self.op_list.setObjectName("BorderedList")
        self.op_list.setMaximumHeight(112)
        self.op_list.currentRowChanged.connect(self._on_op_selected)
        lay.addWidget(self.op_list)

        # Selected operation quick editor
        self._editor = QWidget()
        ed_lay = QVBoxLayout(self._editor)
        ed_lay.setContentsMargins(0, 0, 0, 0)
        ed_lay.setSpacing(4)

        self.cmb_op_type = combo([(v[0], k) for k, v in OPERATION_TYPES.items()], "cut", self._on_edit_op)
        self.chk_op_out = QCheckBox("Output")
        self.chk_op_out.setChecked(True)
        self.chk_op_out.toggled.connect(self._on_edit_op)
        ed_lay.addLayout(hbox(self.cmb_op_type, self.chk_op_out, spacing=6))

        self.sp_power = QSpinBox()
        self.sp_power.setObjectName("CleanSpin")
        self.sp_power.setRange(1, 100)
        self.sp_power.setSuffix("%")
        self.sp_power.setFixedWidth(50)
        self.sp_power.valueChanged.connect(self._on_edit_op)

        self.sp_speed = QSpinBox()
        self.sp_speed.setObjectName("CleanSpin")
        self.sp_speed.setRange(1, 1000)
        self.sp_speed.setSuffix(" mm/s")
        self.sp_speed.setFixedWidth(78)
        self.sp_speed.valueChanged.connect(self._on_edit_op)

        self.sp_passes = QSpinBox()
        self.sp_passes.setObjectName("CleanSpin")
        self.sp_passes.setRange(1, 20)
        self.sp_passes.setSuffix("×")
        self.sp_passes.setFixedWidth(40)
        self.sp_passes.valueChanged.connect(self._on_edit_op)

        ed_lay.addLayout(hbox(QLabel("Pwr"), self.sp_power, QLabel("Spd"), self.sp_speed, self.sp_passes, spacing=4))
        self._editor.setVisible(False)
        lay.addWidget(self._editor)

    def set_controller(self, ctrl: DocumentController | None) -> None:
        self.ctrl = ctrl
        self.refresh()

    def _saved_ops(self) -> dict[str, dict[str, Any]]:
        if not self.ctrl:
            return {}
        raw = self.ctrl.doc.settings.get("laser_operations")
        return raw if isinstance(raw, dict) else {}

    def _persist_ops(self) -> None:
        if not self.ctrl:
            return
        self.ctrl.doc.settings["laser_material"] = self.cmb_material.currentData()
        self.ctrl.doc.settings["laser_operations"] = {
            op["key"]: {
                "type": op["type"],
                "power": op["power"],
                "speed": op["speed"],
                "passes": op["passes"],
                "output": op["output"],
            }
            for op in self._ops
        }

    def refresh(self) -> None:
        self._syncing = True
        self._ops.clear()
        self.op_list.clear()
        if not self.ctrl:
            self._editor.setVisible(False)
            self._syncing = False
            return

        mat_key = str(self.ctrl.doc.settings.get("laser_material", "birch_3mm"))
        idx = self.cmb_material.findData(mat_key)
        if idx >= 0:
            self.cmb_material.blockSignals(True)
            self.cmb_material.setCurrentIndex(idx)
            self.cmb_material.blockSignals(False)
        mat = MATERIAL_PRESETS.get(self.cmb_material.currentData(), MATERIAL_PRESETS["birch_3mm"])
        saved = self._saved_ops()

        # Group vector shapes by canonical color
        color_counts: dict[str, tuple[int, bool]] = {}
        for vl in self.ctrl.doc.visible_vector_layers(unlocked_only=False):
            for s in vl.shapes:
                if not s.visible:
                    continue
                col = (s.style.stroke or s.style.fill or "#ef4444").lower()
                has_fill = bool(s.style.fill) and not bool(s.style.stroke)
                cnt, prev_fill = color_counts.get(col, (0, has_fill))
                color_counts[col] = (cnt + 1, prev_fill and has_fill)

        for col, (cnt, has_fill) in color_counts.items():
            key = f"vec:{col}"
            op_type = saved.get(key, {}).get("type") or _guess_op_type(col, has_fill)
            dpwr, dspd, dpas = mat.settings.get(op_type, (50, 50, 1))
            rec = saved.get(key, {})
            self._ops.append({
                "key": key,
                "color": col,
                "count": cnt,
                "kind": "vector",
                "type": op_type,
                "power": int(rec.get("power", dpwr)),
                "speed": int(rec.get("speed", dspd)),
                "passes": int(rec.get("passes", dpas)),
                "output": bool(rec.get("output", True)),
            })

        # Add visible raster layers as Engrave operations
        raster_cnt = sum(1 for l in self.ctrl.doc.all_layers() if isinstance(l, RasterLayer) and self.ctrl.doc.is_effectively_visible(l))
        if raster_cnt:
            key = "raster:image"
            rec = saved.get(key, {})
            dpwr, dspd, dpas = mat.settings["engrave"]
            self._ops.append({
                "key": key,
                "color": "#f59e0b",
                "count": raster_cnt,
                "kind": "raster",
                "type": rec.get("type", "engrave"),
                "power": int(rec.get("power", dpwr)),
                "speed": int(rec.get("speed", dspd)),
                "passes": int(rec.get("passes", dpas)),
                "output": bool(rec.get("output", True)),
            })

        for op in self._ops:
            t_lbl = OPERATION_TYPES.get(op["type"], ("Cut", "#ef4444"))[0]
            flag = "" if op["output"] else " [OFF]"
            unit = "layer" if op["kind"] == "raster" else "path"
            plural = "s" if op["count"] != 1 else ""
            txt = f"{t_lbl}  ·  {op['power']}% / {op['speed']}mm/s ({op['count']} {unit}{plural}){flag}"
            item = QListWidgetItem(_color_swatch_icon(op["color"]), txt)
            self.op_list.addItem(item)

        if self._ops:
            self.op_list.setCurrentRow(0)
            self._editor.setVisible(True)
            self._load_editor(0)
        else:
            self._editor.setVisible(False)
        self._syncing = False

    def _load_editor(self, row: int) -> None:
        if not (0 <= row < len(self._ops)):
            self._editor.setVisible(False)
            return
        op = self._ops[row]
        self._syncing = True
        self.cmb_op_type.setCurrentIndex(max(0, self.cmb_op_type.findData(op["type"])))
        self.chk_op_out.setChecked(op["output"])
        self.sp_power.setValue(op["power"])
        self.sp_speed.setValue(op["speed"])
        self.sp_passes.setValue(op["passes"])
        self._editor.setVisible(True)
        self._syncing = False

    def _on_op_selected(self, row: int) -> None:
        if not self._syncing:
            self._load_editor(row)

    def _on_edit_op(self, *_args) -> None:
        if self._syncing:
            return
        row = self.op_list.currentRow()
        if not (0 <= row < len(self._ops)):
            return
        op = self._ops[row]
        op["type"] = self.cmb_op_type.currentData() or op["type"]
        op["output"] = self.chk_op_out.isChecked()
        op["power"] = self.sp_power.value()
        op["speed"] = self.sp_speed.value()
        op["passes"] = self.sp_passes.value()
        self._persist_ops()
        t_lbl = OPERATION_TYPES.get(op["type"], ("Cut", "#ef4444"))[0]
        flag = "" if op["output"] else " [OFF]"
        unit = "layer" if op["kind"] == "raster" else "path"
        plural = "s" if op["count"] != 1 else ""
        item = self.op_list.item(row)
        if item:
            item.setText(f"{t_lbl}  ·  {op['power']}% / {op['speed']}mm/s ({op['count']} {unit}{plural}){flag}")
        self.operationsChanged.emit()

    def _apply_material(self, mat_key: str) -> None:
        if self._syncing or not self.ctrl:
            return
        mat = MATERIAL_PRESETS.get(mat_key)
        if not mat:
            return
        for op in self._ops:
            pwr, spd, pas = mat.settings.get(op["type"], (50, 50, 1))
            op["power"], op["speed"], op["passes"] = pwr, spd, pas
        self._persist_ops()
        self.refresh()
        self.operationsChanged.emit()

    def _assign_selected(self, op_key: str) -> None:
        if not self.ctrl:
            return
        shapes = [s for s in self.canvas.selected_shapes() if not s.locked]
        if not shapes:
            return
        label, col = OPERATION_TYPES[op_key]
        with self.ctrl.edit(f"Assign to Laser {label}", structure=False):
            for s in shapes:
                if op_key == "engrave":
                    s.style.fill = col
                    s.style.stroke = None
                else:
                    s.style.fill = None
                    s.style.stroke = col
                    s.style.stroke_width = 0.2 if op_key == "cut" else 0.5
        self.refresh()
        self.operationsChanged.emit()
