"""Customizable Photoshop-style theme & stylesheet engine."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ThemePalette:
    name: str
    bg_main: str
    bg_panel: str
    bg_card: str
    bg_input: str
    canvas_pasteboard: str
    border: str
    border_hover: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    secondary_accent: str
    danger: str


THEMES: dict[str, ThemePalette] = {
    "photoshop_dark": ThemePalette(
        name="Photoshop Carbon Dark",
        bg_main="#1E1E1E",
        bg_panel="#252526",
        bg_card="#2D2D30",
        bg_input="#38383D",
        canvas_pasteboard="#181818",
        border="#3E3E42",
        border_hover="#55555C",
        text_primary="#F0F0F0",
        text_secondary="#CCCCCC",
        text_muted="#8A8A93",
        accent="#0D99FF",
        accent_hover="#007ACC",
        secondary_accent="#6366F1",
        danger="#E11D48",
    ),
    "midnight_slate": ThemePalette(
        name="Midnight Cyber Slate",
        bg_main="#141720",
        bg_panel="#1B1F2B",
        bg_card="#232838",
        bg_input="#2C3246",
        canvas_pasteboard="#0F1118",
        border="#31384E",
        border_hover="#485373",
        text_primary="#F1F5F9",
        text_secondary="#CBD5E1",
        text_muted="#7E8BA3",
        accent="#38BDF8",
        accent_hover="#0284C7",
        secondary_accent="#818CF8",
        danger="#F43F5E",
    ),
    "laser_emerald": ThemePalette(
        name="Laser Workshop Emerald",
        bg_main="#161918",
        bg_panel="#1D2220",
        bg_card="#242B28",
        bg_input="#2E3734",
        canvas_pasteboard="#111413",
        border="#333E3A",
        border_hover="#475953",
        text_primary="#ECFDF5",
        text_secondary="#D1FAE5",
        text_muted="#86A397",
        accent="#10B981",
        accent_hover="#059669",
        secondary_accent="#0EA5E9",
        danger="#EF4444",
    ),
    "crimson_studio": ThemePalette(
        name="Crimson Pro Studio",
        bg_main="#1B1618",
        bg_panel="#241D20",
        bg_card="#2E2529",
        bg_input="#3B3035",
        canvas_pasteboard="#141012",
        border="#45363C",
        border_hover="#5E4952",
        text_primary="#FFF1F2",
        text_secondary="#FECDD3",
        text_muted="#A3858C",
        accent="#F43F5E",
        accent_hover="#E11D48",
        secondary_accent="#A855F7",
        danger="#DC2626",
    ),
    "daylight_light": ThemePalette(
        name="Daylight Studio Light",
        bg_main="#E2E8F0",
        bg_panel="#F1F5F9",
        bg_card="#FFFFFF",
        bg_input="#E2E8F0",
        canvas_pasteboard="#CBD5E1",
        border="#CBD5E1",
        border_hover="#94A3B8",
        text_primary="#0F172A",
        text_secondary="#334155",
        text_muted="#64748B",
        accent="#0284C7",
        accent_hover="#0369A1",
        secondary_accent="#4F46E5",
        danger="#E11D48",
    ),
}


def build_stylesheet(
    theme_key: str = "photoshop_dark",
    custom_accent: str | None = None,
    font_size: int = 12,
) -> str:
    """Generate a full Qt stylesheet for the selected studio theme and UI scale."""
    p = THEMES.get(theme_key, THEMES["photoshop_dark"])
    accent = custom_accent if custom_accent else p.accent
    accent_hover = custom_accent if custom_accent else p.accent_hover
    title_size = max(10, font_size - 1)

    return f"""
