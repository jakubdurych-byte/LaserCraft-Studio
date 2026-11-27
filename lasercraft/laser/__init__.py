"""Laser cutting and engraving validation, optimization, and raster prep."""

from lasercraft.laser.optimizer import (
    LASER_PRESETS,
    LaserPreset,
    OptimizeOptions,
    classify_laser_op,
    optimize_for_laser,
    prepare_raster_for_engraving,
    render_cut_engrave_preview,
    separate_by_color,
)
from lasercraft.laser.validator import (
    LaserIssue,
    ValidationReport,
    validate_layers,
)

__all__ = [
    "LaserIssue",
    "ValidationReport",
    "validate_layers",
    "LaserPreset",
    "LASER_PRESETS",
    "OptimizeOptions",
    "optimize_for_laser",
    "separate_by_color",
    "classify_laser_op",
    "prepare_raster_for_engraving",
    "render_cut_engrave_preview",
]
