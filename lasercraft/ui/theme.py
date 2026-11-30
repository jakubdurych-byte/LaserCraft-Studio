"""Centralized Design System V2, Expressive Theme Engine & Stylesheet Compiler.

Provides:
- ``ThemeSpec`` (aliased as ``Palette``) controlling color palettes, surface hierarchy,
  panel/toolbar/canvas styles, icon weight, typography stacks, spacing, radii & motion.
- 18 distinct hand-crafted built-in themes (from minimal architectural monochrome to
  atmospheric studio palettes & editorial light surfaces) + OS System Auto + harmonious
  Random Theme Generator + Component Mixer (combine Palette, Atmosphere, Geometry & Type
  from any themes) + JSON import/export.
- ``build_stylesheet()`` compiling a refined, token-driven PyQt6 stylesheet with real
  vector checkmarks, radio dots, and dropdown chevrons.
"""

from __future__ import annotations

import colorsys
import json
import math
import os
import random
import re
import sys
from dataclasses import asdict, dataclass, fields, replace
from typing import Any

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication

from lasercraft.core.paths import user_themes_dir

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

DEFAULT_FONT_STACK = (
    '"Segoe UI Variable Text", "Inter", "SF Pro Text", "Segoe UI", "Cantarell", "Noto Sans", sans-serif'
)
DEFAULT_HEADING_STACK = (
    '"Segoe UI Variable Display", "Inter", "SF Pro Display", "Segoe UI", "Cantarell", "Noto Sans", sans-serif'
)
MONO_FONT_STACK = '"Cascadia Code", "JetBrains Mono", "Consolas", "Fira Code", monospace'

SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL = 2, 4, 8, 12, 16
RADIUS = 7


# ======================================================================
# Color Math & WCAG Contrast Utilities
# ======================================================================
def is_valid_hex(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_RE.match(value.strip()))


def sanitize_hex(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        s = value.strip()
        if len(s) == 4 and s.startswith("#"):
            r, g, b = s[1], s[2], s[3]
            cand = f"#{r}{r}{g}{g}{b}{b}"
            if _HEX_RE.match(cand):
                return cand.lower()
        if _HEX_RE.match(s):
            return s[:7].lower()
    return fallback.lower()


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = sanitize_hex(hex_color, "#000000").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    r = max(0, min(255, int(round(r))))
    g = max(0, min(255, int(round(g))))
    b = max(0, min(255, int(round(b))))
    return f"#{r:02x}{g:02x}{b:02x}"


def hex_to_hsv(hex_color: str) -> tuple[float, float, float]:
    r, g, b = hex_to_rgb(hex_color)
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    return h * 360.0, s * 100.0, v * 100.0


def hsv_to_hex(h: float, s: float, v: float) -> str:
    r, g, b = colorsys.hsv_to_rgb(
        (h % 360.0) / 360.0,
        max(0.0, min(1.0, s / 100.0)),
        max(0.0, min(1.0, v / 100.0)),
    )
    return rgb_to_hex(r * 255.0, g * 255.0, b * 255.0)


def mix_colors(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, float(t)))
    r1, g1, b1 = hex_to_rgb(c1)
    r2, g2, b2 = hex_to_rgb(c2)
    return rgb_to_hex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t)


def lighten(hex_color: str, amount: float = 0.14) -> str:
    return mix_colors(hex_color, "#ffffff", amount)


def darken(hex_color: str, amount: float = 0.14) -> str:
    return mix_colors(hex_color, "#000000", amount)


def rgba_css(hex_color: str, alpha: float) -> str:
    r, g, b = hex_to_rgb(hex_color)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {a:.3f})"


def relative_luminance(hex_color: str) -> float:
    r, g, b = hex_to_rgb(hex_color)

    def _lin(ch: int) -> float:
        c = ch / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(c1: str, c2: str) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def best_contrast_text(bg_hex: str) -> str:
    return "#ffffff" if contrast_ratio(bg_hex, "#ffffff") >= contrast_ratio(bg_hex, "#0e1015") else "#0e1015"


# ======================================================================
# Theme Specification (Centralized Design Tokens V2)
# ======================================================================
COLOR_FIELDS: tuple[str, ...] = (
    "accent",
    "accent_secondary",
    "accent_hover",
    "accent_text",
    "window",
    "panel",
    "panel_alt",
    "sidebar",
    "toolbar",
    "pasteboard",
    "field",
    "field_hover",
    "button",
    "button_hover",
    "selection",
    "highlight",
    "border",
    "border_strong",
    "divider",
    "text",
    "text_dim",
    "text_faint",
    "danger",
    "success",
    "warning",
    "info",
    "gradient_start",
    "gradient_end",
)

PALETTE_GROUP_FIELDS: tuple[str, ...] = ("dark",) + COLOR_FIELDS
ATMOSPHERE_GROUP_FIELDS: tuple[str, ...] = (
    "gradient_enabled",
    "gradient_angle",
    "ambient_glow",
    "surface_texture",
    "background_effect",
    "canvas_style",
    "panel_style",
    "toolbar_style",
    "shadow_intensity",
    "blur_intensity",
    "transparency",
)
GEOMETRY_GROUP_FIELDS: tuple[str, ...] = (
    "corner_radius",
    "border_width",
    "ui_spacing",
    "panel_spacing",
    "button_height",
    "icon_size",
    "icon_stroke",
    "density",
)
TYPOGRAPHY_GROUP_FIELDS: tuple[str, ...] = (
    "font_family",
    "heading_font",
    "mono_font",
    "font_size",
    "font_weight",
    "animations_enabled",
    "reduced_motion",
    "animation_speed",
    "animation_intensity",
)


@dataclass(frozen=True)
class ThemeSpec:
    """Complete, self-contained visual identity specification for LaserCraft Studio V2."""

    # Metadata
    key: str
    name: str
    dark: bool
    description: str = ""
    author: str = "LaserCraft Studio"
    builtin: bool = True

    # Core surfaces & architectural luminance planes
    window: str = "#0e1016"
    panel: str = "#141720"
    panel_alt: str = "#1b1f2b"
    sidebar: str = "#11131b"
    toolbar: str = "#12151e"
    pasteboard: str = "#090a0f"

    # Interactive controls
    field: str = "#1b1f2c"
    field_hover: str = "#24293a"
    button: str = "#1d2130"
    button_hover: str = "#272c3f"
    selection: str = "#2a2448"
    highlight: str = "#201c36"

    # Hairline borders & dividers
    border: str = "#242838"
    border_strong: str = "#363c52"
    divider: str = "#1e2230"

    # Typography colors
    text: str = "#edf0f7"
    text_dim: str = "#9aa3bc"
    text_faint: str = "#636b84"

    # Accents & semantic states
    accent: str = "#7c5cff"
    accent_secondary: str = "#38bdf8"
    accent_hover: str = "#9074ff"
    accent_text: str = "#ffffff"
    danger: str = "#ef4444"
    warning: str = "#f59e0b"
    success: str = "#22c55e"
    info: str = "#38bdf8"

    # Gradients, Surfaces & Canvas Environment
    gradient_enabled: bool = False
    gradient_start: str = "#7c5cff"
    gradient_end: str = "#38bdf8"
    gradient_angle: int = 135
    ambient_glow: bool = True
    surface_texture: str = "dots"  # none | dots | grid | grain
    background_effect: str = "ambient_mesh"  # none | ambient_mesh | aurora_wave | dot_field | constellation
    panel_style: str = "flat"  # flat | elevated | bordered | glass
    toolbar_style: str = "solid"  # solid | floating | minimal
    canvas_style: str = "micro_dots"  # studio_matte | micro_dots | blueprint | vignette | clean

    # Geometry, Iconography & Spacing
    corner_radius: int = 7
    border_width: int = 1
    ui_spacing: int = 8
    panel_spacing: int = 10
    button_height: int = 29
    icon_size: int = 18
    icon_stroke: float = 1.65  # 1.2..2.2
    density: str = "comfortable"  # compact | comfortable | spacious
    shadow_intensity: int = 52  # 0..100
    blur_intensity: int = 28  # 0..100
    transparency: int = 0  # 0..30

    # Typography
    font_family: str = ""
    heading_font: str = ""
    mono_font: str = ""
    font_size: int = 12
    font_weight: int = 400

    # Motion
    animations_enabled: bool = True
    reduced_motion: bool = False
    animation_speed: float = 1.0  # 0.4..2.5
    animation_intensity: str = "subtle"  # off | subtle | expressive

    @property
    def canvas_bg(self) -> str:
        return self.pasteboard

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, fallback: "ThemeSpec | None" = None, builtin: bool = False) -> "ThemeSpec":
        base = fallback or BUILTIN_THEMES[DEFAULT_THEME]
        if not isinstance(data, dict):
            return replace(base, builtin=builtin)

        valid_names = {f.name for f in fields(cls)}
        kwargs: dict[str, Any] = {}
        for f in fields(cls):
            name = f.name
            if name not in data:
                kwargs[name] = getattr(base, name)
                continue
            val = data[name]
            if name in COLOR_FIELDS:
                kwargs[name] = sanitize_hex(val, getattr(base, name))
            elif name in ("dark", "gradient_enabled", "ambient_glow", "animations_enabled", "reduced_motion"):
                kwargs[name] = bool(val)
            elif name == "builtin":
                kwargs[name] = builtin
            elif name in ("key", "name", "description", "author", "font_family", "heading_font", "mono_font"):
                kwargs[name] = str(val).strip() if val is not None else getattr(base, name)
            elif name == "surface_texture":
                kwargs[name] = val if val in ("none", "dots", "grid", "grain") else base.surface_texture
            elif name == "background_effect":
                kwargs[name] = (
                    val
                    if val in ("none", "ambient_mesh", "aurora_wave", "dot_field", "constellation")
                    else base.background_effect
                )
            elif name == "panel_style":
                kwargs[name] = val if val in ("flat", "elevated", "bordered", "glass") else base.panel_style
            elif name == "toolbar_style":
                kwargs[name] = val if val in ("solid", "floating", "minimal") else base.toolbar_style
            elif name == "canvas_style":
                kwargs[name] = (
                    val
                    if val in ("studio_matte", "micro_dots", "blueprint", "vignette", "clean")
                    else base.canvas_style
                )
            elif name == "density":
                kwargs[name] = val if val in ("compact", "comfortable", "spacious") else base.density
            elif name == "animation_intensity":
                kwargs[name] = val if val in ("off", "subtle", "expressive") else base.animation_intensity
            elif name == "animation_speed":
                try:
                    kwargs[name] = max(0.3, min(3.0, float(val)))
                except (TypeError, ValueError):
                    kwargs[name] = base.animation_speed
            elif name == "icon_stroke":
                try:
                    kwargs[name] = round(max(1.15, min(2.25, float(val))), 2)
                except (TypeError, ValueError):
                    kwargs[name] = base.icon_stroke
            elif name in (
                "gradient_angle",
                "corner_radius",
                "border_width",
                "ui_spacing",
                "panel_spacing",
                "button_height",
                "icon_size",
                "shadow_intensity",
                "blur_intensity",
                "transparency",
                "font_size",
                "font_weight",
            ):
                bounds = {
                    "gradient_angle": (0, 360),
                    "corner_radius": (0, 18),
                    "border_width": (0, 3),
                    "ui_spacing": (2, 18),
                    "panel_spacing": (2, 22),
                    "button_height": (22, 44),
                    "icon_size": (14, 28),
                    "shadow_intensity": (0, 100),
                    "blur_intensity": (0, 100),
                    "transparency": (0, 35),
                    "font_size": (9, 18),
                    "font_weight": (300, 700),
                }[name]
                try:
                    kwargs[name] = max(bounds[0], min(bounds[1], int(round(float(val)))))
                except (TypeError, ValueError):
                    kwargs[name] = getattr(base, name)
            else:
                kwargs[name] = val if name in valid_names else getattr(base, name)

        if not kwargs.get("key"):
            kwargs["key"] = _slugify(kwargs.get("name") or "custom_theme")
        if not kwargs.get("name"):
            kwargs["name"] = kwargs["key"].replace("_", " ").title()
        return cls(**kwargs)


