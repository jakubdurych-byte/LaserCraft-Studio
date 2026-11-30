"""Data model for multi-track video/audio timeline editing (serializable to .lcproj v2)."""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field
from typing import Any

from lasercraft.motion.model import AnimatedProperty

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ogv"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac"}


def _uid() -> str:
    return uuid.uuid4().hex[:10]


@dataclass
class MediaAsset:
    id: str = field(default_factory=_uid)
    name: str = "Media"
    path: str = ""
    kind: str = "video"  # video | image | audio
    duration: float = 4.0
    width: int = 1280
    height: int = 720
    fps: float = 30.0
    has_audio: bool = False
    waveform: list[float] = field(default_factory=list)  # normalized 0..1 audio peaks

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "kind": self.kind,
            "duration": float(self.duration),
            "width": int(self.width),
            "height": int(self.height),
            "fps": float(self.fps),
            "has_audio": bool(self.has_audio),
            "waveform": [round(float(v), 3) for v in self.waveform[:96]],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "MediaAsset":
        return cls(
            id=str(d.get("id") or _uid()),
            name=str(d.get("name", "Media")),
            path=str(d.get("path", "")),
            kind=str(d.get("kind", "video")),
            duration=max(0.1, float(d.get("duration", 4.0))),
            width=max(1, int(d.get("width", 1280))),
            height=max(1, int(d.get("height", 720))),
            fps=max(1.0, float(d.get("fps", 30.0))),
            has_audio=bool(d.get("has_audio", False)),
            waveform=[float(x) for x in (d.get("waveform") or [])],
        )


