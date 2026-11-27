"""Tests for multi-format image conversion and batch processing automation."""

from __future__ import annotations

import os

import numpy as np
import pytest

from lasercraft.batch.pipeline import (
    BUILTIN_PRESETS,
    BatchStep,
    collect_input_files,
    load_preset,
    run_batch,
    save_preset,
)
from lasercraft.core.tasks import CancelToken
from lasercraft.io.formats import ExportOptions, avif_supported, export_image, format_output_name, load_image


def _make_image(w: int = 96, h: int = 64) -> np.ndarray:
    img = np.zeros((h, w, 4), dtype=np.uint8)
    img[:, :, 3] = 255
    img[10:54, 15:80, :3] = [40, 140, 230]
    img[20:44, 30:65, :3] = [240, 80, 60]
    return img


@pytest.mark.parametrize("fmt,ext", [
    ("PNG", ".png"),
    ("JPG", ".jpg"),
    ("WEBP", ".webp"),
    ("BMP", ".bmp"),
    ("TIFF", ".tiff"),
    ("GIF", ".gif"),
    ("ICO", ".ico"),
    ("PDF", ".pdf"),
    ("SVG", ".svg"),
])
def test_export_and_import_formats(qapp, tmp_path, fmt, ext):
    img = _make_image()
    out = str(tmp_path / f"sample{ext}")
    opts = ExportOptions(format=fmt, quality=88, resize_enabled=(fmt == "PNG"), width=48, height=0, keep_aspect=True)
    info = export_image(img, out, opts)
    assert os.path.isfile(out)
    assert info["bytes"] > 0
    if fmt == "PNG":
        assert info["width"] == 48 and info["height"] == 32
    if fmt != "PDF":
        reloaded, _ = load_image(out)
        assert reloaded.ndim == 3 and reloaded.shape[2] == 4


def test_avif_if_supported(tmp_path):
    if not avif_supported():
        pytest.skip("AVIF not supported in this Pillow build")
    out = str(tmp_path / "test.avif")
    info = export_image(_make_image(), out, ExportOptions(format="AVIF", quality=80))
    assert info["bytes"] > 0
    reloaded, _ = load_image(out)
    assert reloaded.shape == (64, 96, 4)


def test_naming_template():
    name = format_output_name("{name}_{w}x{h}_{index}", "photo", "WEBP", 800, 600, index=3)
    assert name == "photo_800x600_003.webp"


def test_batch_pipeline_and_presets(tmp_path):
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    export_image(_make_image(), str(in_dir / "a.png"), ExportOptions(format="PNG"))
    export_image(_make_image(), str(in_dir / "b.png"), ExportOptions(format="PNG"))
    (in_dir / "corrupt.png").write_bytes(b"not a valid png")

    files = collect_input_files([str(in_dir)])
    assert len(files) == 3

    steps = [
        BatchStep("resize", {"width": 64, "height": 64, "keep_aspect": True}),
        BatchStep("adjust", {"kind": "grayscale", "params": {}}),
    ]
    results = run_batch(files, str(out_dir), steps, ExportOptions(format="WEBP", quality=85))
    assert len(results) == 3
    assert sum(1 for r in results if r.ok) == 2
    assert sum(1 for r in results if not r.ok) == 1

    # Preset save/load roundtrip
    preset_path = str(tmp_path / "preset.json")
    save_preset(BUILTIN_PRESETS[0], preset_path)
    loaded = load_preset(preset_path)
    assert loaded.name == BUILTIN_PRESETS[0].name

    # Cancellation
    tok = CancelToken()
    tok.cancel()
    with pytest.raises(Exception):
        run_batch(files, str(out_dir), steps, ExportOptions(format="PNG"), token=tok)