Palette = ThemeSpec


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "custom_theme"


def mix_themes(
    base: ThemeSpec,
    *,
    palette_from: ThemeSpec | None = None,
    atmosphere_from: ThemeSpec | None = None,
    geometry_from: ThemeSpec | None = None,
    typography_from: ThemeSpec | None = None,
) -> ThemeSpec:
    """Combine independent visual layers from different themes into one coherent ThemeSpec."""
    updates: dict[str, Any] = {}
    for src, grp in (
        (palette_from, PALETTE_GROUP_FIELDS),
        (atmosphere_from, ATMOSPHERE_GROUP_FIELDS),
        (geometry_from, GEOMETRY_GROUP_FIELDS),
        (typography_from, TYPOGRAPHY_GROUP_FIELDS),
    ):
        if src is not None:
            for fname in grp:
                updates[fname] = getattr(src, fname)
    return replace(base, **updates)


# ======================================================================
# 18 Distinct Hand-Crafted Built-in Themes
# ======================================================================
BUILTIN_THEMES: dict[str, ThemeSpec] = {
    "obsidian_studio": ThemeSpec(
        key="obsidian_studio",
        name="Obsidian Studio",
        dark=True,
        description="Signature LaserCraft obsidian carbon atelier with ember-gold precision accents and prism cyan highlights.",
        window="#0b0c10",
        panel="#12141b",
        panel_alt="#191c26",
        sidebar="#0e1016",
        toolbar="#101219",
        pasteboard="#07080b",
        field="#1a1d28",
        field_hover="#232736",
        button="#1c202c",
        button_hover="#262b3b",
        selection="#302413",
        highlight="#221a0e",
        border="#242836",
        border_strong="#363c50",
        divider="#1b1f2b",
        text="#f2f3f7",
        text_dim="#9fa7bd",
        text_faint="#676f87",
        accent="#f59f1f",
        accent_secondary="#38bdf8",
        accent_hover="#ffb340",
        accent_text="#140e03",
        danger="#f43f5e",
        warning="#fbbf24",
        success="#22c55e",
        info="#38bdf8",
        gradient_enabled=True,
        gradient_start="#f59f1f",
        gradient_end="#f97316",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="ambient_mesh",
        panel_style="elevated",
        toolbar_style="solid",
        canvas_style="micro_dots",
        corner_radius=7,
        border_width=1,
        icon_stroke=1.65,
        shadow_intensity=62,
    ),
    "warm_studio": ThemeSpec(
        key="warm_studio",
        name="Warm Studio",
        dark=True,
        description="Tactile warm espresso-charcoal creative suite with terracotta copper and brushed brass tones.",
        window="#13110f",
        panel="#1b1815",
        panel_alt="#24201c",
        sidebar="#161311",
        toolbar="#181512",
        pasteboard="#0c0a09",
        field="#24201c",
        field_hover="#2f2a24",
        button="#26221e",
        button_hover="#332d27",
        selection="#3a2319",
        highlight="#2b1b14",
        border="#302a25",
        border_strong="#473f37",
        divider="#24201c",
        text="#f5f1eb",
        text_dim="#aba399",
        text_faint="#726a61",
        accent="#e87948",
        accent_secondary="#e9b96e",
        accent_hover="#f39267",
        accent_text="#190b04",
        danger="#ef4444",
        warning="#f59e0b",
        success="#34d399",
        info="#60a5fa",
        gradient_enabled=False,
        gradient_start="#e87948",
        gradient_end="#e9b96e",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="grain",
        background_effect="ambient_mesh",
        panel_style="flat",
        toolbar_style="solid",
        canvas_style="vignette",
        corner_radius=7,
        border_width=1,
        icon_stroke=1.65,
        shadow_intensity=54,
    ),
    "deep_ocean": ThemeSpec(
        key="deep_ocean",
        name="Deep Ocean",
        dark=True,
        description="Abyssal midnight-navy studio illuminated by crisp bioluminescent cyan accents.",
        window="#08111c",
        panel="#0e1a2b",
        panel_alt="#15243a",
        sidebar="#0a1523",
        toolbar="#0c1828",
        pasteboard="#050b13",
        field="#15243a",
        field_hover="#1d314d",
        button="#16273e",
        button_hover="#1f3554",
        selection="#0e3a52",
        highlight="#0b2b3d",
        border="#1e324d",
        border_strong="#2e4a70",
        divider="#15243a",
        text="#eef6ff",
        text_dim="#92aec9",
        text_faint="#587391",
        accent="#22d3ee",
        accent_secondary="#60a5fa",
        accent_hover="#52e1f6",
        accent_text="#04151c",
        danger="#f43f5e",
        warning="#fbbf24",
        success="#2dd4bf",
        info="#38bdf8",
        gradient_enabled=True,
        gradient_start="#22d3ee",
        gradient_end="#3b82f6",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="aurora_wave",
        panel_style="elevated",
        toolbar_style="solid",
        canvas_style="blueprint",
        corner_radius=8,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=58,
    ),
    "light_canvas": ThemeSpec(
        key="light_canvas",
        name="Light Canvas",
        dark=False,
        description="Crisp gallery-daylight studio with LaserCraft precision amber and cobalt-cyan technical accents.",
        window="#eff1f5",
        panel="#ffffff",
        panel_alt="#f4f6fa",
        sidebar="#f6f7fa",
        toolbar="#f9fafc",
        pasteboard="#e3e6ee",
        field="#f4f6fa",
        field_hover="#e9edf5",
        button="#f2f4f8",
        button_hover="#e6eaf2",
        selection="#fef3c7",
        highlight="#fffbeb",
        border="#dce0ea",
        border_strong="#bcc3d4",
        divider="#e4e7f0",
        text="#131620",
        text_dim="#4f566b",
        text_faint="#7c8499",
        accent="#d97706",
        accent_secondary="#0284c7",
        accent_hover="#b45309",
        accent_text="#ffffff",
        danger="#dc2626",
        warning="#d97706",
        success="#16a34a",
        info="#0284c7",
        gradient_enabled=False,
        gradient_start="#d97706",
        gradient_end="#ea580c",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="dots",
        background_effect="none",
        panel_style="bordered",
        toolbar_style="solid",
        canvas_style="micro_dots",
        corner_radius=7,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=24,
    ),
    "laser_forge": ThemeSpec(
        key="laser_forge",
        name="Laser Forge",
        dark=True,
        description="Signature LaserCraft carbon-titanium atelier with precision amber laser accents.",
        window="#101012",
        panel="#161619",
        panel_alt="#1f1f24",
        sidebar="#121215",
        toolbar="#141417",
        pasteboard="#0a0a0c",
        field="#202025",
        field_hover="#292930",
        button="#222228",
        button_hover="#2d2d35",
        selection="#3b2c14",
        highlight="#2b2110",
        border="#292930",
        border_strong="#3f3f4a",
        divider="#222228",
        text="#f2f1ed",
        text_dim="#a5a39e",
        text_faint="#696762",
        accent="#f59e0b",
        accent_secondary="#fb923c",
        accent_hover="#fbbf24",
        accent_text="#140f04",
        danger="#ef4444",
        warning="#fbbf24",
        success="#34d399",
        info="#38bdf8",
        gradient_enabled=False,
        gradient_start="#f59e0b",
        gradient_end="#f97316",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="grid",
        background_effect="ambient_mesh",
        panel_style="bordered",
        toolbar_style="solid",
        canvas_style="blueprint",
        corner_radius=6,
        border_width=1,
        icon_stroke=1.7,
        shadow_intensity=58,
    ),
    "studio_slate": ThemeSpec(
        key="studio_slate",
        name="Studio Slate",
        dark=True,
        description="Ultra-clean architectural neutral dark built for focused creative precision.",
        window="#131417",
        panel="#191b1f",
        panel_alt="#21242a",
        sidebar="#15171b",
        toolbar="#17191d",
        pasteboard="#0d0e10",
        field="#23262d",
        field_hover="#2d313a",
        button="#24272f",
        button_hover="#2f333e",
        selection="#1e3152",
        highlight="#1a263d",
        border="#292d36",
        border_strong="#3d4350",
        divider="#22252d",
        text="#eff1f5",
        text_dim="#9ba2b0",
        text_faint="#646b78",
        accent="#3b82f6",
        accent_secondary="#60a5fa",
        accent_hover="#5b98ff",
        accent_text="#ffffff",
        danger="#ef4444",
        warning="#f59e0b",
        success="#22c55e",
        info="#38bdf8",
        gradient_enabled=False,
        gradient_start="#3b82f6",
        gradient_end="#60a5fa",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        panel_style="flat",
        toolbar_style="minimal",
        canvas_style="studio_matte",
        corner_radius=6,
        border_width=1,
        icon_stroke=1.55,
        shadow_intensity=45,
    ),
    "midnight_studio": ThemeSpec(
        key="midnight_studio",
        name="Midnight Studio",
        dark=True,
        description="Refined deep indigo-obsidian surfaces with restrained violet focus and soft depth.",
        window="#0e1017",
        panel="#141721",
        panel_alt="#1c202e",
        sidebar="#11131c",
        toolbar="#131620",
        pasteboard="#090b10",
        field="#1d2130",
        field_hover="#262b3e",
        button="#1f2434",
        button_hover="#292f45",
        selection="#2c244f",
        highlight="#211c3a",
        border="#25293b",
        border_strong="#39405b",
        divider="#1e2231",
        text="#edf0f7",
        text_dim="#9ca4bd",
        text_faint="#636b85",
        accent="#6d4aff",
        accent_secondary="#38bdf8",
        accent_hover="#8364ff",
        accent_text="#ffffff",
        danger="#f43f5e",
        warning="#f59e0b",
        success="#22c55e",
        info="#38bdf8",
        gradient_enabled=False,
        gradient_start="#7c5cff",
        gradient_end="#38bdf8",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="ambient_mesh",
        panel_style="flat",
        toolbar_style="solid",
        canvas_style="micro_dots",
        corner_radius=7,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=55,
    ),
    "alabaster_atelier": ThemeSpec(
        key="alabaster_atelier",
        name="Alabaster Atelier",
        dark=False,
        description="Gallery-grade editorial daylight workspace with ink-black controls and warm stone planes.",
        window="#f3f1ec",
        panel="#fcfbf9",
        panel_alt="#ece9e2",
        sidebar="#f6f4ef",
        toolbar="#f8f6f2",
        pasteboard="#e5e2da",
        field="#ffffff",
        field_hover="#f3f1eb",
        button="#f0ede6",
        button_hover="#e5e1d8",
        selection="#e2ddd3",
        highlight="#ede9e0",
        border="#dcd8ce",
        border_strong="#bfbab0",
        divider="#e6e2d9",
        text="#18181b",
        text_dim="#575550",
        text_faint="#8e8a82",
        accent="#18181b",
        accent_secondary="#c25934",
        accent_hover="#313136",
        accent_text="#ffffff",
        danger="#dc2626",
        warning="#c27803",
        success="#15803d",
        info="#0369a1",
        gradient_enabled=False,
        gradient_start="#18181b",
        gradient_end="#3f3f46",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="dot_field",
        panel_style="elevated",
        toolbar_style="minimal",
        canvas_style="clean",
        corner_radius=6,
        border_width=1,
        icon_stroke=1.55,
        shadow_intensity=22,
    ),
    "obsidian": ThemeSpec(
        key="obsidian",
        name="Obsidian",
        dark=True,
        description="Architectural ultra-dark monochrome with razor-sharp platinum contrast and zero noise.",
        window="#0a0b0d",
        panel="#111215",
        panel_alt="#181a1f",
        sidebar="#0d0e11",
        toolbar="#0f1013",
        pasteboard="#060708",
        field="#1a1c21",
        field_hover="#24272f",
        button="#1b1d23",
        button_hover="#262932",
        selection="#2b2e38",
        highlight="#1f222a",
        border="#22252c",
        border_strong="#3a3e4a",
        divider="#1b1e24",
        text="#eff1f5",
        text_dim="#989da9",
        text_faint="#5f6470",
        accent="#e2e6ef",
        accent_secondary="#8b92a1",
        accent_hover="#ffffff",
        accent_text="#0a0b0d",
        danger="#e55353",
        warning="#d89b3c",
        success="#4fb37a",
        info="#8b9bb4",
        gradient_enabled=False,
        gradient_start="#e2e6ef",
        gradient_end="#7d8494",
        gradient_angle=120,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        panel_style="flat",
        toolbar_style="minimal",
        canvas_style="studio_matte",
        corner_radius=3,
        border_width=1,
        icon_stroke=1.45,
        shadow_intensity=28,
    ),
    "aurora": ThemeSpec(
        key="aurora",
        name="Aurora",
        dark=True,
        description="Polar night blues illuminated by northern teal and luminous cyan gradients.",
        window="#08101c",
        panel="#0d1728",
        panel_alt="#142239",
        sidebar="#0a1322",
        toolbar="#0c1626",
        pasteboard="#050b14",
        field="#162640",
        field_hover="#1e3254",
        button="#172844",
        button_hover="#21375c",
        selection="#124152",
        highlight="#0f3040",
        border="#1b2e4c",
        border_strong="#2c4870",
        divider="#16263f",
        text="#e6f4f8",
        text_dim="#8cb0c6",
        text_faint="#537389",
        accent="#14b8a6",
        accent_secondary="#22d3ee",
        accent_hover="#2dd4bf",
        accent_text="#041c1a",
        danger="#fb7185",
        warning="#fbbf24",
        success="#34d399",
        info="#38bdf8",
        gradient_enabled=True,
        gradient_start="#14b8a6",
        gradient_end="#0ea5e9",
        gradient_angle=130,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="aurora_wave",
        panel_style="glass",
        toolbar_style="floating",
        canvas_style="micro_dots",
        corner_radius=10,
        border_width=1,
        icon_stroke=1.65,
        shadow_intensity=60,
    ),
    "cyberpunk": ThemeSpec(
        key="cyberpunk",
        name="Cyberpunk",
        dark=True,
        description="Sharp neo-noir slate energized by hot magenta, electric cyan, and blueprint precision.",
        window="#0c0a15",
        panel="#130f21",
        panel_alt="#1b152f",
        sidebar="#0f0c1b",
        toolbar="#110e1f",
        pasteboard="#07060e",
        field="#1e1835",
        field_hover="#292047",
        button="#201a39",
        button_hover="#2c234e",
        selection="#461b4f",
        highlight="#2e163d",
        border="#2f2450",
        border_strong="#523c84",
        divider="#251c40",
        text="#f5ecff",
        text_dim="#b5a3d4",
        text_faint="#766396",
        accent="#f43f8e",
        accent_secondary="#06b6d4",
        accent_hover="#ff5ca3",
        accent_text="#ffffff",
        danger="#ff3b5c",
        warning="#facc15",
        success="#2dd4bf",
        info="#22d3ee",
        gradient_enabled=True,
        gradient_start="#f43f8e",
        gradient_end="#06b6d4",
        gradient_angle=125,
        ambient_glow=True,
        surface_texture="grid",
        background_effect="constellation",
        panel_style="bordered",
        toolbar_style="solid",
        canvas_style="blueprint",
        corner_radius=2,
        border_width=1,
        icon_stroke=1.8,
        shadow_intensity=65,
    ),
    "forest": ThemeSpec(
        key="forest",
        name="Forest",
        dark=True,
        description="Deep evergreen pine surfaces paired with serene emerald and warm moss accents.",
        window="#0c1410",
        panel="#111d17",
        panel_alt="#18271f",
        sidebar="#0f1914",
        toolbar="#101b15",
        pasteboard="#080f0b",
        field="#1c2e25",
        field_hover="#243b2f",
        button="#1d3026",
        button_hover="#273f32",
        selection="#1b4332",
        highlight="#163226",
        border="#22382d",
        border_strong="#355646",
        divider="#1c2f25",
        text="#e6f2ec",
        text_dim="#9ab5a7",
        text_faint="#617a6d",
        accent="#34d399",
        accent_secondary="#a3be8c",
        accent_hover="#4de2ab",
        accent_text="#072116",
        danger="#e06c75",
        warning="#e5b567",
        success="#52c987",
        info="#6bc4b8",
        gradient_enabled=False,
        gradient_start="#10b981",
        gradient_end="#84cc16",
        gradient_angle=140,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="dot_field",
        panel_style="elevated",
        toolbar_style="floating",
        canvas_style="vignette",
        corner_radius=9,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=45,
    ),
    "lavender_dreams": ThemeSpec(
        key="lavender_dreams",
        name="Lavender Dreams",
        dark=True,
        description="Soft twilight amethyst surfaces with pastel orchid and delicate rose gradients.",
        window="#151120",
        panel="#1c172b",
        panel_alt="#251f39",
        sidebar="#181425",
        toolbar="#1a1528",
        pasteboard="#100d19",
        field="#2a2341",
        field_hover="#352d51",
        button="#2c2544",
        button_hover="#383056",
        selection="#483069",
        highlight="#33244f",
        border="#342c4f",
        border_strong="#514577",
        divider="#2b2443",
        text="#f3eefc",
        text_dim="#b8aad4",
        text_faint="#7f719c",
        accent="#c084fc",
        accent_secondary="#f472b6",
        accent_hover="#d1a0ff",
        accent_text="#1b0e2e",
        danger="#fb7185",
        warning="#fcd34d",
        success="#6ee7b7",
        info="#93c5fd",
        gradient_enabled=True,
        gradient_start="#c084fc",
        gradient_end="#f472b6",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="constellation",
        panel_style="glass",
        toolbar_style="floating",
        canvas_style="micro_dots",
        corner_radius=12,
        border_width=1,
        icon_stroke=1.55,
        shadow_intensity=55,
    ),
    "crimson": ThemeSpec(
        key="crimson",
        name="Crimson",
        dark=True,
        description="Editorial dark charcoal surfaces punctuated with bold crimson and ember warmth.",
        window="#110f11",
        panel="#181519",
        panel_alt="#211d22",
        sidebar="#141115",
        toolbar="#161317",
        pasteboard="#0b090c",
        field="#252027",
        field_hover="#312a34",
        button="#28222a",
        button_hover="#352d38",
        selection="#4f1c2b",
        highlight="#361620",
        border="#312a33",
        border_strong="#514253",
        divider="#28222a",
        text="#f2ecef",
        text_dim="#b5a8b0",
        text_faint="#7a6d75",
        accent="#e11d48",
        accent_secondary="#fb7185",
        accent_hover="#f43f5e",
        accent_text="#ffffff",
        danger="#ff4d6d",
        warning="#f59e0b",
        success="#34d399",
        info="#60a5fa",
        gradient_enabled=False,
        gradient_start="#e11d48",
        gradient_end="#f97316",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="grain",
        background_effect="ambient_mesh",
        panel_style="bordered",
        toolbar_style="solid",
        canvas_style="vignette",
        corner_radius=5,
        border_width=1,
        icon_stroke=1.7,
        shadow_intensity=52,
    ),
    "ocean": ThemeSpec(
        key="ocean",
        name="Ocean",
        dark=True,
        description="Deep marine navy and pelagic slate with crisp ocean blue and turquoise accents.",
        window="#081420",
        panel="#0e1e2f",
        panel_alt="#152a3f",
        sidebar="#0b1826",
        toolbar="#0d1c2c",
        pasteboard="#050f18",
        field="#183047",
        field_hover="#203e5b",
        button="#1a334c",
        button_hover="#234363",
        selection="#13486b",
        highlight="#103650",
        border="#1e3a56",
        border_strong="#30597f",
        divider="#182f46",
        text="#e6f2fa",
        text_dim="#92b6cf",
        text_faint="#587b96",
        accent="#0ea5e9",
        accent_secondary="#2dd4bf",
        accent_hover="#38bdf8",
        accent_text="#041926",
        danger="#f87171",
        warning="#fbbf24",
        success="#2dd4bf",
        info="#38bdf8",
        gradient_enabled=True,
        gradient_start="#0284c7",
        gradient_end="#14b8a6",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="aurora_wave",
        panel_style="elevated",
        toolbar_style="solid",
        canvas_style="micro_dots",
        corner_radius=8,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=52,
    ),
    "warm_minimal": ThemeSpec(
        key="warm_minimal",
        name="Warm Minimal",
        dark=False,
        description="Tactile studio linen, warm travertine surfaces, and crafted terracotta accents.",
        window="#ede7de",
        panel="#f8f4ee",
        panel_alt="#efe9df",
        sidebar="#f2ede4",
        toolbar="#f5f0e8",
        pasteboard="#e2dad0",
        field="#ffffff",
        field_hover="#f4efe6",
        button="#efe8dd",
        button_hover="#e5dccd",
        selection="#f0d9cc",
        highlight="#f7e8df",
        border="#dad1c3",
        border_strong="#bfb3a1",
        divider="#e1d8cb",
        text="#292420",
        text_dim="#635a52",
        text_faint="#948a7f",
        accent="#c85a32",
        accent_secondary="#9e7652",
        accent_hover="#b44d28",
        accent_text="#ffffff",
        danger="#c93b3b",
        warning="#b97718",
        success="#2f855a",
        info="#3b7ca5",
        gradient_enabled=False,
        gradient_start="#c85a32",
        gradient_end="#d98a4e",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="grain",
        background_effect="dot_field",
        panel_style="elevated",
        toolbar_style="floating",
        canvas_style="vignette",
        corner_radius=8,
        border_width=1,
        icon_stroke=1.55,
        shadow_intensity=24,
    ),
    "nord": ThemeSpec(
        key="nord",
        name="Nord Studio",
        dark=True,
        description="Calm Nordic slate inspired by Polar Night and Arctic Frost palettes.",
        window="#232832",
        panel="#2d3340",
        panel_alt="#343b49",
        sidebar="#282d38",
        toolbar="#2a303b",
        pasteboard="#1e232c",
        field="#3a4151",
        field_hover="#424b5d",
        button="#3a4151",
        button_hover="#454f62",
        selection="#3b5369",
        highlight="#344657",
        border="#3f4758",
        border_strong="#515c72",
        divider="#363d4c",
        text="#eceff4",
        text_dim="#b8c2d4",
        text_faint="#7b879e",
        accent="#88c0d0",
        accent_secondary="#81a1c1",
        accent_hover="#99cedd",
        accent_text="#1b222c",
        danger="#bf616a",
        warning="#ebcb8b",
        success="#a3be8c",
        info="#88c0d0",
        gradient_enabled=False,
        gradient_start="#88c0d0",
        gradient_end="#5e81ac",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="aurora_wave",
        panel_style="flat",
        toolbar_style="solid",
        canvas_style="studio_matte",
        corner_radius=6,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=38,
    ),
    "dracula": ThemeSpec(
        key="dracula",
        name="Dracula Studio",
        dark=True,
        description="Iconic twilight slate-violet energized with vivid purple, rose pink, and icy cyan.",
        window="#1c1d28",
        panel="#272935",
        panel_alt="#303343",
        sidebar="#21232f",
        toolbar="#242633",
        pasteboard="#15161f",
        field="#333645",
        field_hover="#3f4356",
        button="#353849",
        button_hover="#434659",
        selection="#483b66",
        highlight="#372f4f",
        border="#3d4053",
        border_strong="#555a74",
        divider="#323546",
        text="#f8f8f2",
        text_dim="#babcd4",
        text_faint="#7a7f9e",
        accent="#bd93f9",
        accent_secondary="#ff79c6",
        accent_hover="#cca8ff",
        accent_text="#191a21",
        danger="#ff5555",
        warning="#f1fa8c",
        success="#50fa7b",
        info="#8be9fd",
        gradient_enabled=True,
        gradient_start="#bd93f9",
        gradient_end="#ff79c6",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="ambient_mesh",
        panel_style="elevated",
        toolbar_style="solid",
        canvas_style="micro_dots",
        corner_radius=8,
        border_width=1,
        icon_stroke=1.65,
        shadow_intensity=52,
    ),
    "light_studio": ThemeSpec(
        key="light_studio",
        name="Light Studio",
        dark=False,
        description="Crisp daylight studio with pure white inspectors, cool slate pasteboard, and indigo focus.",
        window="#eaecf2",
        panel="#ffffff",
        panel_alt="#f3f5f9",
        sidebar="#f6f7fb",
        toolbar="#f9fafd",
        pasteboard="#dde1ea",
        field="#ffffff",
        field_hover="#f1f3f9",
        button="#f2f4f8",
        button_hover="#e6e9f2",
        selection="#dfe6ff",
        highlight="#eef2ff",
        border="#d6dbe6",
        border_strong="#bac2d4",
        divider="#e2e5ef",
        text="#171a24",
        text_dim="#545b6e",
        text_faint="#8890a5",
        accent="#4f46e5",
        accent_secondary="#0ea5e9",
        accent_hover="#4338ca",
        accent_text="#ffffff",
        danger="#dc2626",
        warning="#d97706",
        success="#16a34a",
        info="#0284c7",
        gradient_enabled=False,
        gradient_start="#4f46e5",
        gradient_end="#0ea5e9",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="dots",
        background_effect="dot_field",
        panel_style="elevated",
        toolbar_style="solid",
        canvas_style="micro_dots",
        corner_radius=7,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=24,
    ),
    "amoled": ThemeSpec(
        key="amoled",
        name="AMOLED",
        dark=True,
        description="True pitch-black OLED canvas with hairline precision dividers and electric blue focus.",
        window="#000000",
        panel="#07080b",
        panel_alt="#0f1116",
        sidebar="#040507",
        toolbar="#06070a",
        pasteboard="#000000",
        field="#111319",
        field_hover="#1b1e28",
        button="#12151c",
        button_hover="#1d212d",
        selection="#152b4f",
        highlight="#0e1e38",
        border="#1b1e27",
        border_strong="#2e3444",
        divider="#15171f",
        text="#f2f4f8",
        text_dim="#9ca3b3",
        text_faint="#5d6373",
        accent="#3b82f6",
        accent_secondary="#22d3ee",
        accent_hover="#60a5fa",
        accent_text="#ffffff",
        danger="#ef4444",
        warning="#f59e0b",
        success="#22c55e",
        info="#38bdf8",
        gradient_enabled=False,
        gradient_start="#3b82f6",
        gradient_end="#22d3ee",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        panel_style="bordered",
        toolbar_style="minimal",
        canvas_style="clean",
        corner_radius=5,
        border_width=1,
        icon_stroke=1.55,
        shadow_intensity=0,
    ),
    "graphite": ThemeSpec(
        key="graphite",
        name="Graphite Studio",
        dark=True,
        description="Color-neutral calibrated studio gray crafted for accurate photography & color grading.",
        window="#18191c",
        panel="#202226",
        panel_alt="#27292e",
        sidebar="#1c1e22",
        toolbar="#1e2024",
        pasteboard="#121316",
        field="#2b2d33",
        field_hover="#353840",
        button="#2d3036",
        button_hover="#383b43",
        selection="#2b456e",
        highlight="#243552",
        border="#33363e",
        border_strong="#4a4e59",
        divider="#2c2e35",
        text="#eaecf0",
        text_dim="#a8adb8",
        text_faint="#707580",
        accent="#3d8bfd",
        accent_secondary="#6ea8fe",
        accent_hover="#5a9dff",
        accent_text="#ffffff",
        danger="#e5484d",
        warning="#f0a63a",
        success="#3fb56b",
        info="#38bdf8",
        gradient_enabled=False,
        gradient_start="#3d8bfd",
        gradient_end="#6ea8fe",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        panel_style="flat",
        toolbar_style="solid",
        canvas_style="studio_matte",
        corner_radius=5,
        border_width=1,
        icon_stroke=1.6,
        shadow_intensity=38,
    ),
    "high_contrast": ThemeSpec(
        key="high_contrast",
        name="High Contrast (Accessible)",
        dark=True,
        description="WCAG AAA contrast with Okabe-Ito colorblind-safe accents and bold focus borders.",
        window="#0a0a0d",
        panel="#121217",
        panel_alt="#1a1a22",
        sidebar="#0e0e13",
        toolbar="#101016",
        pasteboard="#050507",
        field="#1d1d26",
        field_hover="#2a2a38",
        button="#1f1f29",
        button_hover="#2d2d3d",
        selection="#004c7a",
        highlight="#003657",
        border="#525870",
        border_strong="#8e97b8",
        divider="#404558",
        text="#ffffff",
        text_dim="#e0e3f4",
        text_faint="#a6acc4",
        accent="#56b4e9",
        accent_secondary="#e69f00",
        accent_hover="#7cc7f2",
        accent_text="#000000",
        danger="#d55e00",
        warning="#f0e442",
        success="#009e73",
        info="#56b4e9",
        gradient_enabled=False,
        gradient_start="#56b4e9",
        gradient_end="#e69f00",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        panel_style="bordered",
        toolbar_style="solid",
        canvas_style="clean",
        corner_radius=5,
        border_width=2,
        icon_stroke=1.95,
        shadow_intensity=0,
    ),
}

