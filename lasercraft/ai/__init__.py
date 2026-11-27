"""AI Creative Tools and local smart-processing manager for LaserCraft Studio 2.0."""

from __future__ import annotations

from lasercraft.ai.manager import (
    AIConfig,
    AIModelInfo,
    ai_auto_cleanup,
    ai_enhance_image,
    ai_photo_to_illustration,
    ai_remove_background,
    ai_restore_image,
    ai_segment_regions,
    ai_select_object,
    ai_sketch_to_line_art,
    ai_super_resolution,
    ai_vector_assist,
    get_model_statuses,
)

__all__ = [
    "AIConfig",
    "AIModelInfo",
    "get_model_statuses",
    "ai_remove_background",
    "ai_select_object",
    "ai_enhance_image",
    "ai_restore_image",
    "ai_super_resolution",
    "ai_auto_cleanup",
    "ai_sketch_to_line_art",
    "ai_photo_to_illustration",
    "ai_segment_regions",
    "ai_vector_assist",
]
