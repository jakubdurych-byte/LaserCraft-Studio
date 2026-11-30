"""Media probing, cached frame decoding, audio waveform peaks, and multi-track video compositor."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from typing import Any

import cv2
import numpy as np
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen

from lasercraft.core.render import qimage_from_rgba, rgba_from_qimage
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS, load_image
from lasercraft.motion.model import eval_easing
from lasercraft.raster.adjustments import adjust_basic
from .model import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS, MediaAsset, VideoClip, VideoProject


def _extract_waveform_peaks(path: str, bins: int = 64) -> list[float]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not os.path.isfile(path):
        return []
    try:
        cmd = [
            ffmpeg, "-v", "error", "-i", path,
            "-vn", "-ac", "1", "-ar", "4000", "-f", "s16le", "pipe:1",
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, check=False)
        if not res.stdout:
            return []
        samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return []
        chunks = np.array_split(np.abs(samples), max(1, min(bins, samples.size)))
        peaks = [float(c.max()) / 32768.0 if c.size else 0.0 for c in chunks]
        mx = max(peaks) if peaks else 1.0
        if mx > 1e-4:
            peaks = [min(1.0, p / mx) for p in peaks]
        return peaks
    except Exception:
        return []


def probe_media(path: str) -> MediaAsset:
    """Inspect a video, image, or audio file and return a populated MediaAsset."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Media file not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    name = os.path.splitext(os.path.basename(path))[0]

    if ext in SUPPORTED_INPUT_EXTENSIONS and ext not in VIDEO_EXTENSIONS and ext not in AUDIO_EXTENSIONS:
        rgba, _ = load_image(path)
        return MediaAsset(
            name=name,
            path=os.path.abspath(path),
            kind="image",
            duration=4.0,
            width=int(rgba.shape[1]),
            height=int(rgba.shape[0]),
            fps=30.0,
            has_audio=False,
        )

    is_audio = ext in AUDIO_EXTENSIONS
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            cmd = [
                ffprobe, "-v", "error", "-show_format", "-show_streams",
                "-of", "json", path,
            ]
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=8).decode("utf-8", errors="replace")
            info = json.loads(out)
            streams = info.get("streams", [])
            fmt_dur = float((info.get("format") or {}).get("duration") or 0.0)
            v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
            a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
            dur = fmt_dur
            if dur <= 0.05 and v_stream and v_stream.get("duration"):
                dur = float(v_stream["duration"])
            if dur <= 0.05 and a_stream and a_stream.get("duration"):
                dur = float(a_stream["duration"])
            dur = max(0.25, dur or 4.0)
            if v_stream and not is_audio:
                w = int(v_stream.get("width") or 1280)
                h = int(v_stream.get("height") or 720)
                rfr = str(v_stream.get("r_frame_rate") or "30/1")
                try:
                    num, den = rfr.split("/")
                    fps = float(num) / max(1.0, float(den))
                except Exception:
                    fps = 30.0
                fps = max(1.0, min(120.0, fps))
                wf = _extract_waveform_peaks(path) if a_stream else []
                return MediaAsset(
                    name=name,
                    path=os.path.abspath(path),
                    kind="video",
                    duration=dur,
                    width=w,
                    height=h,
                    fps=fps,
                    has_audio=a_stream is not None,
                    waveform=wf,
                )
            wf = _extract_waveform_peaks(path)
            return MediaAsset(
                name=name,
                path=os.path.abspath(path),
                kind="audio",
                duration=dur,
                width=0,
                height=0,
                fps=30.0,
                has_audio=True,
                waveform=wf,
            )
        except Exception:
            pass

    # Fallback via OpenCV for video files when ffprobe isn't installed
    if not is_audio:
        cap = cv2.VideoCapture(path)
        if cap.isOpened():
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
            cap.release()
            dur = max(0.25, frames / max(1.0, fps)) if frames > 0 else 4.0
            return MediaAsset(
                name=name,
                path=os.path.abspath(path),
                kind="video",
                duration=dur,
                width=w,
                height=h,
                fps=max(1.0, min(120.0, fps)),
                has_audio=False,
            )

    return MediaAsset(
        name=name,
        path=os.path.abspath(path),
        kind="audio" if is_audio else "video",
        duration=4.0,
        has_audio=is_audio,
    )


class FrameReaderCache:
    """Lightweight video/image reader cache for snappy timeline scrubbing and rendering."""

    def __init__(self) -> None:
        self._images: dict[str, np.ndarray] = {}
        self._caps: dict[str, cv2.VideoCapture] = {}

    def get_image(self, path: str) -> np.ndarray | None:
        if not path or not os.path.isfile(path):
            return None
        arr = self._images.get(path)
        if arr is None:
            try:
                arr, _ = load_image(path)
                self._images[path] = arr
            except Exception:
                return None
        return arr

    def get_video_frame(self, path: str, source_sec: float, fps: float = 30.0) -> np.ndarray | None:
        if not path or not os.path.isfile(path):
            return None
        cap = self._caps.get(path)
        if cap is None or not cap.isOpened():
            cap = cv2.VideoCapture(path)
            if not cap.isOpened():
                return None
            self._caps[path] = cap
        target_frame = max(0, int(round(max(0.0, source_sec) * max(1.0, fps))))
        cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
        ok, bgr = cap.read()
        if not ok or bgr is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, bgr = cap.read()
            if not ok or bgr is None:
                return None
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        rgba[:, :, :3] = rgb
        rgba[:, :, 3] = 255
        return rgba

    def close(self) -> None:
        for cap in self._caps.values():
            try:
                cap.release()
            except Exception:
                pass
        self._caps.clear()
        self._images.clear()