@dataclass
class ClipColorGrade:
    brightness: float = 0.0
    contrast: float = 0.0
    saturation: float = 0.0
    temperature: float = 0.0

    def is_identity(self) -> bool:
        return (
            abs(self.brightness) < 1e-3
            and abs(self.contrast) < 1e-3
            and abs(self.saturation) < 1e-3
            and abs(self.temperature) < 1e-3
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "brightness": float(self.brightness),
            "contrast": float(self.contrast),
            "saturation": float(self.saturation),
            "temperature": float(self.temperature),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "ClipColorGrade":
        if not isinstance(d, dict):
            return cls()
        return cls(
            brightness=float(d.get("brightness", 0.0)),
            contrast=float(d.get("contrast", 0.0)),
            saturation=float(d.get("saturation", 0.0)),
            temperature=float(d.get("temperature", 0.0)),
        )


@dataclass
class VideoClip:
    id: str = field(default_factory=_uid)
    asset_id: str | None = None
    name: str = "Clip"
    kind: str = "video"  # video | image | title
    track_index: int = 0
    start: float = 0.0
    source_in: float = 0.0
    duration: float = 4.0
    speed: float = 1.0
    opacity: float = 100.0
    scale: float = 100.0
    pos_x: float = 0.0
    pos_y: float = 0.0
    transition_in: str = "none"  # none | fade | dissolve | wipe_left | slide_up
    transition_out: str = "none"  # none | fade
    transition_dur: float = 0.5
    color: ClipColorGrade = field(default_factory=ClipColorGrade)
    title_text: str = "LaserCraft Title"
    title_size: int = 56
    title_color: str = "#ffffff"
    title_bg: str | None = "#111827"
    volume: float = 100.0
    muted: bool = False
    keyframes: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def end(self) -> float:
        return self.start + self.duration

    def eval_prop(self, prop_name: str, local_t: float) -> float:
        base = float(getattr(self, prop_name, 0.0))
        raw = self.keyframes.get(prop_name)
        if not raw or not raw.get("keys"):
            return base
        ap = AnimatedProperty.from_dict(prop_name, raw)
        return ap.evaluate(local_t)

    def set_keyframe(self, prop_name: str, local_t: float, value: float, easing: str = "ease_in_out") -> None:
        raw = self.keyframes.get(prop_name)
        ap = AnimatedProperty.from_dict(prop_name, raw) if raw else AnimatedProperty(name=prop_name, default=float(getattr(self, prop_name, 0.0)))
        ap.set_keyframe(max(0.0, local_t), float(value), easing=easing)
        self.keyframes[prop_name] = ap.to_dict()

    def remove_keyframe(self, prop_name: str, local_t: float) -> bool:
        raw = self.keyframes.get(prop_name)
        if not raw:
            return False
        ap = AnimatedProperty.from_dict(prop_name, raw)
        removed = ap.remove_keyframe(local_t)
        self.keyframes[prop_name] = ap.to_dict()
        return removed

    def has_keyframe_at(self, prop_name: str, local_t: float) -> bool:
        raw = self.keyframes.get(prop_name)
        if not raw:
            return False
        return AnimatedProperty.from_dict(prop_name, raw).has_keyframe_at(local_t)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "asset_id": self.asset_id,
            "name": self.name,
            "kind": self.kind,
            "track_index": int(self.track_index),
            "start": float(self.start),
            "source_in": float(self.source_in),
            "duration": float(self.duration),
            "speed": float(self.speed),
            "opacity": float(self.opacity),
            "scale": float(self.scale),
            "pos_x": float(self.pos_x),
            "pos_y": float(self.pos_y),
            "transition_in": self.transition_in,
            "transition_out": self.transition_out,
            "transition_dur": float(self.transition_dur),
            "color": self.color.to_dict(),
            "title_text": self.title_text,
            "title_size": int(self.title_size),
            "title_color": self.title_color,
            "title_bg": self.title_bg,
            "volume": float(self.volume),
            "muted": bool(self.muted),
            "keyframes": copy.deepcopy(self.keyframes),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "VideoClip":
        return cls(
            id=str(d.get("id") or _uid()),
            asset_id=d.get("asset_id"),
            name=str(d.get("name", "Clip")),
            kind=str(d.get("kind", "video")),
            track_index=max(0, int(d.get("track_index", 0))),
            start=max(0.0, float(d.get("start", 0.0))),
            source_in=max(0.0, float(d.get("source_in", 0.0))),
            duration=max(0.1, float(d.get("duration", 4.0))),
            speed=max(0.1, min(8.0, float(d.get("speed", 1.0)))),
            opacity=max(0.0, min(100.0, float(d.get("opacity", 100.0)))),
            scale=max(5.0, min(500.0, float(d.get("scale", 100.0)))),
            pos_x=float(d.get("pos_x", 0.0)),
            pos_y=float(d.get("pos_y", 0.0)),
            transition_in=str(d.get("transition_in", "none")),
            transition_out=str(d.get("transition_out", "none")),
            transition_dur=max(0.05, float(d.get("transition_dur", 0.5))),
            color=ClipColorGrade.from_dict(d.get("color")),
            title_text=str(d.get("title_text", "LaserCraft Title")),
            title_size=max(8, int(d.get("title_size", 56))),
            title_color=str(d.get("title_color", "#ffffff")),
            title_bg=d.get("title_bg"),
            volume=max(0.0, min(200.0, float(d.get("volume", 100.0)))),
            muted=bool(d.get("muted", False)),
            keyframes=dict(d.get("keyframes") or {}),
        )


@dataclass
class AudioClip:
    id: str = field(default_factory=_uid)
    asset_id: str | None = None
    name: str = "Audio"
    track_index: int = 0
    start: float = 0.0
    source_in: float = 0.0
    duration: float = 5.0
    volume: float = 100.0
    muted: bool = False
    fade_in: float = 0.0
    fade_out: float = 0.0
    speed: float = 1.0

    @property
    def end(self) -> float:
        return self.start + self.duration

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "asset_id": self.asset_id,
            "name": self.name,
            "track_index": int(self.track_index),
            "start": float(self.start),
            "source_in": float(self.source_in),
            "duration": float(self.duration),
            "volume": float(self.volume),
            "muted": bool(self.muted),
            "fade_in": float(self.fade_in),
            "fade_out": float(self.fade_out),
            "speed": float(self.speed),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AudioClip":
        return cls(
            id=str(d.get("id") or _uid()),
            asset_id=d.get("asset_id"),
            name=str(d.get("name", "Audio")),
            track_index=max(0, int(d.get("track_index", 0))),
            start=max(0.0, float(d.get("start", 0.0))),
            source_in=max(0.0, float(d.get("source_in", 0.0))),
            duration=max(0.1, float(d.get("duration", 5.0))),
            volume=max(0.0, min(200.0, float(d.get("volume", 100.0)))),
            muted=bool(d.get("muted", False)),
            fade_in=max(0.0, float(d.get("fade_in", 0.0))),
            fade_out=max(0.0, float(d.get("fade_out", 0.0))),
            speed=max(0.25, min(4.0, float(d.get("speed", 1.0)))),
        )


@dataclass
class VideoProject:
    width: int = 1280
    height: int = 720
    fps: float = 30.0
    assets: dict[str, MediaAsset] = field(default_factory=dict)
    video_tracks: list[str] = field(default_factory=lambda: ["V1 Main", "V2 Overlay / Titles"])
    audio_tracks: list[str] = field(default_factory=lambda: ["A1 Audio"])
    video_clips: list[VideoClip] = field(default_factory=list)
    audio_clips: list[AudioClip] = field(default_factory=list)

    def total_duration(self) -> float:
        ends = [c.end for c in self.video_clips] + [c.end for c in self.audio_clips]
        return max(4.0, max(ends) if ends else 4.0)

    def find_clip(self, clip_id: str | None) -> VideoClip | AudioClip | None:
        if not clip_id:
            return None
        for c in self.video_clips:
            if c.id == clip_id:
                return c
        for c in self.audio_clips:
            if c.id == clip_id:
                return c
        return None

    def add_asset(self, asset: MediaAsset) -> MediaAsset:
        self.assets[asset.id] = asset
        return asset

    def next_free_time(self, track_index: int, is_audio: bool = False) -> float:
        clips = self.audio_clips if is_audio else self.video_clips
        ends = [c.end for c in clips if c.track_index == track_index]
        return max(ends) if ends else 0.0

    def split_clip(self, clip_id: str, at_time: float) -> tuple[VideoClip | AudioClip, VideoClip | AudioClip] | None:
        clip = self.find_clip(clip_id)
        if clip is None:
            return None
        if not (clip.start + 0.08 < at_time < clip.end - 0.08):
            return None
        left_dur = at_time - clip.start
        right_dur = clip.duration - left_dur
        right = copy.deepcopy(clip)
        right.id = _uid()
        right.start = at_time
        right.duration = right_dur
        right.source_in = clip.source_in + left_dur * clip.speed
        right.name = f"{clip.name} (2)"
        if isinstance(right, VideoClip):
            right.transition_in = "none"
            clip.transition_out = "none"
            clip.duration = left_dur
            self.video_clips.append(right)
        else:
            right.fade_in = 0.0
            clip.fade_out = 0.0
            clip.duration = left_dur
            self.audio_clips.append(right)
        return clip, right

    def trim_clip(self, clip_id: str, *, new_start: float | None = None, new_duration: float | None = None) -> bool:
        clip = self.find_clip(clip_id)
        if clip is None:
            return False
        if new_start is not None:
            ns = max(0.0, float(new_start))
            delta = ns - clip.start
            if new_duration is None:
                nd = max(0.15, clip.duration - delta)
                actual_delta = clip.duration - nd
                clip.start += actual_delta
                clip.source_in = max(0.0, clip.source_in + actual_delta * clip.speed)
                clip.duration = nd
            else:
                clip.start = ns
        if new_duration is not None:
            clip.duration = max(0.15, float(new_duration))
        return True

    def move_clip(self, clip_id: str, new_start: float, new_track: int | None = None) -> bool:
        clip = self.find_clip(clip_id)
        if clip is None:
            return False
        clip.start = max(0.0, float(new_start))
        if new_track is not None:
            max_tr = (len(self.audio_tracks) if isinstance(clip, AudioClip) else len(self.video_tracks)) - 1
            clip.track_index = max(0, min(max_tr, int(new_track)))
        return True

    def delete_clip(self, clip_id: str) -> bool:
        for lst in (self.video_clips, self.audio_clips):
            for i, c in enumerate(lst):
                if c.id == clip_id:
                    lst.pop(i)
                    return True
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": int(self.width),
            "height": int(self.height),
            "fps": float(self.fps),
            "assets": {k: a.to_dict() for k, a in self.assets.items()},
            "video_tracks": list(self.video_tracks),
            "audio_tracks": list(self.audio_tracks),
            "video_clips": [c.to_dict() for c in self.video_clips],
            "audio_clips": [c.to_dict() for c in self.audio_clips],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "VideoProject":
        if not isinstance(d, dict) or not d:
            return cls()
        proj = cls(
            width=max(64, int(d.get("width", 1280))),
            height=max(64, int(d.get("height", 720))),
            fps=max(1.0, min(120.0, float(d.get("fps", 30.0)))),
            video_tracks=[str(x) for x in (d.get("video_tracks") or ["V1 Main", "V2 Overlay / Titles"])],
            audio_tracks=[str(x) for x in (d.get("audio_tracks") or ["A1 Audio"])],
        )
        for k, ad in (d.get("assets") or {}).items():
            if isinstance(ad, dict):
                a = MediaAsset.from_dict(ad)
                a.id = k
                proj.assets[k] = a
        proj.video_clips = [VideoClip.from_dict(c) for c in (d.get("video_clips") or []) if isinstance(c, dict)]
        proj.audio_clips = [AudioClip.from_dict(c) for c in (d.get("audio_clips") or []) if isinstance(c, dict)]
        return proj
