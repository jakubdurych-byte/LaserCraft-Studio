"""Tests for Raster Adjustments, Transforms, Selection, Cutout, Enhancement & AI Tools."""

from __future__ import annotations

import numpy as np

from lasercraft.ai import manager as ai_mgr
from lasercraft.raster.adjustments import ADJUSTMENT_SPECS, apply_adjustment
from lasercraft.raster.cutout import (
    BackgroundOptions,
    CutoutOptions,
    remove_background_ai,
    remove_bg_color,
    remove_bg_smart_border,
    replace_background,
)
from lasercraft.raster.enhance import ENHANCE_PRESETS, EnhanceOptions, deblur_image, restore_image, upscale_and_enhance
from lasercraft.raster.selection import (
    apply_mask_to_rgba,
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


def _scene(w: int = 80, h: int = 60) -> np.ndarray:
    img = np.full((h, w, 4), [245, 245, 245, 255], dtype=np.uint8)
    img[12:48, 20:60, :3] = [30, 90, 200]
    img[20:40, 30:50, :3] = [220, 60, 40]
    return img


def test_all_adjustments():
    img = _scene()
    for kind, spec in ADJUSTMENT_SPECS.items():
        out = apply_adjustment(img, kind, spec.get("defaults", {}))
        assert out.shape == img.shape and out.dtype == np.uint8


def test_transforms():
    img = _scene(80, 60)
    assert crop(img, 10, 10, 50, 40).shape == (30, 40, 4)
    assert rotate_90(img, 1).shape == (80, 60, 4)
    assert rotate_angle(img, 15.0).shape[2] == 4
    st = straighten(img, 8.0)
    assert st.shape[0] > 20 and st.shape[1] > 20
    assert flip(img, True).shape == img.shape
    assert resize(img, 40, 30, "lanczos").shape == (30, 40, 4)
    persp = perspective_correct(img, [(5, 5), (75, 8), (72, 55), (8, 52)])
    assert persp.shape[2] == 4
    # Auto trim
    padded = np.zeros((60, 80, 4), dtype=np.uint8)
    padded[15:45, 20:60] = 255
    trimmed = auto_trim_transparent(padded, padding=2)
    assert trimmed.shape[0] <= 36 and trimmed.shape[1] <= 46


def test_selection_tools():
    img = _scene(80, 60)
    m1 = rect_mask(60, 80, 10, 10, 40, 40)
    m2 = ellipse_mask(60, 80, 20, 20, 60, 50)
    m3 = polygon_mask(60, 80, [(10, 10), (70, 10), (40, 55)])
    assert combine_masks(m1, m2, "add").max() == 255
    assert combine_masks(m1, m2, "subtract").shape == (60, 80)
    assert combine_masks(m1, m3, "intersect").shape == (60, 80)
    assert magic_wand_mask(img, (2, 2), tolerance=20).max() == 255
    assert color_range_mask(img, (30, 90, 200), tolerance=25).max() == 255
    assert object_select_mask(img, (15, 8, 65, 52)).shape == (60, 80)
    assert invert_mask(m1)[0, 0] == 255
    assert expand_mask(m1, 3).sum() > m1.sum()
    assert contract_mask(m1, 3).sum() < m1.sum()
    assert feather_mask(m1, 3).shape == (60, 80)
    cut = apply_mask_to_rgba(img, m1, keep_inside=True)
    assert cut[0, 0, 3] == 0 and cut[25, 25, 3] == 255


def test_cutout_and_background_replacement():
    img = _scene(80, 60)
    b1 = remove_bg_smart_border(img, tolerance=25, feather=1)
    assert b1[0, 0, 3] == 0
    b2 = remove_bg_color(img, (245, 245, 245), tolerance=20)
    assert b2[0, 0, 3] == 0
    ai_res = remove_background_ai(img, CutoutOptions(mode="general"))
    assert ai_res.shape == img.shape
    for kind in ("transparent", "solid", "gradient", "blur_original"):
        rep = replace_background(b1, original_rgba=img, options=BackgroundOptions(kind=kind, shadow_enabled=True))
        assert rep.shape == img.shape


def test_enhance_presets_and_ai_tools():
    img = _scene(40, 30)
    for preset in ENHANCE_PRESETS:
        out = upscale_and_enhance(img, EnhanceOptions(scale=2.0, preset=preset))
        assert out.shape == (60, 80, 4)
    assert deblur_image(img, 40).shape == img.shape
    assert restore_image(img).shape == img.shape
    assert len(ai_mgr.get_model_statuses()) >= 1
    assert ai_mgr.ai_sketch_to_line_art(img).shape == img.shape
    assert ai_mgr.ai_photo_to_illustration(img).shape == img.shape
