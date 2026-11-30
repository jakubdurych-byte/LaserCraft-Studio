"""Document model: a canvas of stacked raster, vector and group layers.

Design rules (important for undo/redo correctness and memory efficiency):

* Raster pixel arrays (``RasterLayer.image``, ``RasterLayer.mask``, ``Document.selection``)
  are treated as **immutable**. Every operation must assign a *new* array instead of
  mutating the existing one in place. This lets history snapshots share arrays by
  reference, so an undo step only costs memory for the arrays that actually changed.
* Vector shapes are small dataclasses and are deep-copied on snapshot.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterator

import numpy as np

BLEND_MODES: list[str] = [
    "normal", "multiply", "screen", "overlay", "darken", "lighten",
    "color_dodge", "color_burn", "hard_light", "soft_light", "difference", "exclusion",
]


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ----------------------------------------------------------------------------
# Non-destructive adjustment entries
# ----------------------------------------------------------------------------
@dataclass
class AdjustmentEntry:
    """One entry of a raster layer's non-destructive adjustment stack.

    ``kind`` is a key understood by :func:`lasercraft.raster.adjustments.apply_adjustment`.
    """

    kind: str
    params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    id: str = field(default_factory=new_id)

    def cache_key(self) -> tuple:
        return (self.kind, self.enabled, tuple(sorted((k, repr(v)) for k, v in self.params.items())))


# ----------------------------------------------------------------------------
# Layers
# ----------------------------------------------------------------------------
@dataclass(eq=False)
class Layer:
    name: str = "Layer"
    visible: bool = True
    locked: bool = False
    opacity: float = 1.0
    blend_mode: str = "normal"
    meta: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=new_id)

    kind = "base"

    def clone(self, fresh_id: bool = False) -> "Layer":
        """Structural copy. Pixel arrays are shared (they are immutable)."""
        dup = copy.copy(self)
        dup.meta = copy.deepcopy(self.meta)
        if fresh_id:
            dup.id = new_id()
        return dup

    def bounds(self) -> tuple[float, float, float, float] | None:
        """(x, y, w, h) in document coordinates, or None when empty."""
        return None


@dataclass(eq=False)
class RasterLayer(Layer):
    image: np.ndarray = field(default_factory=lambda: np.zeros((1, 1, 4), np.uint8))
    x: int = 0
    y: int = 0
    adjustments: list[AdjustmentEntry] = field(default_factory=list)
    mask: np.ndarray | None = None  # (H, W) uint8 layer mask; 255 = visible

    kind = "raster"

    def __post_init__(self) -> None:
        self._cache_src_ref: np.ndarray | None = None
        self._cache_mask_ref: np.ndarray | None = None
        self._cache_adj_key: tuple | None = None
        self._render_cache: np.ndarray | None = None

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    def bounds(self) -> tuple[float, float, float, float]:
        return (float(self.x), float(self.y), float(self.width), float(self.height))

    def invalidate(self) -> None:
        """Clear cached rendered array and QImage after in-place pixel edits."""
        self._cache_src_ref = None
        self._cache_mask_ref = None
        self._cache_adj_key = None
        self._render_cache = None
        if hasattr(self, "_qimage_cache"):
            delattr(self, "_qimage_cache")

    def clone(self, fresh_id: bool = False) -> "RasterLayer":
        dup: RasterLayer = super().clone(fresh_id)  # type: ignore[assignment]
        dup.adjustments = [copy.deepcopy(a) for a in self.adjustments]
        # Never pin cached rendered arrays or QImages inside undo/redo snapshots
        dup.invalidate()
        return dup

    def rendered(self) -> np.ndarray:
        """Pixels after applying the adjustment stack and the layer mask (cached)."""
        adj_key = tuple(a.cache_key() for a in self.adjustments)
        if (
            self._render_cache is not None
            and self._cache_src_ref is self.image
            and self._cache_mask_ref is self.mask
            and self._cache_adj_key == adj_key
        ):
            return self._render_cache
        out = self.image
        active = [a for a in self.adjustments if a.enabled]
        if active:
            from lasercraft.raster.adjustments import apply_stack  # lazy: avoid import cycle

            out = apply_stack(out, active)
        if self.mask is not None and self.mask.shape[:2] == out.shape[:2]:
            m2d = self.mask[:, :, 0] if self.mask.ndim == 3 else self.mask
            if m2d.ndim == 2:
                out = out.copy()
                out[:, :, 3] = (out[:, :, 3].astype(np.uint16) * m2d // 255).astype(np.uint8)
        self._cache_src_ref = self.image
        self._cache_mask_ref = self.mask
        self._cache_adj_key = adj_key
        self._render_cache = out
        return out


@dataclass(eq=False)
class VectorLayer(Layer):
    shapes: list = field(default_factory=list)  # list[lasercraft.vector.model.Shape]

    kind = "vector"

    def clone(self, fresh_id: bool = False) -> "VectorLayer":
        dup: VectorLayer = super().clone(fresh_id)  # type: ignore[assignment]
        dup.shapes = [s.clone(fresh_id) for s in self.shapes]
        return dup

    def bounds(self) -> tuple[float, float, float, float] | None:
        rect = None
        for s in self.shapes:
            if not s.visible:
                continue
            r = s.bounds()
            if r.isNull():
                continue
            rect = r if rect is None else rect.united(r)
        if rect is None:
            return None
        return (rect.x(), rect.y(), rect.width(), rect.height())


@dataclass(eq=False)
class GroupLayer(Layer):
    children: list[Layer] = field(default_factory=list)  # bottom -> top
    expanded: bool = True

    kind = "group"

    def clone(self, fresh_id: bool = False) -> "GroupLayer":
        dup: GroupLayer = super().clone(fresh_id)  # type: ignore[assignment]
        dup.children = [c.clone(fresh_id) for c in self.children]
        return dup

    def bounds(self) -> tuple[float, float, float, float] | None:
        boxes = [b for b in (c.bounds() for c in self.children if c.visible) if b]
        if not boxes:
            return None
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        return (x0, y0, x1 - x0, y1 - y0)


@dataclass
class Guide:
    orientation: str  # "h" | "v"
    position: float


# ----------------------------------------------------------------------------
# Snapshot for undo/redo
# ----------------------------------------------------------------------------
@dataclass
class DocState:
    width: int
    height: int
    layers: list[Layer]
    active_id: str | None
    selection: np.ndarray | None
    background: tuple[int, int, int, int] | None
    guides: list[Guide]
    dpi: float = 96.0

    def arrays(self) -> Iterator[np.ndarray]:
        if self.selection is not None:
            yield self.selection
        stack = list(self.layers)
        while stack:
            layer = stack.pop()
            if isinstance(layer, RasterLayer):
                yield layer.image
                if layer.mask is not None:
                    yield layer.mask
            elif isinstance(layer, GroupLayer):
                stack.extend(layer.children)


# ----------------------------------------------------------------------------
# Document
# ----------------------------------------------------------------------------
class Document:
    """A multi-layer image/vector document. Layer lists are ordered bottom -> top."""

    def __init__(self, width: int, height: int, name: str = "Untitled") -> None:
        self.id: str = new_id()
        self.width = int(width)
        self.height = int(height)
        self.name = name
        self.layers: list[Layer] = []
        self.active_id: str | None = None
        self.selection: np.ndarray | None = None  # (H, W) uint8, 0..255 soft mask
        self.background: tuple[int, int, int, int] | None = None  # None = transparent
        self.guides: list[Guide] = []
        self.dpi: float = 96.0
        self.project_path: str | None = None  # path of the native .lcproj file
        self.source_path: str | None = None  # file the document was imported from
        self.metadata: dict[str, Any] = {}  # e.g. {"exif": bytes, "icc_profile": bytes}
        self.settings: dict[str, Any] = {}  # per-document tool/workspace settings
        self.active_mode: str = "raster"  # last creative workspace mode used
        self.motion_data: dict[str, Any] = {}  # serialized Motion workspace keyframes/timeline
        self.video_data: dict[str, Any] = {}  # serialized Video workspace tracks/clips/audio

    # --- construction -----------------------------------------------------
    @classmethod
    def from_image(cls, rgba: np.ndarray, name: str = "Image", layer_name: str | None = None) -> "Document":
        h, w = rgba.shape[:2]
        doc = cls(w, h, name)
        layer = RasterLayer(name=layer_name or name, image=np.ascontiguousarray(rgba))
        doc.layers.append(layer)
        doc.active_id = layer.id
        return doc

    # --- traversal ----------------------------------------------------------
    def iter_layers(self, layers: list[Layer] | None = None, depth: int = 0) -> Iterator[tuple[Layer, int]]:
        """Depth-first iteration over all layers (bottom -> top) yielding (layer, depth)."""
        for layer in (self.layers if layers is None else layers):
            yield layer, depth
            if isinstance(layer, GroupLayer):
                yield from self.iter_layers(layer.children, depth + 1)

    def all_layers(self) -> list[Layer]:
        return [layer for layer, _ in self.iter_layers()]

    def find(self, layer_id: str | None) -> tuple[Layer, list[Layer], int] | None:
        """Locate a layer: returns (layer, containing_list, index)."""
        if layer_id is None:
            return None

        def _search(container: list[Layer]):
            for i, layer in enumerate(container):
                if layer.id == layer_id:
                    return layer, container, i
                if isinstance(layer, GroupLayer):
                    hit = _search(layer.children)
                    if hit:
                        return hit
            return None

        return _search(self.layers)

    def get(self, layer_id: str | None) -> Layer | None:
        hit = self.find(layer_id)
        return hit[0] if hit else None

    def parent_of(self, layer_id: str) -> GroupLayer | None:
        for layer in self.all_layers():
            if isinstance(layer, GroupLayer) and any(c.id == layer_id for c in layer.children):
                return layer
        return None

    def is_effectively_visible(self, layer_or_id: Layer | str | None) -> bool:
        """Return True iff the layer AND all ancestor GroupLayers are visible."""
        lyr = layer_or_id if isinstance(layer_or_id, Layer) else self.get(layer_or_id)
        if lyr is None:
            return False
        cur: Layer | None = lyr
        while cur is not None:
            if not cur.visible:
                return False
            cur = self.parent_of(cur.id)
        return True

    def is_effectively_locked(self, layer_or_id: Layer | str | None) -> bool:
        """Return True iff the layer OR any ancestor GroupLayer is locked."""
        lyr = layer_or_id if isinstance(layer_or_id, Layer) else self.get(layer_or_id)
        if lyr is None:
            return False
        cur: Layer | None = lyr
        while cur is not None:
            if cur.locked:
                return True
            cur = self.parent_of(cur.id)
        return False

    def visible_vector_layers(self, unlocked_only: bool = False) -> list[VectorLayer]:
        """Yield visible VectorLayers respecting ancestor GroupLayer visibility (and optionally lock)."""
        out: list[VectorLayer] = []

        def _walk(container: list[Layer], parent_locked: bool) -> None:
            for lyr in container:
                if not lyr.visible:
                    continue
                eff_locked = parent_locked or lyr.locked
                if isinstance(lyr, GroupLayer):
                    _walk(lyr.children, eff_locked)
                elif isinstance(lyr, VectorLayer):
                    if not unlocked_only or not eff_locked:
                        out.append(lyr)

        _walk(self.layers, False)
        return out

    @property
    def active_layer(self) -> Layer | None:
        return self.get(self.active_id)

    def active_raster(self) -> RasterLayer | None:
        layer = self.active_layer
        return layer if isinstance(layer, RasterLayer) else None

    def active_vector(self) -> VectorLayer | None:
        layer = self.active_layer
        return layer if isinstance(layer, VectorLayer) else None

    # --- editing --------------------------------------------------------------
    def add_layer(self, layer: Layer, above_id: str | None = None, activate: bool = True) -> Layer:
        """Insert ``layer`` above ``above_id`` (default: above the active layer, else on top)."""
        ref = self.find(above_id if above_id is not None else self.active_id)
        if ref is None:
            self.layers.append(layer)
        else:
            _, container, idx = ref
            container.insert(idx + 1, layer)
        if activate:
            self.active_id = layer.id
        return layer

    def remove_layer(self, layer_id: str) -> Layer | None:
        hit = self.find(layer_id)
        if hit is None:
            return None
        layer, container, idx = hit
        container.pop(idx)
        if self.active_id == layer_id or self.get(self.active_id) is None:
            if container:
                self.active_id = container[min(idx, len(container) - 1)].id
            else:
                parent = None
                for cand in self.all_layers():
                    if isinstance(cand, GroupLayer) and cand.children is container:
                        parent = cand
                self.active_id = parent.id if parent else (self.layers[-1].id if self.layers else None)
        return layer

    def move_layer(self, layer_id: str, target_container: list[Layer] | None, index: int) -> bool:
        """Move a layer into ``target_container`` (None = root) at ``index``."""
        hit = self.find(layer_id)
        if hit is None:
            return False
        layer, container, idx = hit
        target = self.layers if target_container is None else target_container
        if isinstance(layer, GroupLayer):  # forbid moving a group into itself
            inner = {lyr.id for lyr, _ in self.iter_layers(layer.children)}
            for lyr in self.all_layers():
                if isinstance(lyr, GroupLayer) and lyr.children is target and (lyr.id in inner or lyr.id == layer.id):
                    return False
        container.pop(idx)
        if target is container and index > idx:
            index -= 1
        index = max(0, min(index, len(target)))
        target.insert(index, layer)
        return True

    def raise_layer(self, layer_id: str, steps: int = 1) -> bool:
        hit = self.find(layer_id)
        if hit is None:
            return False
        _, container, idx = hit
        new_idx = max(0, min(len(container) - 1, idx + steps))
        if new_idx == idx:
            return False
        container.insert(new_idx, container.pop(idx))
        return True

    def group_layers(self, layer_ids: list[str], name: str = "Group") -> GroupLayer | None:
        unique_ids = list(dict.fromkeys(layer_ids))
        hits = [self.find(i) for i in unique_ids]
        hits = [h for h in hits if h]
        if not hits:
            return None
        container = hits[0][1]
        hits = [h for h in hits if h[1] is container]
        hits.sort(key=lambda h: h[2])
        insert_at = hits[-1][2] - (len(hits) - 1)
        group = GroupLayer(name=name, children=[h[0] for h in hits])
        for h in reversed(hits):
            container.pop(h[2])
        container.insert(max(0, insert_at), group)
        self.active_id = group.id
        return group

    def ungroup(self, group_id: str) -> bool:
        hit = self.find(group_id)
        if hit is None or not isinstance(hit[0], GroupLayer):
            return False
        group, container, idx = hit
        container.pop(idx)
        for i, child in enumerate(group.children):
            container.insert(idx + i, child)
        if group.children:
            self.active_id = group.children[-1].id
        elif container:
            self.active_id = container[min(idx, len(container) - 1)].id
        else:
            self.active_id = self.layers[-1].id if self.layers else None
        return True

    def unique_layer_name(self, base: str) -> str:
        names = {layer.name for layer in self.all_layers()}
        if base not in names:
            return base
        i = 2
        while f"{base} {i}" in names:
            i += 1
        return f"{base} {i}"

    # --- canvas -------------------------------------------------------------
    def resize_canvas(self, new_w: int, new_h: int, anchor_x: float = 0.5, anchor_y: float = 0.5) -> None:
        """Change canvas size; layers are shifted according to the anchor (0..1)."""
        dx = int(round((new_w - self.width) * anchor_x))
        dy = int(round((new_h - self.height) * anchor_y))
        self.offset_content(dx, dy)
        self.width, self.height = int(new_w), int(new_h)
        self.selection = None

    def offset_content(self, dx: float, dy: float) -> None:
        from lasercraft.vector.model import translate_shape

        for layer in self.all_layers():
            if isinstance(layer, RasterLayer):
                layer.x += int(dx)
                layer.y += int(dy)
            elif isinstance(layer, VectorLayer):
                for s in layer.shapes:
                    translate_shape(s, dx, dy)
        for g in self.guides:
            g.position += dx if g.orientation == "v" else dy

    # --- snapshot / restore -------------------------------------------------
    def snapshot(self) -> DocState:
        return DocState(
            width=self.width,
            height=self.height,
            layers=[layer.clone() for layer in self.layers],
            active_id=self.active_id,
            selection=self.selection,
            background=self.background,
            guides=[Guide(g.orientation, g.position) for g in self.guides],
            dpi=self.dpi,
        )

    def restore(self, state: DocState) -> None:
        self.width = state.width
        self.height = state.height
        self.layers = [layer.clone() for layer in state.layers]
        self.active_id = state.active_id
        self.selection = state.selection
        self.background = state.background
        self.guides = [Guide(g.orientation, g.position) for g in state.guides]
        self.dpi = getattr(state, "dpi", 96.0)

    # --- rendering ---------------------------------------------------------------
    def composite(self, scale: float = 1.0, include_background: bool = True) -> np.ndarray:
        """Flatten all visible layers into an RGBA uint8 array of the document size."""
        from lasercraft.core.render import composite_document

        return composite_document(self, scale=scale, include_background=include_background)

    def is_empty(self) -> bool:
        return not self.layers
