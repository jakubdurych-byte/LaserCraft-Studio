"""Animation exporters: Animated GIF, Animated WebP, PNG Sequence, and MP4 / WebM / MOV video."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Callable

import cv2
import numpy as np
from PIL import Image

from lasercraft.core.document import Document
from .model import MotionComposition
from .renderer import render_motion_frame


def _render_frames(
    doc: Document,
    comp: MotionComposition,
    *,
    fps: float | None = None,
    scale: float = 1.0,
    on_progress: Callable[[float, str], None] | None = None,
) -> tuple[list[np.ndarray], float]:
    eff_fps = max(1.0, float(fps if fps is not None else comp.fps))
    n_frames = max(1, int(round(comp.duration * eff_fps)))
    frames: list[np.ndarray] = []
    for i in range(n_frames):
        t = i / eff_fps
        frames.append(render_motion_frame(doc, comp, t, scale=scale))
        if on_progress:
            on_progress((i + 1) / n_frames, f"Rendering frame {i + 1}/{n_frames}")
    return frames, eff_fps


def export_animation_gif(
    doc: Document,
    comp: MotionComposition,
    output_path: str,
    *,
    fps: float | None = None,
    scale: float = 1.0,
    loop: int = 0,
    colors: int = 255,
    bg_color: tuple[int, int, int] = (20, 22, 28),
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, int | str]:
    frames, eff_fps = _render_frames(doc, comp, fps=fps, scale=scale, on_progress=on_progress)
    pil_frames: list[Image.Image] = []
    n_cols = max(16, min(255, int(colors)))
    for arr in frames:
        im = Image.fromarray(arr, mode="RGBA")
        alpha = im.split()[3]
        matte = Image.new("RGB", im.size, bg_color)
        matte.paste(im, mask=alpha)
        p_im = matte.convert("P", palette=Image.Palette.ADAPTIVE, colors=n_cols)
        pil_frames.append(p_im)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    dur_ms = max(15, int(round(1000.0 / eff_fps)))
    pil_frames[0].save(
        output_path,
        format="GIF",
        save_all=True,
        append_images=pil_frames[1:],
        duration=dur_ms,
        loop=int(loop),
        optimize=True,
    )
    return {"path": output_path, "format": "GIF", "frames": len(frames), "bytes": os.path.getsize(output_path)}


def export_animation_webp(
    doc: Document,
    comp: MotionComposition,
    output_path: str,
    *,
    fps: float | None = None,
    scale: float = 1.0,
    quality: int = 85,
    loop: int = 0,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, int | str]:
    frames, eff_fps = _render_frames(doc, comp, fps=fps, scale=scale, on_progress=on_progress)
    pil_frames = [Image.fromarray(arr, mode="RGBA") for arr in frames]
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    dur_ms = max(15, int(round(1000.0 / eff_fps)))
    pil_frames[0].save(
        output_path,
        format="WEBP",
        save_all=True,
        append_images=pil_frames[1:],
        duration=dur_ms,
        loop=int(loop),
        quality=int(quality),
        method=4,
    )
    return {"path": output_path, "format": "WEBP", "frames": len(frames), "bytes": os.path.getsize(output_path)}


def export_png_sequence(
    doc: Document,
    comp: MotionComposition,
    output_dir: str,
    *,
    stem: str = "frame",
    fps: float | None = None,
    scale: float = 1.0,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, int | str]:
    frames, _eff_fps = _render_frames(doc, comp, fps=fps, scale=scale, on_progress=on_progress)
    os.makedirs(output_dir, exist_ok=True)
    total_bytes = 0
    for idx, arr in enumerate(frames, start=1):
        fpath = os.path.join(output_dir, f"{stem}_{idx:04d}.png")
        Image.fromarray(arr, mode="RGBA").save(fpath, format="PNG", compress_level=4)
        total_bytes += os.path.getsize(fpath)
    return {"path": output_dir, "format": "PNG_SEQUENCE", "frames": len(frames), "bytes": total_bytes}


def export_animation_video(
    doc: Document,
    comp: MotionComposition,
    output_path: str,
    *,
    fps: float | None = None,
    scale: float = 1.0,
    bg_color: tuple[int, int, int] = (18, 20, 26),
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, int | str]:
    """Export Motion composition to MP4 / MOV / WebM via FFmpeg (with OpenCV MP4 fallback)."""
    frames, eff_fps = _render_frames(doc, comp, fps=fps, scale=scale, on_progress=on_progress)
    h, w = frames[0].shape[:2]
    # Ensure even dimensions for YUV420p video codecs
    ew = w if w % 2 == 0 else w + 1
    eh = h if h % 2 == 0 else h + 1

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    ext = os.path.splitext(output_path)[1].lower()
    ffmpeg = shutil.which("ffmpeg")

    def _to_bgr_even(arr: np.ndarray) -> np.ndarray:
        a = arr[:, :, 3:4].astype(np.float32) / 255.0
        bg = np.array(bg_color, dtype=np.float32)[None, None, :]
        rgb = np.clip(np.round(arr[:, :, :3].astype(np.float32) * a + bg * (1.0 - a)), 0, 255).astype(np.uint8)
        if ew != w or eh != h:
            canvas = np.zeros((eh, ew, 3), dtype=np.uint8)
            canvas[:, :] = bg_color
            canvas[:h, :w] = rgb
            rgb = canvas
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    if ffmpeg:
        cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{ew}x{eh}", "-r", f"{eff_fps:.3f}",
            "-i", "pipe:0",
        ]
        if ext == ".webm":
            cmd += ["-c:v", "libvpx-vp9", "-b:v", "2M", "-pix_fmt", "yuv420p", output_path]
        elif ext == ".mov":
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", output_path]
        else:
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart", output_path]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        for arr in frames:
            proc.stdin.write(_to_bgr_even(arr).tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg animation export failed (code {rc}): {err[-300:]}")
    else:
        if ext == ".webm":
            raise RuntimeError("WebM export requires FFmpeg. Install ffmpeg or export to MP4/GIF/WebP.")
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        vw = cv2.VideoWriter(output_path, fourcc, eff_fps, (ew, eh))
        if not vw.isOpened():
            raise RuntimeError("OpenCV VideoWriter failed to open output video file.")
        for arr in frames:
            vw.write(_to_bgr_even(arr))
        vw.release()

    return {"path": output_path, "format": ext.lstrip(".").upper() or "MP4", "frames": len(frames), "bytes": os.path.getsize(output_path)}
