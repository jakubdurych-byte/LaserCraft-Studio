"""Raster image-processing engine for LaserCraft Studio 2.0.

Pure numpy / OpenCV / Pillow / SciPy / scikit-image / ONNX Runtime modules with
zero Qt or UI dependencies. All functions treat input arrays as immutable and
return newly allocated ``uint8`` arrays.
"""

from __future__ import annotations

from lasercraft.raster.adjustments import (
    ADJUSTMENT_SPECS,
    adjust_basic,
    adjust_color_balance,
    adjust_curves,
    adjust_gaussian_blur,
    adjust_grain,
    adjust_grayscale,
    adjust_invert,
    adjust_levels,
    adjust_motion_blur,
    adjust_noise_reduction,
    adjust_posterize,
    adjust_selective_color,
    adjust_sepia,
    adjust_shadows_highlights,
    adjust_sharpen,
    adjust_threshold,
    adjust_vignette,
    apply_adjustment,
    apply_stack,
)
from lasercraft.raster.cutout import (
    BackgroundOptions,
    CutoutOptions,
    refine_alpha,
    remove_background_ai,
    remove_bg_color,
    remove_bg_smart_border,
    replace_background,
)
from lasercraft.raster.enhance import (
    ENHANCE_PRESETS,
    EnhanceOptions,
    deblur_image,
    restore_image,
    upscale_and_enhance,
)
from lasercraft.raster.selection import (
    apply_mask_to_rgba,
    brush_dab_mask,
    color_range_mask,
    combine_masks,
    contract_mask,
    ellipse_mask,
    expand_mask,
    feather_mask,
    invert_mask,
    magic_wand_mask,
    object_select_mask,
    polygon_mask,
    rect_mask,
    select_subject_mask,
    smooth_mask,
)
from lasercraft.raster.transforms import (
    auto_trim_transparent,
    crop,
    flip,
    perspective_correct,
    resize,
    rotate_90,
    rotate_angle,
    straighten,
)

__all__ = [
    # adjustments
    "ADJUSTMENT_SPECS",
    "apply_adjustment",
    "apply_stack",
    "adjust_basic",
    "adjust_shadows_highlights",
    "adjust_levels",
    "adjust_curves",
    "adjust_color_balance",
    "adjust_selective_color",
    "adjust_sharpen",
    "adjust_gaussian_blur",
    "adjust_motion_blur",
    "adjust_noise_reduction",
    "adjust_grain",
    "adjust_vignette",
    "adjust_threshold",
    "adjust_posterize",
    "adjust_grayscale",
    "adjust_sepia",
    "adjust_invert",
    # transforms
    "crop",
    "rotate_90",
    "rotate_angle",
    "straighten",
    "flip",
    "resize",
    "perspective_correct",
    "auto_trim_transparent",
    # selection
    "combine_masks",
    "rect_mask",
    "ellipse_mask",
    "polygon_mask",
    "magic_wand_mask",
    "color_range_mask",
    "object_select_mask",
    "select_subject_mask",
    "invert_mask",
    "expand_mask",
    "contract_mask",
    "feather_mask",
    "smooth_mask",
    "apply_mask_to_rgba",
    "brush_dab_mask",
    # cutout
    "CutoutOptions",
    "BackgroundOptions",
    "remove_background_ai",
    "refine_alpha",
    "remove_bg_smart_border",
    "remove_bg_color",
    "replace_background",
    # enhance
    "EnhanceOptions",
    "ENHANCE_PRESETS",
    "upscale_and_enhance",
    "deblur_image",
    "restore_image",
]
