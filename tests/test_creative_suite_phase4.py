"""Phase 4 tests: Multi-track Video engine, probing, split/trim/move, transitions, color, titles, audio & export."""

from __future__ import annotations

import math
import os
import struct
import wave

import cv2
import numpy as np
import pytest

from lasercraft.core.document import Document
from lasercraft.core.project import load_project, save_project
from lasercraft.io.formats import ExportOptions, export_image
from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.workspaces.video_workspace import VideoRenderDialog
from lasercraft.video import (
    AudioClip,
    VideoClip,
    VideoProject,
    export_video_project,
    probe_media,
    render_video_frame,
    video_codec_capabilities,
)


@pytest.fixture()
def isolated_p4_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def _make_sample_mp4(path: str, w: int = 160, h: int = 120, fps: float = 10.0, frames: int = 20) -> str:
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for i in range(frames):
        bgr = np.zeros((h, w, 3), dtype=np.uint8)
        bgr[:, :, 0] = min(255, 40 + i * 10)
        bgr[:, :, 2] = max(0, 220 - i * 8)
        cv2.rectangle(bgr, (10 + i * 4, 20), (50 + i * 4, 80), (255, 255, 255), -1)
        vw.write(bgr)
    vw.release()
    return path


def _make_sample_wav(path: str, duration_s: float = 1.5, freq: float = 440.0, sr: int = 8000) -> str:
    n = int(duration_s * sr)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        data = b"".join(struct.pack("<h", int(12000 * math.sin(2.0 * math.pi * freq * i / sr))) for i in range(n))
        wf.writeframes(data)
    return path


def test_video_engine_timeline_ops_render_and_export(qtbot, tmp_path):
    mp4_in = _make_sample_mp4(str(tmp_path / "clip.mp4"))
    wav_in = _make_sample_wav(str(tmp_path / "tone.wav"))
    img_in = str(tmp_path / "logo.png")
    export_image(np.full((60, 80, 4), (245, 158, 11, 220), dtype=np.uint8), img_in, ExportOptions(format="PNG"))

    a_vid = probe_media(mp4_in)
    a_aud = probe_media(wav_in)
    a_img = probe_media(img_in)
    assert a_vid.kind == "video" and a_vid.width == 160 and a_vid.duration >= 1.5
    assert a_aud.kind == "audio" and a_aud.has_audio is True and a_aud.duration >= 1.0
    assert a_img.kind == "image" and a_img.width == 80

    proj = VideoProject(width=320, height=240, fps=10.0)
    proj.add_asset(a_vid)
    proj.add_asset(a_aud)
    proj.add_asset(a_img)

    vc = VideoClip(asset_id=a_vid.id, name="Main", kind="video", track_index=0, start=0.0, duration=2.0, speed=1.0, transition_in="fade", transition_dur=0.4)
    ic = VideoClip(asset_id=a_img.id, name="Logo", kind="image", track_index=1, start=0.4, duration=1.2, scale=50.0, pos_x=40.0, transition_in="wipe_left")
    tc = VideoClip(name="Headline", kind="title", track_index=1, start=0.0, duration=1.0, title_text="Studio 3.0", title_size=42)
    ac = AudioClip(asset_id=a_aud.id, name="Tone", track_index=0, start=0.2, duration=1.2, volume=80.0, fade_in=0.2, fade_out=0.2)
    proj.video_clips.extend([vc, ic, tc])
    proj.audio_clips.append(ac)

    # Split clip at t=0.8s and verify exact source_in & durations
    split_res = proj.split_clip(vc.id, 0.8)
    assert split_res is not None
    c_left, c_right = split_res
    assert abs(c_left.duration - 0.8) < 1e-4
    assert abs(c_right.start - 0.8) < 1e-4
    assert abs(c_right.source_in - 0.8) < 1e-4

    # Trim & move & clip keyframes + color grade
    proj.trim_clip(c_right.id, new_duration=0.9)
    assert abs(c_right.duration - 0.9) < 1e-4
    c_right.color.brightness = 25.0
    c_right.set_keyframe("scale", 0.0, 100.0)
    c_right.set_keyframe("scale", 0.9, 130.0)
    assert abs(c_right.eval_prop("scale", 0.45) - 115.0) < 1.0

    # Render frames at different timestamps
    f0 = render_video_frame(proj, 0.1)
    f1 = render_video_frame(proj, 1.0)
    assert f0.shape == (240, 320, 4)
    assert not np.array_equal(f0, f1)

    # Round-trip inside unified .lcproj v2
    doc = Document(320, 240, name="VidProj")
    doc.video_data = proj.to_dict()
    lcproj = str(tmp_path / "vid.lcproj")
    save_project(doc, lcproj)
    loaded_proj = VideoProject.from_dict(load_project(lcproj).video_data)
    assert len(loaded_proj.video_clips) == len(proj.video_clips)
    assert len(loaded_proj.audio_clips) == 1

    # Real video render to MP4 (with audio mix when ffmpeg present)
    out_mp4 = str(tmp_path / "rendered.mp4")
    res = export_video_project(proj, out_mp4, fmt="mp4", width=160, height=120, fps=8.0, bitrate_kbps=800)
    assert res["frames"] >= 8 and os.path.getsize(out_mp4) > 500

    caps = video_codec_capabilities()
    if caps["webm"]:
        out_webm = str(tmp_path / "rendered.webm")
        res_w = export_video_project(proj, out_webm, fmt="webm", width=160, height=120, fps=6.0, bitrate_kbps=500)
        assert os.path.getsize(out_webm) > 400


def test_video_workspace_ui_and_cross_workspace_bridge(qtbot, tmp_path, isolated_p4_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        win.load_sample_artwork()
        # Cross-workspace handoff: send active canvas artwork directly into Video Studio as an overlay clip!
        win.send_to_workspace("video")
        vw = win.video_workspace
        assert win.main_stack.currentWidget() is vw
        assert len(vw.project.video_clips) >= 1
        assert vw.media_list.count() >= 1

        # Add a Title clip, split it, add tracks, verify monitor renders & Render dialog opens cleanly
        title_clip = vw.add_title_clip("Hello Resolve")
        vw.set_time(title_clip.start + 1.2)
        assert vw.split_selected_clip() is True
        assert len(vw.project.video_clips) >= 3
        vw.add_video_track()
        vw.add_audio_track()
        assert len(vw.project.video_tracks) == 3
        assert len(vw.project.audio_tracks) == 2
        assert vw.monitor._qimg is not None

        rdlg = VideoRenderDialog(vw.project, vw)
        qtbot.addWidget(rdlg)
        rdlg.show()
        rdlg.reject()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
