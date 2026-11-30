"""Keyframe, easing, layer animation, and composition data model (serializable to .lcproj v2)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


EASINGS: tuple[str, ...] = ("linear", "ease_in", "ease_out", "ease_in_out", "bounce_out", "hold")

# Canonical animatable properties: (key, label, default, min_val, max_val, suffix)
ANIM_PROPERTIES: list[tuple[str, str, float, float, float, str]] = [
    ("x", "Position X", 0.0, -4000.0, 4000.0, " px"),
    ("y", "Position Y", 0.0, -4000.0, 4000.0, " px"),
    ("scale_x", "Scale X", 100.0, 1.0, 500.0, "%"),
    ("scale_y", "Scale Y", 100.0, 1.0, 500.0, "%"),
    ("rotation", "Rotation", 0.0, -1440.0, 1440.0, "°"),
    ("opacity", "Opacity", 100.0, 0.0, 100.0, "%"),
    ("blur", "Blur", 0.0, 0.0, 40.0, " px"),
    ("text_reveal", "Text Reveal", 100.0, 0.0, 100.0, "%"),
]

PROP_DEFAULTS: dict[str, float] = {k: d for k, _, d, _, _, _ in ANIM_PROPERTIES}


def eval_easing(u: float, mode: str = "ease_in_out") -> float:
    """Map normalized progress u in [0, 1] through an easing curve."""
    u = max(0.0, min(1.0, float(u)))
    if mode == "linear":
        return u
    if mode == "hold":
        return 0.0 if u < 1.0 else 1.0
    if mode == "ease_in":
        return u * u * u
    if mode == "ease_out":
        inv = 1.0 - u
        return 1.0 - inv * inv * inv
    if mode == "ease_in_out":
        if u < 0.5:
            return 4.0 * u * u * u
        inv = -2.0 * u + 2.0
        return 1.0 - (inv * inv * inv) / 2.0
    if mode == "bounce_out":
        n1, d1 = 7.5625, 2.75
        if u < 1.0 / d1:
            return n1 * u * u
        if u < 2.0 / d1:
            u -= 1.5 / d1
            return n1 * u * u + 0.75
        if u < 2.5 / d1:
            u -= 2.25 / d1
            return n1 * u * u + 0.9375
        u -= 2.625 / d1
        return n1 * u * u + 0.984375
    return u


@dataclass
class Keyframe:
    time: float
    value: float
    easing: str = "ease_in_out"

    def to_dict(self) -> dict[str, Any]:
        return {"t": round(float(self.time), 4), "v": float(self.value), "e": self.easing}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Keyframe":
        return cls(
            time=max(0.0, float(d.get("t", 0.0))),
            value=float(d.get("v", 0.0)),
            easing=str(d.get("e", "ease_in_out")) if d.get("e") in EASINGS else "ease_in_out",
        )


@dataclass
class AnimatedProperty:
    name: str
    default: float = 0.0
    keyframes: list[Keyframe] = field(default_factory=list)

    def sort(self) -> None:
        self.keyframes.sort(key=lambda k: k.time)

    def set_keyframe(self, time: float, value: float, easing: str = "ease_in_out", tol: float = 0.02) -> Keyframe:
        t = max(0.0, float(time))
        for kf in self.keyframes:
            if abs(kf.time - t) <= tol:
                kf.value = float(value)
                kf.easing = easing if easing in EASINGS else kf.easing
                return kf
        kf = Keyframe(time=t, value=float(value), easing=easing if easing in EASINGS else "ease_in_out")
        self.keyframes.append(kf)
        self.sort()
        return kf

    def remove_keyframe(self, time: float, tol: float = 0.03) -> bool:
        for i, kf in enumerate(self.keyframes):
            if abs(kf.time - time) <= tol:
                self.keyframes.pop(i)
                return True
        return False

    def has_keyframe_at(self, time: float, tol: float = 0.03) -> bool:
        return any(abs(kf.time - time) <= tol for kf in self.keyframes)

    def evaluate(self, time: float) -> float:
        if not self.keyframes:
            return self.default
        if len(self.keyframes) == 1 or time <= self.keyframes[0].time:
            return self.keyframes[0].value
        if time >= self.keyframes[-1].time:
            return self.keyframes[-1].value
        for i in range(len(self.keyframes) - 1):
            k0, k1 = self.keyframes[i], self.keyframes[i + 1]
            if k0.time <= time <= k1.time:
                span = max(1e-6, k1.time - k0.time)
                u = (time - k0.time) / span
                e = eval_easing(u, k0.easing)
                return k0.value + (k1.value - k0.value) * e
        return self.keyframes[-1].value

    def to_dict(self) -> dict[str, Any]:
        return {"default": float(self.default), "keys": [k.to_dict() for k in self.keyframes]}

    @classmethod
    def from_dict(cls, name: str, d: dict[str, Any]) -> "AnimatedProperty":
        prop = cls(
            name=name,
            default=float(d.get("default", PROP_DEFAULTS.get(name, 0.0))),
            keyframes=[Keyframe.from_dict(k) for k in d.get("keys", [])],
        )
        prop.sort()
        return prop


@dataclass
class LayerAnimation:
    layer_id: str
    in_time: float = 0.0
    out_time: float | None = None
    transition_in: str = "none"  # none | fade | slide_up | slide_left | zoom_in
    transition_out: str = "none"  # none | fade | slide_down | zoom_out
    transition_duration: float = 0.45
    props: dict[str, AnimatedProperty] = field(default_factory=dict)

    def prop(self, name: str) -> AnimatedProperty:
        if name not in self.props:
            self.props[name] = AnimatedProperty(name=name, default=PROP_DEFAULTS.get(name, 0.0))
        return self.props[name]

    def set_value(self, name: str, time: float, value: float, *, keyframe: bool = False, easing: str = "ease_in_out") -> None:
        ap = self.prop(name)
        if keyframe or ap.keyframes:
            ap.set_keyframe(time, value, easing=easing)
        else:
            ap.default = float(value)

    def all_keyframe_times(self) -> list[float]:
        times: list[float] = []
        for ap in self.props.values():
            for kf in ap.keyframes:
                if not any(abs(kf.time - t) < 0.015 for t in times):
                    times.append(kf.time)
        times.sort()
        return times

    def clear_keyframes(self) -> None:
        for ap in self.props.values():
            ap.keyframes.clear()

    def evaluate_all(self, time: float, comp_duration: float) -> dict[str, float]:
        end_t = comp_duration if self.out_time is None else min(comp_duration, self.out_time)
        vals = {k: self.prop(k).evaluate(time) for k in PROP_DEFAULTS}
        vals["active"] = 1.0 if (self.in_time <= time <= end_t) else 0.0
        if not vals["active"]:
            vals["opacity"] = 0.0
            return vals

        td = max(0.05, min(self.transition_duration, max(0.05, (end_t - self.in_time) * 0.5)))
        # Entrance transition
        if self.transition_in != "none" and (time - self.in_time) < td:
            u = eval_easing((time - self.in_time) / td, "ease_out")
            if self.transition_in == "fade":
                vals["opacity"] *= u
            elif self.transition_in == "slide_up":
                vals["y"] += (1.0 - u) * 80.0
                vals["opacity"] *= u
            elif self.transition_in == "slide_left":
                vals["x"] += (1.0 - u) * 120.0
                vals["opacity"] *= u
            elif self.transition_in == "zoom_in":
                vals["scale_x"] *= 0.4 + 0.6 * u
                vals["scale_y"] *= 0.4 + 0.6 * u
                vals["opacity"] *= u

        # Exit transition
        if self.transition_out != "none" and (end_t - time) < td:
            u = eval_easing((end_t - time) / td, "ease_out")
            if self.transition_out == "fade":
                vals["opacity"] *= u
            elif self.transition_out == "slide_down":
                vals["y"] += (1.0 - u) * 80.0
                vals["opacity"] *= u
            elif self.transition_out == "zoom_out":
                vals["scale_x"] *= 0.4 + 0.6 * u
                vals["scale_y"] *= 0.4 + 0.6 * u
                vals["opacity"] *= u
        return vals

    def apply_preset(self, preset: str, start_t: float = 0.0, duration: float = 1.0) -> None:
        t0 = max(0.0, float(start_t))
        t1 = t0 + max(0.15, float(duration))
        if preset == "fade_in":
            self.prop("opacity").set_keyframe(t0, 0.0, "ease_out")
            self.prop("opacity").set_keyframe(t1, 100.0, "ease_out")
        elif preset == "pop_scale":
            self.prop("scale_x").set_keyframe(t0, 20.0, "bounce_out")
            self.prop("scale_x").set_keyframe(t1, 100.0, "ease_out")
            self.prop("scale_y").set_keyframe(t0, 20.0, "bounce_out")
            self.prop("scale_y").set_keyframe(t1, 100.0, "ease_out")
            self.prop("opacity").set_keyframe(t0, 0.0, "ease_out")
            self.prop("opacity").set_keyframe(t0 + (t1 - t0) * 0.35, 100.0, "ease_out")
        elif preset == "slide_left":
            self.prop("x").set_keyframe(t0, -240.0, "ease_out")
            self.prop("x").set_keyframe(t1, 0.0, "ease_out")
            self.prop("opacity").set_keyframe(t0, 0.0, "ease_out")
            self.prop("opacity").set_keyframe(t1, 100.0, "ease_out")
        elif preset == "spin_360":
            self.prop("rotation").set_keyframe(t0, 0.0, "ease_in_out")
            self.prop("rotation").set_keyframe(t1, 360.0, "ease_in_out")
        elif preset == "float_pulse":
            mid = (t0 + t1) * 0.5
            self.prop("y").set_keyframe(t0, 0.0, "ease_in_out")
            self.prop("y").set_keyframe(mid, -26.0, "ease_in_out")
            self.prop("y").set_keyframe(t1, 0.0, "ease_in_out")
        elif preset == "typewriter":
            self.prop("text_reveal").set_keyframe(t0, 0.0, "linear")
            self.prop("text_reveal").set_keyframe(t1, 100.0, "linear")

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "in_time": float(self.in_time),
            "out_time": float(self.out_time) if self.out_time is not None else None,
            "transition_in": self.transition_in,
            "transition_out": self.transition_out,
            "transition_duration": float(self.transition_duration),
            "props": {
                k: ap.to_dict()
                for k, ap in self.props.items()
                if ap.keyframes or abs(ap.default - PROP_DEFAULTS.get(k, 0.0)) > 1e-4
            },
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LayerAnimation":
        la = cls(
            layer_id=str(d.get("layer_id", "")),
            in_time=max(0.0, float(d.get("in_time", 0.0))),
            out_time=float(d["out_time"]) if d.get("out_time") is not None else None,
            transition_in=str(d.get("transition_in", "none")),
            transition_out=str(d.get("transition_out", "none")),
            transition_duration=max(0.05, float(d.get("transition_duration", 0.45))),
        )
        for k, pd in (d.get("props") or {}).items():
            if isinstance(pd, dict):
                la.props[k] = AnimatedProperty.from_dict(k, pd)
        return la


@dataclass
class MotionComposition:
    fps: float = 24.0
    duration: float = 4.0
    loop: bool = True
    layers: dict[str, LayerAnimation] = field(default_factory=dict)

    @property
    def total_frames(self) -> int:
        return max(1, int(round(self.duration * self.fps)))

    def for_layer(self, layer_id: str) -> LayerAnimation:
        if layer_id not in self.layers:
            self.layers[layer_id] = LayerAnimation(layer_id=layer_id)
        return self.layers[layer_id]

    def sample_motion_path(self, layer_id: str, base_x: float, base_y: float, steps: int = 36) -> list[tuple[float, float]]:
        la = self.layers.get(layer_id)
        if not la:
            return []
        px = la.props.get("x")
        py = la.props.get("y")
        if not ((px and len(px.keyframes) >= 2) or (py and len(py.keyframes) >= 2)):
            return []
        pts: list[tuple[float, float]] = []
        for i in range(steps + 1):
            t = (i / max(1, steps)) * self.duration
            vals = la.evaluate_all(t, self.duration)
            pts.append((base_x + vals["x"], base_y + vals["y"]))
        return pts

    def to_dict(self) -> dict[str, Any]:
        return {
            "fps": float(self.fps),
            "duration": float(self.duration),
            "loop": bool(self.loop),
            "layers": {lid: la.to_dict() for lid, la in self.layers.items()},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "MotionComposition":
        if not isinstance(d, dict) or not d:
            return cls()
        comp = cls(
            fps=max(1.0, min(120.0, float(d.get("fps", 24.0)))),
            duration=max(0.2, min(300.0, float(d.get("duration", 4.0)))),
            loop=bool(d.get("loop", True)),
        )
        raw_layers = d.get("layers")
        if isinstance(raw_layers, dict):
            for lid, ld in raw_layers.items():
                if isinstance(ld, dict):
                    la = LayerAnimation.from_dict(ld)
                    la.layer_id = lid
                    comp.layers[lid] = la
        return comp