THEME_ALIASES: dict[str, str] = {
    "daylight": "light_canvas",
    "midnight": "midnight_studio",
}

DEFAULT_THEME = "obsidian_studio"

THEMES: dict[str, ThemeSpec] = dict(BUILTIN_THEMES)
_current: ThemeSpec = BUILTIN_THEMES[DEFAULT_THEME]


# ======================================================================
# System Theme Detection & Harmonious Random Theme Generator
# ======================================================================
def detect_system_dark() -> bool:
    app = QApplication.instance()
    if app is not None:
        try:
            scheme = app.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return False
            if scheme == Qt.ColorScheme.Dark:
                return True
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(val) == 0
        except Exception:
            pass
    return True


def resolve_theme_key(key: str, *, system_dark_key: str = "obsidian_studio", system_light_key: str = "light_canvas") -> str:
    if key == "system":
        return system_dark_key if detect_system_dark() else system_light_key
    mapped = THEME_ALIASES.get(key, key)
    if mapped in THEMES:
        return mapped
    return DEFAULT_THEME


def generate_random_theme(mode: str = "any", seed: int | None = None) -> ThemeSpec:
    """Generate a harmonious, contrast-verified creative theme using color theory."""
    rng = random.Random(seed)
    dark = mode == "dark" or (mode != "light" and rng.random() < 0.78)
    base_hue = rng.uniform(0, 360)
    harmony_offset = rng.choice([28, 42, 150, 180, 210])
    accent_hue = (base_hue + rng.choice([0, 20, 160, 200])) % 360
    sec_hue = (accent_hue + harmony_offset) % 360

    sat_accent = rng.uniform(58, 84) if mode != "muted" else rng.uniform(32, 52)
    if mode == "vibrant":
        sat_accent = rng.uniform(76, 94)

    if dark:
        bg_sat = rng.uniform(8, 24)
        window = hsv_to_hex(base_hue, bg_sat, rng.uniform(7.0, 10.5))
        panel = hsv_to_hex(base_hue, bg_sat * 0.9, rng.uniform(10.5, 14.5))
        panel_alt = lighten(panel, 0.06)
        sidebar = mix_colors(window, panel, 0.45)
        toolbar = mix_colors(window, panel, 0.65)
        pasteboard = darken(window, 0.28)
        field = lighten(panel, 0.09)
        field_hover = lighten(panel, 0.15)
        button = lighten(panel, 0.10)
        button_hover = lighten(panel, 0.17)
        border = lighten(panel, 0.14)
        border_strong = lighten(panel, 0.26)
        divider = lighten(panel, 0.09)
        text = hsv_to_hex(base_hue, 5, 95)
        text_dim = hsv_to_hex(base_hue, 10, 70)
        text_faint = hsv_to_hex(base_hue, 10, 47)
        accent = hsv_to_hex(accent_hue, sat_accent, rng.uniform(78, 95))
        accent_secondary = hsv_to_hex(sec_hue, sat_accent * 0.9, rng.uniform(76, 94))
        accent_hover = lighten(accent, 0.14)
        selection = mix_colors(panel, accent, 0.30)
        highlight = mix_colors(panel, accent, 0.18)
    else:
        bg_sat = rng.uniform(4, 14)
        window = hsv_to_hex(base_hue, bg_sat, rng.uniform(91, 95))
        panel = hsv_to_hex(base_hue, bg_sat * 0.35, rng.uniform(97, 100))
        panel_alt = darken(panel, 0.04)
        sidebar = mix_colors(window, panel, 0.5)
        toolbar = mix_colors(window, panel, 0.7)
        pasteboard = darken(window, 0.06)
        field = "#ffffff"
        field_hover = darken(panel, 0.05)
        button = darken(panel, 0.05)
        button_hover = darken(panel, 0.10)
        border = darken(window, 0.11)
        border_strong = darken(window, 0.22)
        divider = darken(window, 0.07)
        text = hsv_to_hex(base_hue, 16, 14)
        text_dim = hsv_to_hex(base_hue, 10, 38)
        text_faint = hsv_to_hex(base_hue, 8, 56)
        accent = hsv_to_hex(accent_hue, sat_accent, rng.uniform(56, 74))
        accent_secondary = hsv_to_hex(sec_hue, sat_accent * 0.85, rng.uniform(54, 72))
        accent_hover = darken(accent, 0.12)
        selection = mix_colors(panel, accent, 0.16)
        highlight = mix_colors(panel, accent, 0.09)

    adjectives = ("Velvet", "Solar", "Nebula", "Prism", "Quartz", "Aether", "Ember", "Solstice", "Horizon", "Lumen")
    nouns = ("Studio", "Atelier", "Canvas", "Spark", "Pulse", "Mist", "Drift", "Nocturne", "Craft", "Forge")
    name = f"{rng.choice(adjectives)} {rng.choice(nouns)}"
    key = f"custom_{_slugify(name)}_{rng.randint(100, 999)}"

    return ThemeSpec(
        key=key,
        name=name,
        dark=dark,
        description="Generated with harmonious color theory & WCAG contrast verification.",
        author="Theme Generator",
        builtin=False,
        window=window,
        panel=panel,
        panel_alt=panel_alt,
        sidebar=sidebar,
        toolbar=toolbar,
        pasteboard=pasteboard,
        field=field,
        field_hover=field_hover,
        button=button,
        button_hover=button_hover,
        selection=selection,
        highlight=highlight,
        border=border,
        border_strong=border_strong,
        divider=divider,
        text=text,
        text_dim=text_dim,
        text_faint=text_faint,
        accent=accent,
        accent_secondary=accent_secondary,
        accent_hover=accent_hover,
        accent_text=best_contrast_text(accent),
        danger="#f43f5e" if dark else "#dc2626",
        warning="#f59e0b" if dark else "#d97706",
        success="#22c55e" if dark else "#16a34a",
        info=accent_secondary,
        gradient_enabled=rng.random() < 0.45,
        gradient_start=accent,
        gradient_end=accent_secondary,
        gradient_angle=rng.choice([120, 135, 145, 160]),
        ambient_glow=dark,
        surface_texture=rng.choice(["none", "dots", "grid", "grain"]),
        background_effect=rng.choice(["ambient_mesh", "aurora_wave", "dot_field", "constellation"]),
        panel_style=rng.choice(["flat", "elevated", "bordered"]),
        toolbar_style=rng.choice(["solid", "floating", "minimal"]),
        canvas_style=rng.choice(["studio_matte", "micro_dots", "blueprint", "vignette"]),
        corner_radius=rng.choice([4, 6, 7, 9, 11]),
        border_width=1,
        icon_stroke=rng.choice([1.5, 1.65, 1.8]),
        shadow_intensity=48 if dark else 24,
    )