def _render_title_clip(clip: VideoClip, width: int, height: int) -> np.ndarray:
    qimg = QImage(width, height, QImage.Format.Format_RGBA8888_Premultiplied)
    qimg.fill(Qt.GlobalColor.transparent)
    p = QPainter(qimg)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    font = QFont("Sans Serif")
    font.setPixelSize(max(12, int(round(clip.title_size * (height / 720.0)))))
    font.setBold(True)
    p.setFont(font)
    metrics = p.fontMetrics()
    text = clip.title_text or "Title"
    rect = metrics.boundingRect(QRectF(0, 0, width * 0.88, height * 0.8).toRect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
    box = QRectF(
        (width - rect.width()) * 0.5 - 24,
        (height - rect.height()) * 0.5 - 14,
        rect.width() + 48,
        rect.height() + 28,
    )
    if clip.title_bg:
        bg = QColor(clip.title_bg)
        bg.setAlpha(185)
        p.setBrush(bg)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(box, 10, 10)
    p.setPen(QColor(clip.title_color or "#ffffff"))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
    p.end()
    return rgba_from_qimage(qimg)


def render_video_frame(
    project: VideoProject,
    t: float,
    *,
    scale: float = 1.0,
    reader_cache: FrameReaderCache | None = None,
) -> np.ndarray:
    """Composite all active multi-track video/image/title clips at timeline timestamp ``t`` -> RGBA."""
    s = max(0.1, float(scale))
    out_w = max(2, int(round(project.width * s)))
    out_h = max(2, int(round(project.height * s)))

    qimg = QImage(out_w, out_h, QImage.Format.Format_RGBA8888_Premultiplied)
    qimg.fill(QColor(12, 14, 18, 255))
    painter = QPainter(qimg)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    owns_cache = reader_cache is None
    cache = reader_cache or FrameReaderCache()
    try:
        # Render bottom track (0) -> top track (N-1)
        active_clips = [c for c in project.video_clips if c.start <= t < c.end]
        active_clips.sort(key=lambda c: (c.track_index, c.start))

        for clip in active_clips:
            local_t = max(0.0, t - clip.start)
            frame: np.ndarray | None = None
            if clip.kind == "title":
                frame = _render_title_clip(clip, out_w, out_h)
            elif clip.asset_id and clip.asset_id in project.assets:
                asset = project.assets[clip.asset_id]
                if asset.kind == "image":
                    frame = cache.get_image(asset.path)
                elif asset.kind == "video":
                    src_t = clip.source_in + local_t * clip.speed
                    frame = cache.get_video_frame(asset.path, src_t, fps=asset.fps)

            if frame is None:
                continue

            # Basic clip color correction
            if not clip.color.is_identity():
                frame = adjust_basic(
                    frame,
                    brightness=clip.color.brightness,
                    contrast=clip.color.contrast,
                    saturation=clip.color.saturation,
                    temperature=clip.color.temperature,
                )

            opacity = clip.eval_prop("opacity", local_t) / 100.0
            clip_scale = clip.eval_prop("scale", local_t) / 100.0
            px = clip.eval_prop("pos_x", local_t) * s
            py = clip.eval_prop("pos_y", local_t) * s

            # Transitions
            td = max(0.05, min(clip.transition_dur, clip.duration * 0.5))
            wipe_clip_rect: QRectF | None = None
            if clip.transition_in != "none" and local_t < td:
                u = eval_easing(local_t / td, "ease_out")
                if clip.transition_in in ("fade", "dissolve"):
                    opacity *= u
                elif clip.transition_in == "slide_up":
                    py += (1.0 - u) * out_h * 0.35
                    opacity *= u
                elif clip.transition_in == "wipe_left":
                    wipe_clip_rect = QRectF(0, 0, out_w * u, out_h)
            if clip.transition_out == "fade" and (clip.duration - local_t) < td:
                u = eval_easing((clip.duration - local_t) / td, "ease_out")
                opacity *= u

            opacity = max(0.0, min(1.0, opacity))
            if opacity <= 0.001:
                continue

            fh, fw = frame.shape[:2]
            fit = min(out_w / max(1, fw), out_h / max(1, fh))
            dw = fw * fit * clip_scale
            dh = fh * fit * clip_scale
            dx = (out_w - dw) * 0.5 + px
            dy = (out_h - dh) * 0.5 + py

            painter.save()
            if wipe_clip_rect is not None:
                painter.setClipRect(wipe_clip_rect)
            painter.setOpacity(opacity)
            painter.drawImage(QRectF(dx, dy, dw, dh), qimage_from_rgba(frame, premultiplied=True))
            painter.restore()
    finally:
        painter.end()
        if owns_cache:
            cache.close()

    return rgba_from_qimage(qimg)
