"""Multi-track video & audio editing engine for LaserCraft Studio's Video workspace."""

from .engine import FrameReaderCache, probe_media, render_video_frame
from .exporter import export_video_project, video_codec_capabilities
from .model import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    AudioClip,
    ClipColorGrade,
    MediaAsset,
    VideoClip,
    VideoProject,
)

__all__ = [
    "AUDIO_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "AudioClip",
    "ClipColorGrade",
    "FrameReaderCache",
    "MediaAsset",
    "VideoClip",
    "VideoProject",
    "export_video_project",
    "probe_media",
    "render_video_frame",
    "video_codec_capabilities",
]
