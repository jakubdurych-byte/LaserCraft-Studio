"""Video project renderer & exporter (MP4 / MOV / WebM with multi-track FFmpeg audio mixing + OpenCV fallback)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Any, Callable

import cv2
import numpy as np

from .engine import FrameReaderCache, render_video_frame
from .model import VideoProject


def video_codec_capabilities() -> dict[str, Any]:
    """Truthfully detect available video/audio codecs on this system."""
    ffmpeg = shutil.which("ffmpeg")
    return {
        "ffmpeg": ffmpeg is not None,
        "mp4": True,
        "mov": ffmpeg is not None,
        "webm": ffmpeg is not None,
        "audio_mix": ffmpeg is not None,
        "summary": (
            "FFmpeg available — MP4 (H.264/AAC), MOV, WebM (VP9/Opus) & audio mixing supported."
            if ffmpeg
            else "FFmpeg not found — MP4 video fallback via OpenCV (no audio/WebM/MOV). Install ffmpeg for full codec support."
        ),
    }


def _collect_audio_segments(project: VideoProject) -> list[dict[str, Any]]:
    segs: list[dict[str, Any]] = []
    for ac in project.audio_clips:
        if ac.muted or ac.volume <= 0.0:
            continue
        asset = project.assets.get(ac.asset_id or "")
        if asset and asset.path and os.path.isfile(asset.path):
            segs.append({
                "path": asset.path,
                "start": ac.start,
                "source_in": ac.source_in,
                "duration": ac.duration,
                "volume": ac.volume / 100.0,
                "fade_in": ac.fade_in,
                "fade_out": ac.fade_out,
                "speed": ac.speed,
            })
    for vc in project.video_clips:
        if vc.kind != "video" or vc.muted or vc.volume <= 0.0:
            continue
        asset = project.assets.get(vc.asset_id or "")
        if asset and asset.has_audio and asset.path and os.path.isfile(asset.path):
            segs.append({
                "path": asset.path,
                "start": vc.start,
                "source_in": vc.source_in,
                "duration": vc.duration,
                "volume": vc.volume / 100.0,
                "fade_in": 0.0,
                "fade_out": 0.0,
                "speed": vc.speed,
            })
    return segs


def export_video_project(
    project: VideoProject,
    output_path: str,
    *,
    fmt: str = "mp4",
    width: int | None = None,
    height: int | None = None,
    fps: float | None = None,
    bitrate_kbps: int = 5000,
    quality_preset: str = "medium",
    include_audio: bool = True,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Render ``project`` timeline to MP4, MOV, or WebM with optional multi-track audio mixing."""
    eff_fps = max(1.0, float(fps if fps is not None else project.fps))
    tw = int(width if width is not None else project.width)
    th = int(height if height is not None else project.height)
    # Even dimensions required for YUV420p encoders
    tw = max(2, tw + (tw % 2))
    th = max(2, th + (th % 2))
    scale = min(tw / max(1, project.width), th / max(1, project.height))

    dur = max(0.2, project.total_duration())
    n_frames = max(1, int(round(dur * eff_fps)))
    ext = fmt.lower().lstrip(".")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")

    if ext in ("webm", "mov") and not ffmpeg:
        raise RuntimeError(f"{ext.upper()} export requires FFmpeg on PATH. Install ffmpeg or export as MP4.")

    cache = FrameReaderCache()
    try:
        if ffmpeg:
            audio_segs = _collect_audio_segments(project) if include_audio else []
            cmd: list[str] = [
                ffmpeg, "-y",
                "-f", "rawvideo", "-pix_fmt", "bgr24",
                "-s", f"{tw}x{th}", "-r", f"{eff_fps:.3f}",
                "-i", "pipe:0",
            ]
            filter_parts: list[str] = []
            mix_labels: list[str] = []
            for idx, seg in enumerate(audio_segs):
                cmd += ["-i", seg["path"]]
                inp_i = idx + 1
                src_dur = max(0.05, seg["duration"] * seg["speed"])
                chain = [
                    f"atrim=start={seg['source_in']:.3f}:duration={src_dur:.3f}",
                    "asetpts=PTS-STARTPTS",
                ]
                if abs(seg["speed"] - 1.0) > 0.02 and 0.5 <= seg["speed"] <= 2.0:
                    chain.append(f"atempo={seg['speed']:.3f}")
                if seg["fade_in"] > 0.02:
                    chain.append(f"afade=t=in:st=0:d={seg['fade_in']:.3f}")
                if seg["fade_out"] > 0.02:
                    st_out = max(0.0, seg["duration"] - seg["fade_out"])
                    chain.append(f"afade=t=out:st={st_out:.3f}:d={seg['fade_out']:.3f}")
                chain.append(f"volume={seg['volume']:.3f}")
                chain.append("aformat=sample_rates=44100:channel_layouts=stereo")
                delay_ms = int(round(seg["start"] * 1000.0))
                if delay_ms > 0:
                    chain.append(f"adelay={delay_ms}:all=1")
                chain.append("apad")
                lbl = f"a{idx}"
                filter_parts.append(f"[{inp_i}:a]{','.join(chain)}[{lbl}]")
                mix_labels.append(f"[{lbl}]")

            if mix_labels:
                if len(mix_labels) == 1:
                    cmd += ["-filter_complex", ";".join(filter_parts), "-map", "0:v", "-map", mix_labels[0]]
                else:
                    filter_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0[aout]")
                    cmd += ["-filter_complex", ";".join(filter_parts), "-map", "0:v", "-map", "[aout]"]
                cmd += ["-t", f"{dur:.3f}"]

            if ext == "webm":
                cmd += ["-c:v", "libvpx-vp9", "-b:v", f"{bitrate_kbps}k", "-pix_fmt", "yuv420p"]
                if mix_labels:
                    cmd += ["-c:a", "libopus", "-b:a", "128k"]
            elif ext == "mov":
                cmd += ["-c:v", "libx264", "-preset", quality_preset, "-b:v", f"{bitrate_kbps}k", "-pix_fmt", "yuv420p"]
                if mix_labels:
                    cmd += ["-c:a", "aac", "-b:a", "192k"]
            else:
                cmd += ["-c:v", "libx264", "-preset", quality_preset, "-b:v", f"{bitrate_kbps}k", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
                if mix_labels:
                    cmd += ["-c:a", "aac", "-b:a", "192k"]
            cmd.append(output_path)

            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            assert proc.stdin is not None
            try:
                for i in range(n_frames):
                    t = i / eff_fps
                    rgba = render_video_frame(project, t, scale=scale, reader_cache=cache)
                    if rgba.shape[1] != tw or rgba.shape[0] != th:
                        rgba = cv2.resize(rgba, (tw, th), interpolation=cv2.INTER_AREA)
                    bgr = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
                    proc.stdin.write(bgr.tobytes())
                    if on_progress:
                        on_progress((i + 1) / n_frames, f"Rendering frame {i + 1}/{n_frames}")
            except BrokenPipeError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
            rc = proc.wait()
            if rc != 0:
                raise RuntimeError(f"FFmpeg video render failed (code {rc}): {err[-350:]}")
        else:
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            vw = cv2.VideoWriter(output_path, fourcc, eff_fps, (tw, th))
            if not vw.isOpened():
                raise RuntimeError("OpenCV VideoWriter could not open output video file.")
            for i in range(n_frames):
                t = i / eff_fps
                rgba = render_video_frame(project, t, scale=scale, reader_cache=cache)
                if rgba.shape[1] != tw or rgba.shape[0] != th:
                    rgba = cv2.resize(rgba, (tw, th), interpolation=cv2.INTER_AREA)
                vw.write(cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR))
                if on_progress:
                    on_progress((i + 1) / n_frames, f"Rendering frame {i + 1}/{n_frames}")
            vw.release()
    finally:
        cache.close()

    return {
        "path": output_path,
        "format": ext.upper(),
        "width": tw,
        "height": th,
        "fps": eff_fps,
        "frames": n_frames,
        "bytes": os.path.getsize(output_path),
    }