# ======================================================================
# Global Active Theme Accessors & ThemeManager Singleton
# ======================================================================
def current() -> ThemeSpec:
    return _current


def set_current(key: str | ThemeSpec, accent: str | None = None) -> ThemeSpec:
    global _current
    if isinstance(key, ThemeSpec):
        spec = key
    else:
        resolved = resolve_theme_key(key)
        spec = THEMES.get(resolved, BUILTIN_THEMES[DEFAULT_THEME])
    if accent and is_valid_hex(accent):
        spec = replace(
            spec,
            accent=accent,
            accent_hover=lighten(accent, 0.14) if spec.dark else darken(accent, 0.12),
            accent_text=best_contrast_text(accent),
            gradient_start=accent,
        )
    _current = spec
    return spec


class ThemeManager(QObject):
    """Centralized theme registry, custom theme storage & live broadcast manager."""

    themeChanged = pyqtSignal(object)
    themesChanged = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._custom_themes: dict[str, ThemeSpec] = {}
        self.reload_custom_themes()

    def reload_custom_themes(self) -> None:
        self._custom_themes.clear()
        themes_dir = user_themes_dir()
        if os.path.isdir(themes_dir):
            for fname in sorted(os.listdir(themes_dir)):
                if not fname.lower().endswith(".json"):
                    continue
                fpath = os.path.join(themes_dir, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    spec = ThemeSpec.from_dict(data, builtin=False)
                    if spec.key in BUILTIN_THEMES:
                        spec = replace(spec, key=f"custom_{spec.key}")
                    self._custom_themes[spec.key] = spec
                except Exception:
                    continue
        self._sync_registry()

    def _sync_registry(self) -> None:
        THEMES.clear()
        THEMES.update(BUILTIN_THEMES)
        THEMES.update(self._custom_themes)

    def all_themes(self) -> list[ThemeSpec]:
        return list(BUILTIN_THEMES.values()) + list(self._custom_themes.values())

    def custom_themes(self) -> list[ThemeSpec]:
        return list(self._custom_themes.values())

    def get(self, key: str, *, system_dark: str = "midnight_studio", system_light: str = "alabaster_atelier") -> ThemeSpec:
        resolved = resolve_theme_key(key, system_dark_key=system_dark, system_light_key=system_light)
        return THEMES.get(resolved, BUILTIN_THEMES[DEFAULT_THEME])

    def apply(self, spec_or_key: str | ThemeSpec, *, emit: bool = True) -> ThemeSpec:
        spec = set_current(spec_or_key)
        if emit:
            self.themeChanged.emit(spec)
        return spec

    def save_custom_theme(self, spec: ThemeSpec) -> ThemeSpec:
        key = _slugify(spec.key or spec.name)
        if key in BUILTIN_THEMES:
            key = f"custom_{key}"
        saved = replace(spec, key=key, builtin=False)
        path = os.path.join(user_themes_dir(), f"{key}.lctheme.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(saved.to_dict(), f, indent=2)
        self._custom_themes[key] = saved
        self._sync_registry()
        self.themesChanged.emit()
        return saved

    def duplicate_theme(self, source: ThemeSpec, new_name: str | None = None) -> ThemeSpec:
        base_name = new_name or f"{source.name} Copy"
        base_key = _slugify(base_name)
        key = base_key
        n = 2
        while key in BUILTIN_THEMES or key in self._custom_themes:
            key = f"{base_key}_{n}"
            n += 1
        dup = replace(source, key=key, name=base_name, author="Custom", builtin=False)
        return self.save_custom_theme(dup)

    def delete_custom_theme(self, key: str) -> bool:
        if key in BUILTIN_THEMES or key not in self._custom_themes:
            return False
        self._custom_themes.pop(key, None)
        for suffix in (".lctheme.json", ".json"):
            p = os.path.join(user_themes_dir(), f"{key}{suffix}")
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        self._sync_registry()
        self.themesChanged.emit()
        return True

    def export_theme(self, spec: ThemeSpec, path: str) -> None:
        data = spec.to_dict()
        data["format"] = "lasercraft-theme-v2"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def import_theme(self, path: str) -> ThemeSpec:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Theme file must contain a JSON object.")
        spec = ThemeSpec.from_dict(data, builtin=False)
        return self.save_custom_theme(spec)


_manager_instance: ThemeManager | None = None


def manager() -> ThemeManager:
    global _manager_instance
    if _manager_instance is None:
        _manager_instance = ThemeManager()
    return _manager_instance


# ======================================================================
# Token-Driven PyQt6 Stylesheet Compiler V2
# ======================================================================
def _gradient_css(start: str, end: str, angle_deg: int) -> str:
    rad = math.radians(angle_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    x1 = 0.5 - dx * 0.5
    y1 = 0.5 - dy * 0.5
    x2 = 0.5 + dx * 0.5
    y2 = 0.5 + dy * 0.5
    return f"qlineargradient(x1:{x1:.2f}, y1:{y1:.2f}, x2:{x2:.2f}, y2:{y2:.2f}, stop:0 {start}, stop:1 {end})"


def build_qpalette(p: ThemeSpec):
    from PyQt6.QtGui import QColor, QPalette

    qp = QPalette()
    qp.setColor(QPalette.ColorRole.Window, QColor(p.window))
    qp.setColor(QPalette.ColorRole.WindowText, QColor(p.text))
    qp.setColor(QPalette.ColorRole.Base, QColor(p.panel))
    qp.setColor(QPalette.ColorRole.AlternateBase, QColor(p.panel_alt))
    qp.setColor(QPalette.ColorRole.ToolTipBase, QColor(p.panel_alt))
    qp.setColor(QPalette.ColorRole.ToolTipText, QColor(p.text))
    qp.setColor(QPalette.ColorRole.Text, QColor(p.text))
    qp.setColor(QPalette.ColorRole.Button, QColor(p.button))
    qp.setColor(QPalette.ColorRole.ButtonText, QColor(p.text))
    qp.setColor(QPalette.ColorRole.BrightText, QColor(p.accent_text))
    qp.setColor(QPalette.ColorRole.Highlight, QColor(p.accent))
    qp.setColor(QPalette.ColorRole.HighlightedText, QColor(p.accent_text))
    qp.setColor(QPalette.ColorRole.Link, QColor(p.accent))
    qp.setColor(QPalette.ColorRole.PlaceholderText, QColor(p.text_faint))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(p.text_faint))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(p.text_faint))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(p.text_faint))
    return qp


