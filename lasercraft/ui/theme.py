"""Centralized Design System, Theme Engine, Built-in Themes & Stylesheet Generator.

Provides:
- ``ThemeSpec`` (also aliased as ``Palette`` for backward compatibility) containing all
  color, gradient, atmosphere, spacing, radius, typography, and animation tokens.
- 15 distinct hand-crafted built-in themes + Automatic System Theme + harmonious Random
  Theme Generator + safe JSON custom theme persistence/import/export.
- ``ThemeManager`` singleton emitting Qt signals on live theme changes.
- ``build_stylesheet()`` generating a cohesive, token-driven PyQt6 stylesheet.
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
    '"Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Cantarell", "Noto Sans", sans-serif'
)
MONO_FONT_STACK = '"Cascadia Code", "JetBrains Mono", "Consolas", "Fira Code", monospace'

# Spacing scale (px) kept for compatibility; dynamic panels also read current().ui_spacing
SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL = 2, 4, 8, 12, 16
RADIUS = 8


# ======================================================================
# Color Math & WCAG Contrast Utilities
# ======================================================================
def is_valid_hex(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_RE.match(value.strip()))


def sanitize_hex(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        s = value.strip()
        if len(s) == 4 and s.startswith("#"):
            # expand #RGB -> #RRGGBB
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
    """Return (hue 0..360, sat 0..100, val 0..100)."""
    r, g, b = hex_to_rgb(hex_color)
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    return h * 360.0, s * 100.0, v * 100.0


def hsv_to_hex(h: float, s: float, v: float) -> str:
    """Accept (hue 0..360, sat 0..100, val 0..100)."""
    r, g, b = colorsys.hsv_to_rgb((h % 360.0) / 360.0, max(0.0, min(1.0, s / 100.0)), max(0.0, min(1.0, v / 100.0)))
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
# Theme Specification (Centralized Design Tokens)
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


@dataclass(frozen=True)
class ThemeSpec:
    """Complete, self-contained visual identity specification for LaserCraft Studio."""

    # Metadata
    key: str
    name: str
    dark: bool
    description: str = ""
    author: str = "LaserCraft Studio"
    builtin: bool = True

    # Core surfaces & chrome
    window: str = "#111218"
    panel: str = "#171923"
    panel_alt: str = "#1e2130"
    sidebar: str = "#141620"
    toolbar: str = "#151722"
    pasteboard: str = "#0c0d12"

    # Interactive controls
    field: str = "#212434"
    field_hover: str = "#2a2e42"
    button: str = "#232738"
    button_hover: str = "#2d3247"
    selection: str = "#332957"
    highlight: str = "#262040"

    # Borders & dividers
    border: str = "#292d3f"
    border_strong: str = "#3d435c"
    divider: str = "#242838"

    # Typography colors
    text: str = "#eceef5"
    text_dim: str = "#a6adc8"
    text_faint: str = "#6c738f"

    # Accents & semantic states
    accent: str = "#8b5cf6"
    accent_secondary: str = "#38bdf8"
    accent_hover: str = "#9f75ff"
    accent_text: str = "#ffffff"
    danger: str = "#f43f5e"
    warning: str = "#f59e0b"
    success: str = "#22c55e"
    info: str = "#38bdf8"

    # Gradients & Atmosphere
    gradient_enabled: bool = True
    gradient_start: str = "#8b5cf6"
    gradient_end: str = "#38bdf8"
    gradient_angle: int = 135
    ambient_glow: bool = True
    surface_texture: str = "dots"  # none | dots | grid | grain
    background_effect: str = "ambient_mesh"  # none | ambient_mesh | aurora_wave | dot_field | constellation

    # Geometry & Spacing
    corner_radius: int = 8
    border_width: int = 1
    ui_spacing: int = 8
    panel_spacing: int = 10
    button_height: int = 30
    icon_size: int = 18
    density: str = "comfortable"  # compact | comfortable | spacious
    shadow_intensity: int = 48  # 0..100
    blur_intensity: int = 30  # 0..100
    transparency: int = 0  # 0..30 (subtle translucent chrome/window opacity)

    # Typography
    font_family: str = ""  # empty = platform UI stack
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
        """Safely construct a ThemeSpec from arbitrary JSON data with strict validation."""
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
            elif name in ("key", "name", "description", "author", "font_family"):
                kwargs[name] = str(val).strip() if val is not None else getattr(base, name)
            elif name == "surface_texture":
                kwargs[name] = val if val in ("none", "dots", "grid", "grain") else base.surface_texture
            elif name == "background_effect":
                kwargs[name] = (
                    val
                    if val in ("none", "ambient_mesh", "aurora_wave", "dot_field", "constellation")
                    else base.background_effect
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


# Backward compatibility alias
Palette = ThemeSpec


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "custom_theme"


# ======================================================================
# 15 Hand-Crafted Built-in Themes (Each with Distinct Identity)
# ======================================================================
BUILTIN_THEMES: dict[str, ThemeSpec] = {
    "midnight_studio": ThemeSpec(
        key="midnight_studio",
        name="Midnight Studio",
        dark=True,
        description="Velvet indigo charcoal with amethyst purple accents and soft sapphire highlights.",
        window="#101119",
        panel="#161824",
        panel_alt="#1d2030",
        sidebar="#131520",
        toolbar="#141622",
        pasteboard="#0b0c12",
        field="#202436",
        field_hover="#292e45",
        button="#222639",
        button_hover="#2c314a",
        selection="#32285a",
        highlight="#231e3d",
        border="#282c42",
        border_strong="#3e4566",
        divider="#222638",
        text="#eef0f8",
        text_dim="#a4acc9",
        text_faint="#69708d",
        accent="#7c4dff",
        accent_secondary="#38bdf8",
        accent_hover="#946bff",
        accent_text="#ffffff",
        danger="#f43f5e",
        warning="#f59e0b",
        success="#22c55e",
        info="#38bdf8",
        gradient_enabled=True,
        gradient_start="#7c4dff",
        gradient_end="#38bdf8",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="ambient_mesh",
        corner_radius=8,
        border_width=1,
        shadow_intensity=55,
    ),
    "obsidian": ThemeSpec(
        key="obsidian",
        name="Obsidian",
        dark=True,
        description="Architectural ultra-dark monochrome with restrained platinum contrast and zero noise.",
        window="#0b0c0e",
        panel="#111215",
        panel_alt="#17191d",
        sidebar="#0e0f12",
        toolbar="#101114",
        pasteboard="#070809",
        field="#1a1c21",
        field_hover="#23262d",
        button="#1b1d22",
        button_hover="#252830",
        selection="#2a2d36",
        highlight="#1f2229",
        border="#22252b",
        border_strong="#383c46",
        divider="#1d2026",
        text="#eceef2",
        text_dim="#9ba0ac",
        text_faint="#616672",
        accent="#d6dae3",
        accent_secondary="#8b92a1",
        accent_hover="#edf0f5",
        accent_text="#0d0e11",
        danger="#e55353",
        warning="#d89b3c",
        success="#4fb37a",
        info="#8b9bb4",
        gradient_enabled=False,
        gradient_start="#d6dae3",
        gradient_end="#7d8494",
        gradient_angle=120,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        corner_radius=4,
        border_width=1,
        shadow_intensity=30,
    ),
    "aurora": ThemeSpec(
        key="aurora",
        name="Aurora",
        dark=True,
        description="Polar night blues illuminated by northern teal and cyan luminous gradients.",
        window="#09111e",
        panel="#0e182a",
        panel_alt="#14223a",
        sidebar="#0b1524",
        toolbar="#0d1728",
        pasteboard="#060c16",
        field="#162640",
        field_hover="#1e3252",
        button="#172844",
        button_hover="#20365a",
        selection="#124152",
        highlight="#0f3040",
        border="#1c2f4d",
        border_strong="#2c4870",
        divider="#172740",
        text="#e6f4f8",
        text_dim="#8eb2c7",
        text_faint="#54748a",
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
        gradient_end="#38bdf8",
        gradient_angle=130,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="aurora_wave",
        corner_radius=10,
        border_width=1,
        shadow_intensity=60,
    ),
    "cyberpunk": ThemeSpec(
        key="cyberpunk",
        name="Cyberpunk",
        dark=True,
        description="Crisp neo-noir slate energized by refined magenta, electric cyan, and violet precision.",
        window="#0d0b16",
        panel="#141022",
        panel_alt="#1c1630",
        sidebar="#100d1c",
        toolbar="#120f20",
        pasteboard="#080710",
        field="#1f1936",
        field_hover="#2a2148",
        button="#211b3a",
        button_hover="#2d2450",
        selection="#461b4f",
        highlight="#2e163d",
        border="#302552",
        border_strong="#523c84",
        divider="#261d42",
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
        corner_radius=3,
        border_width=1,
        shadow_intensity=65,
    ),
    "forest": ThemeSpec(
        key="forest",
        name="Forest",
        dark=True,
        description="Deep evergreen pine surfaces paired with serene emerald and warm moss accents.",
        window="#0d1511",
        panel="#121e18",
        panel_alt="#192820",
        sidebar="#101a15",
        toolbar="#111c16",
        pasteboard="#09100c",
        field="#1d2f26",
        field_hover="#253c30",
        button="#1e3127",
        button_hover="#284033",
        selection="#1b4332",
        highlight="#163226",
        border="#23392e",
        border_strong="#365747",
        divider="#1d3026",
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
        gradient_enabled=True,
        gradient_start="#10b981",
        gradient_end="#84cc16",
        gradient_angle=140,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="dot_field",
        corner_radius=9,
        border_width=1,
        shadow_intensity=45,
    ),
    "lavender_dreams": ThemeSpec(
        key="lavender_dreams",
        name="Lavender Dreams",
        dark=True,
        description="Dreamy twilight lavender surfaces with pastel orchid and soft rose highlights.",
        window="#161221",
        panel="#1d182c",
        panel_alt="#26203a",
        sidebar="#191526",
        toolbar="#1b1629",
        pasteboard="#110e1a",
        field="#2b2442",
        field_hover="#362e52",
        button="#2d2645",
        button_hover="#393157",
        selection="#483069",
        highlight="#33244f",
        border="#352d50",
        border_strong="#524678",
        divider="#2c2544",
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
        corner_radius=12,
        border_width=1,
        shadow_intensity=55,
    ),
    "crimson": ThemeSpec(
        key="crimson",
        name="Crimson",
        dark=True,
        description="Editorial dark neutral surfaces accented with dramatic crimson and warm ember.",
        window="#121012",
        panel="#19161a",
        panel_alt="#221e23",
        sidebar="#151216",
        toolbar="#171418",
        pasteboard="#0c0a0d",
        field="#262128",
        field_hover="#322b35",
        button="#29232b",
        button_hover="#362e39",
        selection="#4f1c2b",
        highlight="#361620",
        border="#322b34",
        border_strong="#524354",
        divider="#29232b",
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
        gradient_enabled=True,
        gradient_start="#e11d48",
        gradient_end="#f97316",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="grain",
        background_effect="ambient_mesh",
        corner_radius=6,
        border_width=1,
        shadow_intensity=52,
    ),
    "ocean": ThemeSpec(
        key="ocean",
        name="Ocean",
        dark=True,
        description="Deep marine navy and pelagic slate with vibrant ocean blue and turquoise shimmer.",
        window="#091521",
        panel="#0f1f30",
        panel_alt="#162b40",
        sidebar="#0c1927",
        toolbar="#0e1d2d",
        pasteboard="#061019",
        field="#193148",
        field_hover="#213f5c",
        button="#1b344d",
        button_hover="#244464",
        selection="#13486b",
        highlight="#103650",
        border="#1f3b57",
        border_strong="#315a80",
        divider="#193047",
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
        gradient_end="#2dd4bf",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="dots",
        background_effect="aurora_wave",
        corner_radius=9,
        border_width=1,
        shadow_intensity=52,
    ),
    "warm_minimal": ThemeSpec(
        key="warm_minimal",
        name="Warm Minimal",
        dark=False,
        description="Tactile studio linen, warm stone panels, and refined terracotta accents.",
        window="#efeae2",
        panel="#f9f6f0",
        panel_alt="#f1ece3",
        sidebar="#f4efe7",
        toolbar="#f6f2eb",
        pasteboard="#e4ddd2",
        field="#ffffff",
        field_hover="#f5f0e8",
        button="#f2ece2",
        button_hover="#e8dfd2",
        selection="#f0d9cc",
        highlight="#f7e8df",
        border="#dcd4c7",
        border_strong="#c2b7a6",
        divider="#e3dbd0",
        text="#2b2622",
        text_dim="#655c54",
        text_faint="#978d82",
        accent="#c85a32",
        accent_secondary="#9e7652",
        accent_hover="#b44d28",
        accent_text="#ffffff",
        danger="#c93b3b",
        warning="#b97718",
        success="#2f855a",
        info="#3b7ca5",
        gradient_enabled=True,
        gradient_start="#c85a32",
        gradient_end="#d98a4e",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="grain",
        background_effect="dot_field",
        corner_radius=8,
        border_width=1,
        shadow_intensity=24,
    ),
    "nord": ThemeSpec(
        key="nord",
        name="Nord Studio",
        dark=True,
        description="Arctic blue-gray calm inspired by Polar Night and Frost palettes.",
        window="#242933",
        panel="#2e3440",
        panel_alt="#353c4a",
        sidebar="#292e39",
        toolbar="#2b313c",
        pasteboard="#1f242d",
        field="#3b4252",
        field_hover="#434c5e",
        button="#3b4252",
        button_hover="#465063",
        selection="#3b5369",
        highlight="#344657",
        border="#404859",
        border_strong="#525d73",
        divider="#373e4d",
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
        gradient_enabled=True,
        gradient_start="#88c0d0",
        gradient_end="#5e81ac",
        gradient_angle=135,
        ambient_glow=True,
        surface_texture="none",
        background_effect="aurora_wave",
        corner_radius=6,
        border_width=1,
        shadow_intensity=38,
    ),
    "dracula": ThemeSpec(
        key="dracula",
        name="Dracula Studio",
        dark=True,
        description="Iconic twilight slate-violet energized with vivid purple, rose pink, and icy cyan.",
        window="#1d1e29",
        panel="#282a36",
        panel_alt="#313444",
        sidebar="#222430",
        toolbar="#252734",
        pasteboard="#161720",
        field="#343746",
        field_hover="#404457",
        button="#36394a",
        button_hover="#44475a",
        selection="#483b66",
        highlight="#372f4f",
        border="#3e4154",
        border_strong="#565b75",
        divider="#333647",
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
        corner_radius=8,
        border_width=1,
        shadow_intensity=55,
    ),
    "light_studio": ThemeSpec(
        key="light_studio",
        name="Light Studio",
        dark=False,
        description="Crisp daylight atelier with warm alabaster surfaces, refined shadows, and indigo focus.",
        window="#ecedf2",
        panel="#ffffff",
        panel_alt="#f4f5f8",
        sidebar="#f7f8fb",
        toolbar="#fafbfd",
        pasteboard="#dfe2ea",
        field="#ffffff",
        field_hover="#f2f4f9",
        button="#f3f4f8",
        button_hover="#e7e9f2",
        selection="#dfe6ff",
        highlight="#eef2ff",
        border="#d8dce6",
        border_strong="#bcc3d4",
        divider="#e3e6ef",
        text="#181b24",
        text_dim="#555c6e",
        text_faint="#8a92a6",
        accent="#4f46e5",
        accent_secondary="#0ea5e9",
        accent_hover="#4338ca",
        accent_text="#ffffff",
        danger="#dc2626",
        warning="#d97706",
        success="#16a34a",
        info="#0284c7",
        gradient_enabled=True,
        gradient_start="#4f46e5",
        gradient_end="#0ea5e9",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="dots",
        background_effect="dot_field",
        corner_radius=8,
        border_width=1,
        shadow_intensity=25,
    ),
    "amoled": ThemeSpec(
        key="amoled",
        name="AMOLED",
        dark=True,
        description="True pitch-black OLED canvas with hairline dividers and crisp electric blue highlights.",
        window="#000000",
        panel="#08090c",
        panel_alt="#101217",
        sidebar="#040507",
        toolbar="#06070a",
        pasteboard="#000000",
        field="#12141a",
        field_hover="#1c1f29",
        button="#13161d",
        button_hover="#1e222e",
        selection="#152b4f",
        highlight="#0e1e38",
        border="#1c1f28",
        border_strong="#2f3545",
        divider="#161820",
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
        corner_radius=6,
        border_width=1,
        shadow_intensity=0,
    ),
    "graphite": ThemeSpec(
        key="graphite",
        name="Graphite Studio",
        dark=True,
        description="Color-neutral studio gray crafted for accurate color grading and photography work.",
        window="#18191c",
        panel="#202226",
        panel_alt="#27292e",
        sidebar="#1c1e22",
        toolbar="#1e2024",
        pasteboard="#131417",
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
        corner_radius=6,
        border_width=1,
        shadow_intensity=40,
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
        border="#4f5469",
        border_strong="#8a92b2",
        divider="#3d4254",
        text="#ffffff",
        text_dim="#dcdff0",
        text_faint="#a3a8bf",
        accent="#56b4e9",  # Okabe-Ito sky blue
        accent_secondary="#e69f00",  # Okabe-Ito orange
        accent_hover="#7cc7f2",
        accent_text="#000000",
        danger="#d55e00",  # Okabe-Ito vermillion
        warning="#f0e442",  # Okabe-Ito yellow
        success="#009e73",  # Okabe-Ito bluish green
        info="#56b4e9",
        gradient_enabled=False,
        gradient_start="#56b4e9",
        gradient_end="#e69f00",
        gradient_angle=135,
        ambient_glow=False,
        surface_texture="none",
        background_effect="none",
        corner_radius=6,
        border_width=2,
        shadow_intensity=0,
    ),
}

# Aliases for backward compatibility with v2.0 settings/tests
THEME_ALIASES: dict[str, str] = {
    "daylight": "light_studio",
    "midnight": "midnight_studio",
}

DEFAULT_THEME = "midnight_studio"

# Mutable registry populated with built-ins + loaded custom themes
THEMES: dict[str, ThemeSpec] = dict(BUILTIN_THEMES)

_current: ThemeSpec = BUILTIN_THEMES[DEFAULT_THEME]


# ======================================================================
# System Theme Detection & Harmonious Random Theme Generator
# ======================================================================
def detect_system_dark() -> bool:
    """Detect whether the OS prefers dark mode (Windows Registry, Qt6 colorScheme, fallback True)."""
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


def resolve_theme_key(key: str, *, system_dark_key: str = "midnight_studio", system_light_key: str = "light_studio") -> str:
    if key == "system":
        return system_dark_key if detect_system_dark() else system_light_key
    mapped = THEME_ALIASES.get(key, key)
    if mapped in THEMES:
        return mapped
    return DEFAULT_THEME


def generate_random_theme(mode: str = "any", seed: int | None = None) -> ThemeSpec:
    """Generate a harmonious, contrast-verified creative theme using color theory.

    ``mode`` may be ``"any"``, ``"dark"``, ``"light"``, ``"vibrant"``, or ``"muted"``.
    """
    rng = random.Random(seed)
    dark = mode == "dark" or (mode != "light" and rng.random() < 0.78)
    base_hue = rng.uniform(0, 360)
    harmony_offset = rng.choice([28, 42, 150, 180, 210])
    accent_hue = (base_hue + rng.choice([0, 20, 160, 200])) % 360
    sec_hue = (accent_hue + harmony_offset) % 360

    sat_accent = rng.uniform(62, 86) if mode != "muted" else rng.uniform(35, 55)
    if mode == "vibrant":
        sat_accent = rng.uniform(76, 94)

    if dark:
        bg_sat = rng.uniform(10, 30)
        window = hsv_to_hex(base_hue, bg_sat, rng.uniform(7.5, 11.5))
        panel = hsv_to_hex(base_hue, bg_sat * 0.95, rng.uniform(11.5, 16.0))
        panel_alt = lighten(panel, 0.06)
        sidebar = mix_colors(window, panel, 0.45)
        toolbar = mix_colors(window, panel, 0.65)
        pasteboard = darken(window, 0.25)
        field = lighten(panel, 0.10)
        field_hover = lighten(panel, 0.16)
        button = lighten(panel, 0.11)
        button_hover = lighten(panel, 0.18)
        border = lighten(panel, 0.15)
        border_strong = lighten(panel, 0.28)
        divider = lighten(panel, 0.10)
        text = hsv_to_hex(base_hue, 6, 95)
        text_dim = hsv_to_hex(base_hue, 12, 72)
        text_faint = hsv_to_hex(base_hue, 12, 48)
        accent = hsv_to_hex(accent_hue, sat_accent, rng.uniform(78, 96))
        accent_secondary = hsv_to_hex(sec_hue, sat_accent * 0.9, rng.uniform(76, 94))
        accent_hover = lighten(accent, 0.14)
        selection = mix_colors(panel, accent, 0.34)
        highlight = mix_colors(panel, accent, 0.20)
    else:
        bg_sat = rng.uniform(5, 16)
        window = hsv_to_hex(base_hue, bg_sat, rng.uniform(91, 95))
        panel = hsv_to_hex(base_hue, bg_sat * 0.4, rng.uniform(97, 100))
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
        text = hsv_to_hex(base_hue, 18, 15)
        text_dim = hsv_to_hex(base_hue, 12, 38)
        text_faint = hsv_to_hex(base_hue, 10, 58)
        accent = hsv_to_hex(accent_hue, sat_accent, rng.uniform(58, 76))
        accent_secondary = hsv_to_hex(sec_hue, sat_accent * 0.85, rng.uniform(55, 74))
        accent_hover = darken(accent, 0.12)
        selection = mix_colors(panel, accent, 0.18)
        highlight = mix_colors(panel, accent, 0.10)

    adjectives = ("Velvet", "Solar", "Nebula", "Prism", "Quartz", "Aether", "Ember", "Solstice", "Horizon", "Lumen")
    nouns = ("Studio", "Atelier", "Canvas", "Spark", "Pulse", "Mist", "Drift", "Nocturne", "Craft", "Forge")
    name = f"{rng.choice(adjectives)} {rng.choice(nouns)}"
    key = f"custom_{_slugify(name)}_{rng.randint(100, 999)}"

    return ThemeSpec(
        key=key,
        name=name,
        dark=dark,
        description="Generated with harmonious color theory & contrast verification.",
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
        gradient_enabled=rng.random() < 0.8,
        gradient_start=accent,
        gradient_end=accent_secondary,
        gradient_angle=rng.choice([120, 135, 145, 160]),
        ambient_glow=dark,
        surface_texture=rng.choice(["none", "dots", "grid", "grain"]),
        background_effect=rng.choice(["ambient_mesh", "aurora_wave", "dot_field", "constellation"]),
        corner_radius=rng.choice([4, 6, 8, 10, 12]),
        border_width=1,
        shadow_intensity=45 if dark else 24,
    )


# ======================================================================
# Global Active Theme Accessors & ThemeManager Singleton
# ======================================================================
def current() -> ThemeSpec:
    """Return the active ThemeSpec (widgets doing custom painting read tokens from here)."""
    return _current


def set_current(key: str | ThemeSpec, accent: str | None = None) -> ThemeSpec:
    """Set the active theme by key (supports aliases & 'system') or directly via ThemeSpec."""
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

    themeChanged = pyqtSignal(object)  # emits ThemeSpec
    themesChanged = pyqtSignal()  # emitted when custom themes are added/removed/renamed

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
                    # Gracefully ignore malformed theme files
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

    def get(self, key: str, *, system_dark: str = "midnight_studio", system_light: str = "light_studio") -> ThemeSpec:
        resolved = resolve_theme_key(key, system_dark_key=system_dark, system_light_key=system_light)
        return THEMES.get(resolved, BUILTIN_THEMES[DEFAULT_THEME])

    def apply(self, spec_or_key: str | ThemeSpec, *, emit: bool = True) -> ThemeSpec:
        spec = set_current(spec_or_key)
        if emit:
            self.themeChanged.emit(spec)
        return spec

    def save_custom_theme(self, spec: ThemeSpec) -> ThemeSpec:
        """Persist a user theme to disk and register it immediately."""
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
# Token-Driven PyQt6 Stylesheet Builder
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
    """Build a matching QPalette so Qt native viewports, scroll areas, and dialogs never flash white."""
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
    """Compile a cohesive, token-driven PyQt6 stylesheet from ``ThemeSpec``."""
    fpx = font_px if font_px is not None else p.font_size
    fweight = p.font_weight
    ffamily = f'"{p.font_family}", {DEFAULT_FONT_STACK}' if p.font_family else DEFAULT_FONT_STACK

    # Density scaling
    d_scale = {"compact": 0.78, "comfortable": 1.0, "spacious": 1.24}.get(p.density, 1.0)
    r = max(0, p.corner_radius)
    r_sm = max(0, min(r, max(2, r - 3)))
    r_lg = r + 3
    bw = max(0, p.border_width)
    focus_bw = max(2, bw + 1) if high_contrast_focus else max(1, bw)

    btn_h = max(20, int(round((p.button_height - 10) * d_scale)))
    pad_v = max(2, int(round(5 * d_scale)))
    pad_h = max(6, int(round(12 * d_scale)))
    input_pv = max(2, int(round(4 * d_scale)))
    input_ph = max(5, int(round(8 * d_scale)))
    tab_pv = max(4, int(round(7 * d_scale)))
    tab_ph = max(8, int(round(14 * d_scale)))

    primary_bg = (
        _gradient_css(p.gradient_start, p.gradient_end, p.gradient_angle)
        if p.gradient_enabled
        else p.accent
    )
    primary_hover_bg = (
        _gradient_css(lighten(p.gradient_start, 0.10), lighten(p.gradient_end, 0.10), p.gradient_angle)
        if p.gradient_enabled
        else p.accent_hover
    )
    progress_chunk = (
        _gradient_css(p.gradient_start, p.gradient_end, 90)
        if p.gradient_enabled
        else p.accent
    )
    slider_fill = (
        _gradient_css(p.accent, p.accent_secondary, 90)
        if p.gradient_enabled
        else p.accent
    )
    ws_bar_bg = (
        f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p.window}, stop:0.5 {mix_colors(p.window, p.accent, 0.08)}, stop:1 {p.window})"
        if p.ambient_glow
        else p.window
    )
    dock_title_bg = mix_colors(p.panel, p.panel_alt, 0.7)
    subtle_accent_bg = rgba_css(p.accent, 0.15 if p.dark else 0.12)
    subtle_accent_hover = rgba_css(p.accent, 0.24 if p.dark else 0.18)
    danger_soft = rgba_css(p.danger, 0.14)
    danger_hover = rgba_css(p.danger, 0.25)
    success_soft = rgba_css(p.success, 0.14)
    warning_soft = rgba_css(p.warning, 0.16)
    focus_ring = p.accent_secondary if high_contrast_focus else p.accent
    handle_border = p.accent if p.dark else p.border_strong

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
    border: {max(1, bw)}px solid {p.border_strong};
    padding: 6px 10px;
    border-radius: {r_sm}px;
}}

/* ==================== Menus ==================== */
QMenuBar {{
    background: {p.window};
    border-bottom: 1px solid {p.divider};
    padding: 2px 6px;
    spacing: 2px;
}}
QMenuBar::item {{
    padding: 5px 10px;
    background: transparent;
    border-radius: {r_sm}px;
    color: {p.text_dim};
}}
QMenuBar::item:selected, QMenuBar::item:pressed {{
    background: {p.field_hover};
    color: {p.text};
}}

QMenu {{
    background: {p.panel};
    border: {max(1, bw)}px solid {p.border_strong};
    border-radius: {r}px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 28px 6px 24px;
    border-radius: {r_sm}px;
    margin: 1px 0;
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
    padding-left: 8px;
}}
QMenu::indicator {{
    width: 14px;
    height: 14px;
    margin-left: 6px;
}}

/* ==================== Top Header & Workspace Bar ==================== */
QWidget#WorkspaceBar {{
    background: {ws_bar_bg};
    border-bottom: 1px solid {p.divider};
}}

QLabel#BrandTitle {{
    font-size: {fpx + 2}px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: 0.3px;
}}
QLabel#BrandVersion {{
    font-size: {max(9, fpx - 2)}px;
    font-weight: 600;
    color: {p.accent};
    background: {subtle_accent_bg};
    border: 1px solid {rgba_css(p.accent, 0.32)};
    border-radius: {max(3, r_sm)}px;
    padding: 1px 6px;
}}

QToolButton#WorkspaceTab {{
    padding: {tab_pv}px {tab_ph}px;
    border-radius: {r_sm}px;
    border: none;
    color: {p.text_dim};
    font-weight: 600;
    background: transparent;
}}
QToolButton#WorkspaceTab:hover {{
    color: {p.text};
    background: {rgba_css(p.text, 0.05)};
}}
QToolButton#WorkspaceTab:checked {{
    color: {p.text};
    background: {subtle_accent_bg};
}}

/* ==================== Docks & Tabs ==================== */
QDockWidget {{
    color: {p.text_dim};
    font-weight: 600;
}}
QDockWidget::title {{
    background: {dock_title_bg};
    padding: 7px 10px;
    border-bottom: 1px solid {p.divider};
    text-transform: uppercase;
    letter-spacing: 0.6px;
    font-size: {max(9, fpx - 1)}px;
    color: {p.text_dim};
}}
QDockWidget::close-button, QDockWidget::float-button {{
    border: none;
    background: transparent;
    border-radius: {r_sm}px;
    padding: 2px;
}}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {{
    background: {p.field_hover};
}}

QMainWindow::separator {{
    background: {p.divider};
    width: 2px;
    height: 2px;
}}
QMainWindow::separator:hover {{
    background: {p.accent};
}}

QTabBar {{
    background: {p.sidebar};
}}
QTabBar::tab {{
    background: {p.sidebar};
    color: {p.text_dim};
    padding: {max(4, tab_pv - 1)}px {max(8, tab_ph - 4)}px;
    border: none;
    border-bottom: 2px solid transparent;
    margin-right: 1px;
    border-top-left-radius: {r_sm}px;
    border-top-right-radius: {r_sm}px;
}}
QTabBar::tab:hover {{
    color: {p.text};
    background: {p.panel_alt};
}}
QTabBar::tab:selected {{
    background: {p.panel};
    color: {p.text};
    font-weight: 600;
    border-bottom: 2px solid {p.accent};
}}
QMainWindow > QTabBar::tab {{
    padding: 5px 7px;
    font-size: {max(10, fpx - 1)}px;
}}

QTabWidget::pane {{
    border: {bw}px solid {p.border};
    border-radius: {r}px;
    background: {p.panel};
}}

QWidget#DocTabStrip {{
    background: {p.sidebar};
    border-bottom: 1px solid {p.divider};
}}
QTabBar#DocTabs {{
    background: transparent;
}}
QTabBar#DocTabs::tab {{
    background: transparent;
    color: {p.text_dim};
    padding: {tab_pv}px {tab_ph + 2}px;
    min-width: 96px;
    margin: 3px 2px 0 2px;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: {r}px;
    border-top-right-radius: {r}px;
}}
QTabBar#DocTabs::tab:hover {{
    background: {rgba_css(p.panel_alt, 0.7)};
    color: {p.text};
}}
QTabBar#DocTabs::tab:selected {{
    background: {p.panel};
    color: {p.text};
    border: 1px solid {p.border};
    border-bottom: 2px solid {p.accent};
}}

/* ==================== Buttons (7 Consistent Styles) ==================== */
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

/* Primary CTA Button */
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
    background: {darken(p.accent, 0.12)};
}}
QPushButton#Primary:disabled {{
    background: {p.field};
    color: {p.text_faint};
    border-color: {p.border};
}}

/* Tertiary / Ghost Button */
QPushButton#Tertiary, QPushButton#Flat, QToolButton#Flat {{
    background: transparent;
    border: 1px solid transparent;
    color: {p.text_dim};
}}
QPushButton#Tertiary:hover, QPushButton#Flat:hover, QToolButton#Flat:hover {{
    background: {p.field_hover};
    color: {p.text};
}}
QPushButton#Tertiary:checked, QPushButton#Flat:checked {{
    background: {subtle_accent_bg};
    color: {p.accent};
}}

/* Destructive Button */
QPushButton#Danger {{
    background: {danger_soft};
    color: {p.danger};
    border: 1px solid {rgba_css(p.danger, 0.38)};
    font-weight: 600;
}}
QPushButton#Danger:hover {{
    background: {danger_hover};
    border-color: {p.danger};
}}

/* Pill Toggle / Chip Button */
QPushButton#PillToggle {{
    border-radius: {max(10, btn_h // 2 + 4)}px;
    padding: {max(2, pad_v - 1)}px {pad_h}px;
    background: {p.panel_alt};
    border: 1px solid {p.border};
    color: {p.text_dim};
}}
QPushButton#PillToggle:hover {{
    color: {p.text};
    border-color: {p.border_strong};
}}
QPushButton#PillToggle:checked {{
    background: {subtle_accent_bg};
    color: {p.text};
    border-color: {p.accent};
}}

/* Theme Studio Swatch Card — fixed custom-painted height */
QPushButton#ThemeCard {{
    min-height: 70px;
    max-height: 70px;
    padding: 0px;
    border: none;
    background: transparent;
}}

/* Theme Pill in Top Bar */
QPushButton#ThemePill {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {max(10, r + 4)}px;
    padding: 4px 11px;
    color: {p.text};
    font-weight: 500;
}}
QPushButton#ThemePill:hover {{
    background: {p.field_hover};
    border-color: {p.accent};
}}

/* Tool Buttons & Toolbars */
QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    padding: 5px;
    color: {p.text_dim};
}}
QToolButton:hover {{
    background: {p.field_hover};
    color: {p.text};
}}
QToolButton:pressed {{
    background: {p.panel_alt};
}}
QToolButton:checked {{
    background: {subtle_accent_bg};
    border: 1px solid {rgba_css(p.accent, 0.65)};
    color: {p.text};
}}
QToolButton:disabled {{
    color: {p.text_faint};
}}
QToolButton::menu-indicator {{
    image: none;
}}

QToolBar {{
    background: {p.toolbar};
    border: none;
    spacing: 3px;
    padding: 4px;
}}
QToolBar#ToolsBar {{
    background: {p.toolbar};
    border-right: 1px solid {p.divider};
    padding: 6px 4px;
    spacing: 3px;
}}
QToolBar#OptionsBar {{
    background: {p.panel};
    border-bottom: 1px solid {p.divider};
    padding: 3px 10px;
}}
QToolBar::separator {{
    background: {p.divider};
    width: 1px;
    height: 1px;
    margin: 5px 4px;
}}

QLabel#ToolNameBadge {{
    background: {subtle_accent_bg};
    color: {p.text};
    border: 1px solid {rgba_css(p.accent, 0.35)};
    border-radius: {r_sm}px;
    padding: 3px 10px;
    font-weight: 600;
}}

/* ==================== Inputs, Sliders, Checkboxes & Switches ==================== */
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
}}

QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 15px;
    border: none;
    background: transparent;
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background: {p.panel};
    border: 1px solid {p.border_strong};
    border-radius: {r_sm}px;
    padding: 3px;
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
    outline: 0;
}}

QCheckBox, QRadioButton {{
    spacing: 8px;
    background: transparent;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border: {max(1, bw)}px solid {p.border_strong};
    background: {p.field};
}}
QCheckBox::indicator {{
    border-radius: {min(5, max(3, r_sm))}px;
}}
QRadioButton::indicator {{
    border-radius: 8px;
}}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
    border-color: {p.accent};
}}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background: {p.accent};
    border-color: {p.accent};
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {p.field_hover};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {slider_fill};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {p.text};
    border: 1px solid {handle_border};
    width: 12px;
    height: 12px;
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
    border: 1px solid {p.border};
    border-radius: {max(4, r_sm)}px;
    text-align: center;
    color: {p.text};
    max-height: 14px;
    font-size: {max(9, fpx - 2)}px;
}}
QProgressBar::chunk {{
    background: {progress_chunk};
    border-radius: {max(3, r_sm - 1)}px;
}}

/* ==================== Lists, Trees & Tables ==================== */
QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView {{
    background: {p.panel};
    border: {bw}px solid {p.border};
    border-radius: {r_sm}px;
    alternate-background-color: {p.panel_alt};
    outline: 0;
    padding: 2px;
}}
QListWidget::item, QTreeWidget::item, QTreeView::item {{
    padding: 5px 6px;
    border-radius: {r_sm}px;
}}
QListWidget::item:selected, QTreeWidget::item:selected, QTreeView::item:selected, QTableView::item:selected {{
    background: {p.selection};
    color: {p.text};
}}
QListWidget::item:hover, QTreeWidget::item:hover, QTreeView::item:hover {{
    background: {p.panel_alt};
}}
QHeaderView::section {{
    background: {p.panel_alt};
    color: {p.text_dim};
    border: none;
    border-right: 1px solid {p.divider};
    border-bottom: 1px solid {p.divider};
    padding: 6px 8px;
    font-weight: 600;
}}

QGroupBox {{
    border: 1px solid {p.border};
    border-radius: {r}px;
    margin-top: 16px;
    padding: 12px 10px 10px 10px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: {p.text_dim};
    font-weight: 600;
}}

/* ==================== Modern Thin Scrollbars ==================== */
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px 1px;
}}
QScrollBar::handle:vertical {{
    background: {rgba_css(p.border_strong, 0.72)};
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p.accent};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
    margin: 1px 2px;
}}
QScrollBar::handle:horizontal {{
    background: {rgba_css(p.border_strong, 0.72)};
    min-width: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {p.accent};
}}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    width: 0;
    height: 0;
    background: transparent;
}}

/* ==================== Status Bar ==================== */
QStatusBar {{
    background: {p.window};
    border-top: 1px solid {p.divider};
    color: {p.text_dim};
    padding: 2px 6px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QLabel {{
    color: {p.text_dim};
    padding: 2px 8px;
}}
QLabel#StatusPill {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {r_sm}px;
    padding: 2px 8px;
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
}}
QLabel#StatusMono {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {r_sm}px;
    padding: 2px 8px;
    color: {p.text_dim};
    font-family: {MONO_FONT_STACK};
    font-size: {max(10, fpx - 1)}px;
}}

QSplitter::handle {{
    background: {p.divider};
}}
QSplitter::handle:hover {{
    background: {p.accent};
}}

/* ==================== Typography & Design-System Helpers ==================== */
QLabel#AppTitle {{
    font-size: {fpx + 8}px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#PageTitle {{
    font-size: {fpx + 5}px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#SectionTitle {{
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.7px;
    padding: 6px 0 3px 0;
}}
QLabel#SubHeading {{
    color: {p.text};
    font-size: {fpx + 1}px;
    font-weight: 600;
}}
QLabel#Hint {{
    color: {p.text_faint};
}}
QLabel#NumericValue {{
    font-family: {MONO_FONT_STACK};
    color: {p.text_dim};
}}
QLabel#Badge {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {r_sm}px;
    padding: 2px 7px;
    color: {p.text_dim};
    font-size: {max(9, fpx - 1)}px;
}}
QLabel#AccentBadge {{
    background: {subtle_accent_bg};
    border: 1px solid {rgba_css(p.accent, 0.42)};
    border-radius: {r_sm}px;
    padding: 2px 8px;
    color: {p.accent};
    font-weight: 600;
    font-size: {max(9, fpx - 1)}px;
}}
QLabel#Warning {{
    color: {p.warning};
    background: {warning_soft};
    border-radius: {r_sm}px;
    padding: 2px 6px;
}}
QLabel#Error {{
    color: {p.danger};
    background: {danger_soft};
    border-radius: {r_sm}px;
    padding: 2px 6px;
}}
QLabel#Success {{
    color: {p.success};
    background: {success_soft};
    border-radius: {r_sm}px;
    padding: 2px 6px;
}}

QFrame#Separator {{
    background: {p.divider};
    max-height: 1px;
    min-height: 1px;
}}
QFrame#SurfaceSubtle {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {r}px;
}}
QFrame#Card {{
    background: {p.panel_alt};
    border: 1px solid {p.border};
    border-radius: {r_lg}px;
}}
QFrame#Card:hover {{
    border-color: {p.border_strong};
}}

/* Collapsible Section Headers */
QToolButton#SectionHeader {{
    border: none;
    border-top: 1px solid {p.divider};
    border-radius: 0;
    background: {mix_colors(p.panel, p.panel_alt, 0.55)};
    color: {p.text_dim};
    font-size: {max(10, fpx - 1)}px;
    font-weight: 700;
    letter-spacing: 0.6px;
    padding: 7px 10px;
    text-align: left;
}}
QToolButton#SectionHeader:hover {{
    color: {p.text};
    background: {p.panel_alt};
}}

/* Preferences & Theme Studio Navigation Rail */
QListWidget#NavRail {{
    background: {p.sidebar};
    border: none;
    border-right: 1px solid {p.divider};
    padding: 8px 6px;
}}
QListWidget#NavRail::item {{
    padding: 9px 12px;
    margin: 2px 0;
    border-radius: {r}px;
    color: {p.text_dim};
    font-weight: 500;
}}
QListWidget#NavRail::item:hover {{
    background: {p.panel_alt};
    color: {p.text};
}}
QListWidget#NavRail::item:selected {{
    background: {subtle_accent_bg};
    color: {p.text};
    font-weight: 600;
    border-left: 3px solid {p.accent};
}}

QWidget#DialogFooter {{
    background: {p.sidebar};
    border-top: 1px solid {p.divider};
}}
"""
