"""Modular Creative Suite Workspaces for LaserCraft Studio.

Each creative mode (Photo, Raster, Vector, Trace, Laser, Motion, Video, Export)
lives in its own focused module and coordinates cleanly with shared document,
canvas, layer, undo/redo, and export systems.
"""

from .mode_switcher import WorkspaceModeBar
from .registry import (
    MODE_ALIASES,
    MODE_BY_ID,
    MODE_ORDER,
    WORKSPACE_MODES,
    WorkspaceMode,
    resolve_mode_id,
)

__all__ = [
    "MODE_ALIASES",
    "MODE_BY_ID",
    "MODE_ORDER",
    "WORKSPACE_MODES",
    "WorkspaceMode",
    "WorkspaceModeBar",
    "resolve_mode_id",
]