def build_stylesheet(
    p: ThemeSpec,
    font_px: int | None = None,
    *,
    high_contrast_focus: bool = False,
) -> str:
    """Compile the V2 token-driven PyQt6 stylesheet from ``ThemeSpec``."""
    from . import icons as _icons

    assets = _icons.ensure_qss_control_assets(p.accent_text, p.text_dim)

    fpx = font_px if font_px is not None else p.font_size
    fweight = p.font_weight
    ffamily = f'"{p.font_family}", {DEFAULT_FONT_STACK}' if p.font_family else DEFAULT_FONT_STACK
    hfamily = f'"{p.heading_font}", {DEFAULT_HEADING_STACK}' if p.heading_font else (ffamily if p.font_family else DEFAULT_HEADING_STACK)
    mfamily = f'"{p.mono_font}", {MONO_FONT_STACK}' if p.mono_font else MONO_FONT_STACK

    d_scale = {"compact": 0.80, "comfortable": 1.0, "spacious": 1.22}.get(p.density, 1.0)
    r = max(0, p.corner_radius)
    r_sm = max(0, min(r, max(2, r - 2)))
    r_lg = r + 3
    bw = max(0, p.border_width)
    focus_bw = max(2, bw + 1) if high_contrast_focus else max(1, bw)

    btn_h = max(18, int(round((p.button_height - 10) * d_scale)))
    pad_v = max(2, int(round(3 * d_scale)))
    pad_h = max(7, int(round(10 * d_scale)))
    input_pv = max(2, int(round(3 * d_scale)))
    input_ph = max(6, int(round(7 * d_scale)))

    # Tactile primary action: clean solid accent (with subtle top highlight) unless theme explicitly uses gradients
    if p.gradient_enabled:
        primary_bg = _gradient_css(p.gradient_start, p.gradient_end, p.gradient_angle)
        primary_hover_bg = _gradient_css(lighten(p.gradient_start, 0.08), lighten(p.gradient_end, 0.08), p.gradient_angle)
        progress_chunk = _gradient_css(p.gradient_start, p.gradient_end, 90)
        slider_fill = _gradient_css(p.accent, p.accent_secondary, 90)
    else:
        primary_bg = (
            f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {lighten(p.accent, 0.08)}, stop:1 {p.accent})"
            if p.dark
            else p.accent
        )
        primary_hover_bg = p.accent_hover
        progress_chunk = p.accent
        slider_fill = p.accent

    # Panel style variations make themes genuinely feel structurally distinct
    if p.panel_style == "bordered":
        inspector_border = f"1px solid {p.border_strong}"
        card_bg = p.panel_alt
        card_border = f"1px solid {p.border_strong}"
    elif p.panel_style == "elevated":
        inspector_border = f"1px solid {p.divider}"
        card_bg = lighten(p.panel, 0.03) if p.dark else "#ffffff"
        card_border = f"1px solid {p.border}"
    elif p.panel_style == "glass":
        inspector_border = f"1px solid {rgba_css(p.border_strong, 0.72)}"
        card_bg = rgba_css(p.panel_alt, 0.82)
        card_border = f"1px solid {rgba_css(p.border_strong, 0.65)}"
    else:  # flat
        inspector_border = f"1px solid {p.divider}"
        card_bg = p.panel_alt
        card_border = f"1px solid {p.divider}"

    topbar_bg = p.window
    rail_bg = p.sidebar
    hud_bg = rgba_css(p.panel, 0.92 if p.dark else 0.96)
    subtle_accent_bg = rgba_css(p.accent, 0.14 if p.dark else 0.11)
    subtle_accent_hover = rgba_css(p.accent, 0.22 if p.dark else 0.16)
    subtle_text_hover = rgba_css(p.text, 0.06 if p.dark else 0.05)
    danger_soft = rgba_css(p.danger, 0.12)
    danger_hover = rgba_css(p.danger, 0.22)
    success_soft = rgba_css(p.success, 0.13)
    warning_soft = rgba_css(p.warning, 0.14)
    focus_ring = p.accent_secondary if high_contrast_focus else p.accent
    handle_border = p.accent if p.dark else p.border_strong
    seg_track_bg = darken(p.panel, 0.16) if p.dark else darken(p.panel_alt, 0.04)

    return f"""
/* ==================== Global Typography & Surfaces ==================== */
* {{
    font-family: {ffamily};
    font-size: {fpx}px;
    font-weight: {fweight};
    outline: none;
}}

QMainWindow, QDialog {{
    background: {p.window};
    color: {p.text};
}}

QWidget {{
    color: {p.text};
}}

QWidget#Panel,
QDockWidget > QWidget,
QScrollArea#PanelScroll > QWidget > QWidget {{
    background: {p.panel};
}}

QWidget#SidebarSurface {{
    background: {p.sidebar};
}}

QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}
QStackedWidget {{
    background: {p.panel};
}}

QToolTip {{
    background: {p.panel_alt};
    color: {p.text};
    border: 1px solid {p.border_strong};
    padding: 5px 9px;
    border-radius: {r_sm}px;
    font-size: {max(10, fpx - 1)}px;
}}

/* ==================== Sleek Menu Bar & Context Menus ==================== */
QMenuBar {{
    background: {p.window};
    border-bottom: 1px solid {p.divider};
    padding: 1px 6px;
    spacing: 1px;
    font-size: {max(10, fpx - 1)}px;
}}
QMenuBar::item {{
    padding: 4px 8px;
    background: transparent;
    border-radius: {r_sm}px;
    color: {p.text_dim};
}}
QMenuBar::item:selected, QMenuBar::item:pressed {{
    background: {subtle_text_hover};
    color: {p.text};
}}

QMenu {{
    background: {p.panel};
    border: 1px solid {p.border_strong};
    border-radius: {r}px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 26px 6px 24px;
    border-radius: {r_sm}px;
    margin: 1px 0;
    color: {p.text};
}}
QMenu::item:selected {{
    background: {p.accent};
    color: {p.accent_text};
}}
QMenu::item:disabled {{
    color: {p.text_faint};
}}
QMenu::separator {{
    height: 1px;
    background: {p.divider};
    margin: 5px 8px;
}}
QMenu::icon {{
    padding-left: 7px;
}}
QMenu::indicator {{
    width: 14px;
    height: 14px;
    margin-left: 6px;
}}

/* ==================== Unified Top Application Bar ==================== */
QWidget#WorkspaceBar, QWidget#StudioTopBar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {lighten(p.sidebar, 0.03) if p.dark else p.panel}, stop:1 {p.sidebar});
    border-bottom: 1px solid {p.divider};
}}

QFrame#ModeSwitcherBar {{
    background: {p.panel};
    border-bottom: 1px solid {p.divider};
}}
QFrame#ModeCapsule {{
    background: {rgba_css('#000000', 0.30) if p.dark else rgba_css('#0f172a', 0.055)};
    border: 1px solid {p.border};
    border-radius: {max(7, r + 1)}px;
}}
QToolButton#ModeTabBtn {{
    background: transparent;
    border: none;
    border-radius: {max(5, r_sm + 1)}px;
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
    font-weight: 500;
    padding: 2px 10px;
}}
QToolButton#ModeTabBtn:hover {{
    color: {p.text};
}}
QToolButton#ModeTabBtn:checked {{
    background: transparent;
    color: {p.text};
    font-weight: 700;
}}
QLabel#ModeTagPill {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {max(4, r_sm)}px;
    color: {p.text_dim};
    font-size: {max(9, fpx - 3)}px;
    font-weight: 700;
    letter-spacing: 0.7px;
    text-transform: uppercase;
    padding: 2px 7px;
}}
QPushButton#ModeSendBtn {{
    background: {rgba_css(p.panel_alt, 0.65)};
    border: 1px solid {p.border};
    border-radius: {max(5, r_sm + 1)}px;
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
    font-weight: 600;
    padding: 2px 10px;
}}
QPushButton#ModeSendBtn:hover {{
    background: {p.button_hover};
    border-color: {p.border_strong};
    color: {p.text};
}}
QFrame#ShortcutHudPill {{
    background: {rgba_css(p.panel, 0.94)};
    border: 1px solid {p.border_strong};
    border-radius: {max(9, r + 3)}px;
}}

QLabel#BrandTitle {{
    font-family: {hfamily};
    font-size: {fpx + 2}px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.2px;
}}
QLabel#BrandSubtitle {{
    font-size: {max(9, fpx - 2)}px;
    font-weight: 600;
    color: {p.text_faint};
    letter-spacing: 0.8px;
    text-transform: uppercase;
}}
QLabel#BrandVersion {{
    font-size: {max(9, fpx - 3)}px;
    font-weight: 600;
    color: {p.text_dim};
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {max(3, r_sm)}px;
    padding: 1px 5px;
}}

/* Command Search Pill in Top Bar */
QPushButton#CommandSearchBtn {{
    background: {p.field};
    border: 1px solid {p.border};
    border-radius: {max(6, r)}px;
    color: {p.text_faint};
    padding: 4px 10px;
    min-height: 20px;
    text-align: left;
    font-weight: 400;
}}
QPushButton#CommandSearchBtn:hover {{
    background: {p.field_hover};
    border-color: {p.border_strong};
    color: {p.text_dim};
}}

/* ==================== Vertical Left Workflow Rail ==================== */
QWidget#WorkflowRail {{
    background: {rail_bg};
    border-right: 1px solid {p.divider};
}}
QToolButton#RailButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r}px;
    padding: 5px 2px;
    color: {p.text_faint};
    font-size: {max(9, fpx - 3)}px;
    font-weight: 600;
}}
QToolButton#RailButton:hover {{
    background: {subtle_text_hover};
    color: {p.text};
}}
QToolButton#RailButton:checked {{
    background: {subtle_accent_bg};
    color: {p.text};
    border-color: {rgba_css(p.accent, 0.25)};
}}

/* ==================== Document Tabs Integrated in Top Bar ==================== */
QTabBar#DocTabs {{
    background: transparent;
}}
QTabBar#DocTabs::tab {{
    background: transparent;
    color: {p.text_dim};
    padding: 5px 10px;
    min-width: 84px;
    max-width: 190px;
    margin: 2px 2px;
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    font-weight: 500;
}}
QTabBar#DocTabs::tab:hover {{
    background: {subtle_text_hover};
    color: {p.text};
}}
QTabBar#DocTabs::tab:selected {{
    background: {p.panel_alt};
    color: {p.text};
    border: 1px solid {p.border};
    border-top: 2px solid {p.accent};
    font-weight: 600;
}}

/* ==================== Contextual Tool Options Strip ==================== */
QWidget#ContextStrip, QToolBar#OptionsBar {{
    background: {p.panel};
    border-bottom: 1px solid {p.divider};
    padding: 2px 10px;
}}
QLabel#ToolNameBadge {{
    background: {subtle_accent_bg};
    color: {p.accent if p.dark else p.text};
    border: 1px solid {rgba_css(p.accent, 0.30)};
    border-radius: {r_sm}px;
    padding: 2px 8px;
    font-weight: 600;
    font-size: {max(10, fpx - 1)}px;
}}

/* ==================== Left Tool Rail & Grouped Flyouts ==================== */
QWidget#ToolRailSurface, QToolBar#ToolsBar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p.toolbar}, stop:1 {darken(p.toolbar, 0.04) if p.dark else p.sidebar});
    border-right: 1px solid {p.divider};
}}
QWidget#ToolRailSurface QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r}px;
}}
QWidget#ToolRailSurface QToolButton:hover {{
    background: {subtle_text_hover};
    border-color: {p.border};
}}
QWidget#ToolRailSurface QToolButton:checked {{
    background: {subtle_accent_bg};
    border-color: {rgba_css(p.accent, 0.42)};
}}
QToolBar {{
    background: {p.toolbar};
    border: none;
    spacing: 2px;
    padding: 4px;
}}
QToolBar::separator {{
    background: {p.divider};
    width: 1px;
    height: 1px;
    margin: 5px 4px;
}}
QFrame#ToolFlyout {{
    background: {p.panel};
    border: 1px solid {p.border_strong};
    border-radius: {r_lg}px;
}}
QFrame#ToolPreviewCard {{
    background: {p.panel};
    border: 1px solid {p.border_strong};
    border-radius: {r_lg + 2}px;
}}
QLabel#PreviewTitle {{
    font-family: {hfamily};
    color: {p.text};
    font-size: {fpx + 1}px;
    font-weight: 700;
}}
QLabel#PreviewDesc {{
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
}}
QLabel#RailMicroTag {{
    color: {p.text_faint};
    font-size: {max(8, fpx - 4)}px;
    font-weight: 700;
    letter-spacing: 0.4px;
}}

/* ==================== Unified Right Inspector Drawer ==================== */
QWidget#InspectorPane {{
    background: {p.panel};
    border-left: {inspector_border};
}}
QWidget#InspectorHeader {{
    background: {p.sidebar};
    border-bottom: 1px solid {p.divider};
}}
QWidget#InspectorSubHeader {{
    background: {p.sidebar};
    border-top: 1px solid {p.divider};
    border-bottom: 1px solid {p.divider};
}}
QToolButton#InspectorTab {{
    padding: 6px 9px;
    border-radius: {r_sm}px;
    border: none;
    color: {p.text_dim};
    font-weight: 600;
    font-size: {max(10, fpx - 1)}px;
    background: transparent;
}}
QToolButton#InspectorTab:hover {{
    color: {p.text};
    background: {subtle_text_hover};
}}
QToolButton#InspectorTab:checked {{
    color: {p.text};
    background: transparent;
}}
QToolButton#WorkspaceTab {{
    padding: 5px 11px;
    border-radius: {r_sm}px;
    border: none;
    color: {p.text_dim};
    font-weight: 600;
    background: transparent;
}}
QToolButton#WorkspaceTab:hover {{
    color: {p.text};
    background: {subtle_text_hover};
}}
QToolButton#WorkspaceTab:checked {{
    color: {p.text};
    background: {subtle_accent_bg};
}}

/* ==================== Floating Canvas HUD & Selection Bar ==================== */
QFrame#FloatingHUD {{
    background: {hud_bg};
    border: 1px solid {p.border};
    border-radius: {max(8, r + 2)}px;
}}
QFrame#FloatingHUD QToolButton:checked {{
    background: {subtle_text_hover};
    border: 1px solid {p.border_strong};
    color: {p.text};
}}
QFrame#FloatingContextBar {{
    background: {hud_bg};
    border: 1px solid {p.border};
    border-radius: {max(8, r + 2)}px;
}}

QLabel#SaveStatus {{
    color: {p.text_faint};
    font-size: {max(10, fpx - 1)}px;
    padding: 0 4px;
}}
QLabel#SaveStatusDirty {{
    color: {p.warning};
    font-size: {max(10, fpx - 1)}px;
    font-weight: 600;
    padding: 0 4px;
}}

/* ==================== Home Screen & Editorial Surfaces ==================== */
QWidget#HomeSurface {{
    background: {p.window};
}}
QFrame#HomeHero {{
    background: {p.panel};
    border: 1px solid {p.border};
    border-radius: {r_lg + 2}px;
}}
QPushButton#PresetTile {{
    background: {p.panel};
    border: 1px solid {p.border};
    border-radius: {r}px;
    padding: 8px 10px;
    text-align: left;
    min-height: 44px;
}}
QPushButton#PresetTile:hover {{
    background: {p.panel_alt};
    border-color: {p.accent};
}}
QPushButton#WorkflowRowBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r}px;
    padding: 7px 10px;
    text-align: left;
    min-height: 36px;
}}
QPushButton#WorkflowRowBtn:hover {{
    background: {p.panel_alt};
    border-color: {p.border};
}}
QPushButton#RecentItemBtn {{
    background: {p.panel};
    border: 1px solid {p.divider};
    border-radius: {r}px;
    padding: 6px 10px;
    text-align: left;
}}
QPushButton#RecentItemBtn:hover {{
    background: {p.panel_alt};
    border-color: {p.border_strong};
}}

/* ==================== Command Palette Modal ==================== */
QFrame#CommandPaletteCard {{
    background: {p.panel};
    border: 1px solid {p.border_strong};
    border-radius: {r_lg + 2}px;
}}
QLineEdit#CommandPaletteInput {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {p.divider};
    border-radius: 0px;
    padding: 12px 14px;
    font-size: {fpx + 2}px;
    color: {p.text};
}}

/* ==================== Docks & TabWidgets ==================== */
QDockWidget {{
    color: {p.text_dim};
    font-weight: 600;
}}
QDockWidget::title {{
    background: {p.sidebar};
    padding: 6px 10px;
    border-bottom: 1px solid {p.divider};
    text-transform: uppercase;
    letter-spacing: 0.6px;
    font-size: {max(9, fpx - 2)}px;
    color: {p.text_dim};
}}
QMainWindow::separator {{
    background: {p.divider};
    width: 1px;
    height: 1px;
}}
QMainWindow::separator:hover {{
    background: {p.accent};
}}

QTabWidget::pane {{
    border: none;
    border-top: 1px solid {p.divider};
    background: {p.panel};
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: {p.text_dim};
    padding: 7px 11px;
    border: none;
    border-bottom: 2px solid transparent;
    margin-right: 1px;
    font-weight: 500;
}}
QTabBar::tab:hover {{
    color: {p.text};
    background: {subtle_text_hover};
}}
QTabBar::tab:selected {{
    color: {p.text};
    font-weight: 600;
    border-bottom: 2px solid {p.accent};
}}

/* ==================== Buttons (Clear Visual Hierarchy) ==================== */
QPushButton {{
    background: {p.button};
    color: {p.text};
    border: {bw}px solid {p.border};
    border-radius: {r}px;
    padding: {pad_v}px {pad_h}px;
    min-height: {btn_h}px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: {p.button_hover};
    border-color: {p.border_strong};
}}
QPushButton:pressed {{
    background: {p.panel_alt};
}}
QPushButton:focus {{
    border: {focus_bw}px solid {focus_ring};
}}
QPushButton:checked {{
    background: {p.selection};
    border-color: {p.accent};
    color: {p.text};
    font-weight: 600;
}}
QPushButton:disabled {{
    color: {p.text_faint};
    background: {p.panel};
    border-color: {p.divider};
}}

/* Primary CTA — reserved intentionally for high-value actions */
QPushButton#Primary {{
    background: {primary_bg};
    color: {p.accent_text};
    border: 1px solid {p.accent};
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background: {primary_hover_bg};
    border-color: {p.accent_hover};
}}
QPushButton#Primary:pressed {{
    background: {darken(p.accent, 0.10)};
}}
QPushButton#Primary:disabled {{
    background: {p.field};
    color: {p.text_faint};
    border-color: {p.border};
}}

/* Ghost / Tertiary Action */
QPushButton#Tertiary, QPushButton#Flat, QToolButton#Flat {{
    background: transparent;
    border: 1px solid transparent;
    color: {p.text_dim};
}}
QPushButton#Tertiary:hover, QPushButton#Flat:hover, QToolButton#Flat:hover {{
    background: {subtle_text_hover};
    color: {p.text};
}}
QPushButton#Tertiary:checked, QPushButton#Flat:checked, QToolButton#Flat:checked {{
    background: {subtle_accent_bg};
    color: {p.accent if p.dark else p.text};
}}

/* Destructive Action */
QPushButton#Danger {{
    background: {danger_soft};
    color: {p.danger};
    border: 1px solid {rgba_css(p.danger, 0.32)};
    font-weight: 600;
}}
QPushButton#Danger:hover {{
    background: {danger_hover};
    border-color: {p.danger};
}}

/* Unified Segmented Control Track & Segments */
QFrame#SegmentedTrack {{
    background: {seg_track_bg};
    border: 1px solid {p.divider};
    border-radius: {r}px;
    padding: 2px;
}}
QPushButton#PillToggle {{
    border-radius: {max(3, r - 2)}px;
    padding: {max(2, pad_v - 1)}px {max(6, pad_h - 2)}px;
    min-height: {max(18, btn_h - 3)}px;
    background: transparent;
    border: 1px solid transparent;
    color: {p.text_dim};
    font-weight: 500;
}}
QPushButton#PillToggle:hover {{
    color: {p.text};
}}
QPushButton#PillToggle:checked {{
    background: {p.panel_alt};
    color: {p.text};
    border-color: {p.border};
    font-weight: 600;
}}

QPushButton#ThemeCard {{
    min-height: 72px;
    max-height: 72px;
    padding: 0px;
    border: none;
    background: transparent;
}}

QPushButton#ThemePill {{
    background: transparent;
    border: 1px solid {p.border};
    border-radius: {max(6, r)}px;
    padding: 4px 9px;
    min-height: 20px;
    color: {p.text_dim};
    font-weight: 500;
}}
QPushButton#ThemePill:hover {{
    background: {subtle_text_hover};
    border-color: {p.border_strong};
    color: {p.text};
}}

/* Tool Buttons */
QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    padding: 4px;
    color: {p.text_dim};
}}
QToolButton:hover {{
    background: {subtle_text_hover};
    color: {p.text};
}}
QToolButton:pressed {{
    background: {p.panel_alt};
}}
QToolButton:checked {{
    background: {subtle_accent_bg};
    border: 1px solid {rgba_css(p.accent, 0.55)};
    color: {p.text};
}}
QToolButton:disabled {{
    color: {p.text_faint};
}}
QToolButton::menu-indicator {{
    image: none;
}}

/* ==================== Inputs, Combos, Checkboxes (Real Vectors!) & Sliders ==================== */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {p.field};
    color: {p.text};
    border: {bw}px solid {p.border};
    border-radius: {r_sm}px;
    padding: {input_pv}px {input_ph}px;
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
    border-color: {p.border_strong};
    background: {p.field_hover};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: {focus_bw}px solid {focus_ring};
    background: {p.field};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    color: {p.text_faint};
    background: {p.panel};
    border-color: {p.divider};
}}

QSpinBox, QDoubleSpinBox {{
    font-family: {mfamily};
    font-size: {max(10, fpx - 1)}px;
}}
QSpinBox#CleanSpin, QDoubleSpinBox#CleanSpin {{
    padding: 2px 6px;
    background: {rgba_css(p.field, 0.72)};
    border-color: {p.divider};
}}
QSpinBox#CleanSpin:hover, QDoubleSpinBox#CleanSpin:hover,
QSpinBox#CleanSpin:focus, QDoubleSpinBox#CleanSpin:focus {{
    background: {p.field};
    border-color: {p.border_strong};
}}
QSpinBox#CleanSpin::up-button, QSpinBox#CleanSpin::down-button,
QDoubleSpinBox#CleanSpin::up-button, QDoubleSpinBox#CleanSpin::down-button {{
    width: 0px;
    height: 0px;
    border: none;
}}
QSpinBox#CleanSpin::up-arrow, QSpinBox#CleanSpin::down-arrow,
QDoubleSpinBox#CleanSpin::up-arrow, QDoubleSpinBox#CleanSpin::down-arrow {{
    image: none;
    width: 0px;
    height: 0px;
}}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 14px;
    border: none;
    background: transparent;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{assets['chevron_up']}");
    width: 9px;
    height: 9px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{assets['chevron_down']}");
    width: 9px;
    height: 9px;
}}

QComboBox {{
    padding-right: 24px;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url("{assets['chevron_down']}");
    width: 12px;
    height: 12px;
}}
QComboBox QAbstractItemView {{
    background: {p.panel};
    border: 1px solid {p.border_strong};
    border-radius: {r_sm}px;
    padding: 4px;
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
    outline: 0;
}}

QCheckBox, QRadioButton {{
    spacing: 8px;
    background: transparent;
    color: {p.text};
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border: {max(1, bw)}px solid {p.border_strong};
    background: {p.field};
}}
QCheckBox::indicator {{
    border-radius: {min(4, max(2, r_sm))}px;
}}
QRadioButton::indicator {{
    border-radius: 8px;
}}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
    border-color: {p.accent};
}}
QCheckBox::indicator:checked {{
    background: {p.accent};
    border-color: {p.accent};
    image: url("{assets['check']}");
}}
QRadioButton::indicator:checked {{
    background: {p.accent};
    border-color: {p.accent};
    image: url("{assets['radio']}");
}}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
    background: {p.panel_alt};
    border-color: {p.divider};
}}

QSlider::groove:horizontal {{
    height: 3px;
    background: {p.field_hover};
    border-radius: 1px;
}}
QSlider::sub-page:horizontal {{
    background: {slider_fill};
    border-radius: 1px;
}}
QSlider::handle:horizontal {{
    background: {p.text};
    border: 1.5px solid {handle_border};
    width: 11px;
    height: 11px;
    margin: -5px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: {p.accent_hover};
    border-color: {p.text};
}}
QSlider::groove:horizontal:disabled {{
    background: {p.panel_alt};
}}
QSlider::sub-page:horizontal:disabled {{
    background: {p.border_strong};
}}

QProgressBar {{
    background: {p.field};
    border: 1px solid {p.divider};
    border-radius: {max(4, r_sm)}px;
    text-align: center;
    color: {p.text};
    max-height: 10px;
    font-size: {max(9, fpx - 3)}px;
}}
QProgressBar::chunk {{
    background: {progress_chunk};
    border-radius: {max(3, r_sm - 1)}px;
}}

/* ==================== Lists, Trees & Tables ==================== */
QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView {{
    background: transparent;
    border: none;
    alternate-background-color: {rgba_css(p.panel_alt, 0.45)};
    outline: 0;
    padding: 2px;
}}
QListWidget#BorderedList, QTableWidget {{
    background: {p.panel};
    border: 1px solid {p.divider};
    border-radius: {r_sm}px;
}}
QListWidget::item, QTreeWidget::item, QTreeView::item {{
    padding: 5px 7px;
    border-radius: {r_sm}px;
}}
QListWidget::item:selected, QTreeWidget::item:selected, QTreeView::item:selected, QTableView::item:selected {{
    background: {p.selection};
    color: {p.text};
}}
QTreeWidget::branch:selected, QTreeView::branch:selected {{
    background: {p.panel};
}}
QListWidget::item:hover, QTreeWidget::item:hover, QTreeView::item:hover {{
    background: {subtle_text_hover};
}}
QHeaderView::section {{
    background: {p.sidebar};
    color: {p.text_dim};
    border: none;
    border-right: 1px solid {p.divider};
    border-bottom: 1px solid {p.divider};
    padding: 6px 10px;
    font-weight: 600;
    font-size: {max(10, fpx - 1)}px;
}}

/* ==================== Thin Scrollbars ==================== */
QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 2px 1px;
}}
QScrollBar::handle:vertical {{
    background: {rgba_css(p.border_strong, 0.55)};
    min-height: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p.accent};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 7px;
    margin: 1px 2px;
}}
QScrollBar::handle:horizontal {{
    background: {rgba_css(p.border_strong, 0.55)};
    min-width: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {p.accent};
}}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    width: 0;
    height: 0;
    background: transparent;
}}

/* ==================== Refined Status Bar ==================== */
QStatusBar {{
    background: {p.window};
    border-top: 1px solid {p.divider};
    color: {p.text_dim};
    padding: 1px 8px;
    font-size: {max(10, fpx - 1)}px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QLabel {{
    color: {p.text_dim};
    padding: 2px 6px;
    font-size: {max(10, fpx - 1)}px;
}}
QLabel#StatusPill {{
    background: transparent;
    color: {p.text_dim};
    font-family: {mfamily};
    font-size: {max(10, fpx - 1)}px;
    padding: 1px 6px;
}}
QLabel#StatusMono {{
    background: transparent;
    color: {p.text_dim};
    font-family: {mfamily};
    font-size: {max(10, fpx - 1)}px;
    padding: 1px 6px;
}}

QSplitter::handle {{
    background: {p.divider};
}}
QSplitter::handle:hover {{
    background: {p.accent};
}}

/* ==================== Typography & Design-System Primitives ==================== */
QLabel#HeroTitle {{
    font-family: {hfamily};
    font-size: {fpx + 13}px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.4px;
}}
QLabel#AppTitle {{
    font-family: {hfamily};
    font-size: {fpx + 8}px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#PageTitle {{
    font-family: {hfamily};
    font-size: {fpx + 5}px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.2px;
}}
QLabel#SectionTitle {{
    color: {p.text_faint};
    font-size: {max(9, fpx - 2)}px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.9px;
    padding: 4px 0 2px 0;
}}
QLabel#SubHeading {{
    font-family: {hfamily};
    color: {p.text};
    font-size: {fpx + 1}px;
    font-weight: 600;
}}
QLabel#Hint {{
    color: {p.text_faint};
    font-size: {max(10, fpx - 1)}px;
}}
QLabel#NumericValue {{
    font-family: {mfamily};
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
}}
QLabel#KbdBadge {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {max(3, r_sm - 1)}px;
    padding: 1px 5px;
    color: {p.text_dim};
    font-family: {mfamily};
    font-size: {max(9, fpx - 2)}px;
    font-weight: 600;
}}
QLabel#Badge {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {r_sm}px;
    padding: 2px 7px;
    color: {p.text_dim};
    font-size: {max(9, fpx - 2)}px;
}}
QLabel#AccentBadge {{
    background: {subtle_accent_bg};
    border: 1px solid {rgba_css(p.accent, 0.35)};
    border-radius: {r_sm}px;
    padding: 2px 7px;
    color: {p.accent if p.dark else p.text};
    font-weight: 600;
    font-size: {max(9, fpx - 2)}px;
}}
QLabel#Warning {{
    color: {p.warning};
    background: {warning_soft};
    border-radius: {r_sm}px;
    padding: 2px 7px;
    font-weight: 600;
}}
QLabel#Error {{
    color: {p.danger};
    background: {danger_soft};
    border-radius: {r_sm}px;
    padding: 2px 7px;
    font-weight: 600;
}}
QLabel#Success {{
    color: {p.success};
    background: {success_soft};
    border-radius: {r_sm}px;
    padding: 2px 7px;
    font-weight: 600;
}}

QFrame#Separator {{
    background: {p.divider};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QFrame#VDivider {{
    background: {p.divider};
    border: none;
    max-width: 1px;
    min-width: 1px;
}}
QFrame#SurfaceSubtle {{
    background: {card_bg};
    border: {card_border};
    border-radius: {r}px;
}}
QFrame#Card {{
    background: {card_bg};
    border: {card_border};
    border-radius: {r_lg}px;
}}

/* Open Editorial Collapsible Section Headers (NO heavy tinted bars) */
QToolButton#SectionHeader {{
    border: none;
    border-top: 1px solid {p.divider};
    border-radius: 0;
    background: transparent;
    color: {p.text_dim};
    font-size: {max(9, fpx - 2)}px;
    font-weight: 700;
    letter-spacing: 0.9px;
    padding: 9px 12px 6px 10px;
    text-align: left;
}}
QToolButton#SectionHeader:hover {{
    color: {p.text};
    background: {subtle_text_hover};
}}

/* Preferences & Theme Studio Navigation Rail */
QListWidget#NavRail {{
    background: {p.sidebar};
    border: none;
    border-right: 1px solid {p.divider};
    padding: 8px 6px;
}}
QListWidget#NavRail::item {{
    padding: 8px 11px;
    margin: 1px 0;
    border-radius: {r_sm}px;
    color: {p.text_dim};
    font-weight: 500;
}}
QListWidget#NavRail::item:hover {{
    background: {subtle_text_hover};
    color: {p.text};
}}
QListWidget#NavRail::item:selected {{
    background: {subtle_accent_bg};
    color: {p.text};
    font-weight: 600;
    border-left: 2.5px solid {p.accent};
}}

QWidget#DialogFooter {{
    background: {p.sidebar};
    border-top: 1px solid {p.divider};
}}
"""