QMainWindow, QWidget {{
    background-color: {p.bg_main};
    color: {p.text_primary};
    font-family: "Inter", "Segoe UI", "Noto Sans", sans-serif;
    font-size: {font_size}px;
}}
QMenuBar {{
    background-color: {p.bg_panel};
    color: {p.text_primary};
    border-bottom: 1px solid {p.border};
    padding: 2px 6px;
}}
QMenuBar::item {{
    background: transparent;
    padding: 5px 10px;
    border-radius: 4px;
}}
QMenuBar::item:selected {{
    background-color: {p.bg_input};
}}
QMenu {{
    background-color: {p.bg_card};
    color: {p.text_primary};
    border: 1px solid {p.border};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 24px 6px 14px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {accent};
    color: #FFFFFF;
}}
QMenu::separator {{
    height: 1px;
    background: {p.border};
    margin: 4px 6px;
}}
QFrame#OptionsBar, QFrame#ContextStrip {{
    background-color: {p.bg_panel};
    border-bottom: 1px solid {p.border};
}}
QFrame#LeftToolPalette {{
    background-color: {p.bg_panel};
    border-right: 1px solid {p.border};
}}
QDockWidget {{
    color: {p.text_secondary};
    font-weight: 600;
    font-size: {title_size}px;
    titlebar-close-icon: url(none);
}}
QDockWidget::title {{
    background-color: {p.bg_panel};
    border-top: 1px solid {p.border};
    border-bottom: 1px solid {p.border};
    padding: 6px 10px;
    text-transform: uppercase;
    letter-spacing: 0.6px;
}}
QGroupBox {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 6px;
    margin-top: 9px;
    padding: 11px 9px 9px 9px;
    font-weight: 600;
    color: {p.text_primary};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 5px;
    color: {p.text_muted};
    font-size: {title_size}px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}}
QPushButton {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 5px 10px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {p.border};
    border-color: {p.border_hover};
}}
QPushButton:pressed {{
    background-color: {p.bg_card};
}}
QPushButton:disabled {{
    background-color: {p.bg_panel};
    color: {p.text_muted};
    border-color: {p.border};
}}
QPushButton:checked {{
    background-color: {accent};
    color: #FFFFFF;
    border-color: {accent};
    font-weight: 600;
}}
QPushButton#ToolDockBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 2px;
    font-size: 11px;
    font-weight: 600;
    color: {p.text_secondary};
}}
QPushButton#ToolDockBtn:hover {{
    background-color: {p.bg_input};
    border-color: {p.border};
}}
QPushButton#ToolDockBtn:checked {{
    background-color: {accent};
    color: #FFFFFF;
    border-color: {accent};
}}
QPushButton#PrimaryBtn {{
    background-color: {accent};
    color: #FFFFFF;
    border: 1px solid {accent};
    font-weight: 600;
    padding: 6px 13px;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: {accent_hover};
}}
QPushButton#PrimaryBtn:disabled {{
    background-color: {p.bg_panel};
    color: {p.text_muted};
    border-color: {p.border};
}}
QPushButton#AccentBtn {{
    background-color: {p.secondary_accent};
    color: #FFFFFF;
    border: 1px solid {p.secondary_accent};
    font-weight: 600;
    padding: 7px 13px;
}}
QPushButton#AccentBtn:hover {{
    opacity: 0.9;
}}
QPushButton#DangerBtn {{
    background-color: {p.danger};
    color: #FFFFFF;
    border: 1px solid {p.danger};
    font-weight: 600;
    padding: 5px 11px;
}}
QComboBox, QSpinBox {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 4px 8px;
    font-weight: 500;
}}
QComboBox:hover, QSpinBox:hover {{
    border-color: {p.border_hover};
}}
QComboBox QAbstractItemView {{
    background-color: {p.bg_card};
    color: {p.text_primary};
    selection-background-color: {accent};
    selection-color: #FFFFFF;
    border: 1px solid {p.border};
}}
QTabBar::tab {{
    background-color: {p.bg_main};
    color: {p.text_muted};
    padding: 7px 11px;
    border-bottom: 2px solid transparent;
    font-weight: 600;
    font-size: {title_size}px;
}}
QTabBar::tab:selected {{
    color: {accent};
    background-color: {p.bg_panel};
    border-bottom: 2px solid {accent};
}}
QTabBar::tab:hover:!selected {{
    color: {p.text_primary};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {p.bg_main};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {accent};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {p.text_primary};
    border: 2px solid {accent};
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}}
QCheckBox {{
    spacing: 7px;
    color: {p.text_secondary};
}}
QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 3px;
    border: 1px solid {p.border_hover};
    background: {p.bg_main};
}}
QCheckBox::indicator:checked {{
    background: {accent};
    border-color: {accent};
}}
QListWidget {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 5px;
    color: {p.text_secondary};
    padding: 3px;
}}
QListWidget::item {{
    padding: 5px 8px;
    border-radius: 4px;
}}
QListWidget::item:selected {{
    background-color: {accent};
    color: #FFFFFF;
    font-weight: 600;
}}
QListWidget::item:hover:!selected {{
    background-color: {p.bg_input};
}}
QScrollArea {{
    border: none;
    background-color: transparent;
}}
QStatusBar {{
    background-color: {p.bg_panel};
    color: {p.text_secondary};
    border-top: 1px solid {p.border};
    font-size: {title_size}px;
}}
"""
