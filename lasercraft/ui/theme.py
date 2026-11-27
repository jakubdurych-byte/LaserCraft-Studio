"""Design system: color tokens, spacing and the Qt stylesheet for dark and light themes."""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Palette:
    key: str
    name: str
    dark: bool
    window: str  # outermost background (menu bar, workspace bar)
    panel: str  # dock / panel background
    panel_alt: str  # section headers, list alternate rows
    field: str  # inputs, buttons
    field_hover: str
    border: str
    border_strong: str
    text: str
    text_dim: str
    text_faint: str
    accent: str
    accent_hover: str
    accent_text: str
    danger: str
    warning: str
    success: str
    pasteboard: str  # canvas surrounding area
    selection: str  # list selection background


THEMES: dict[str, Palette] = {
    "graphite": Palette(
        key="graphite", name="Graphite (Dark)", dark=True,
        window="#1b1c1f", panel="#232428", panel_alt="#2a2b30", field="#2f3136", field_hover="#383a40",
        border="#36383e", border_strong="#4a4d55", text="#e6e7ea", text_dim="#a9acb4", text_faint="#73767e",
        accent="#3d8bfd", accent_hover="#5a9dff", accent_text="#ffffff", danger="#e5484d", warning="#f0a63a",
        success="#3fb56b", pasteboard="#18191b", selection="#2f4f7f",
    ),
    "midnight": Palette(
        key="midnight", name="Midnight (Dark Blue)", dark=True,
        window="#14161c", panel="#1a1d25", panel_alt="#20242e", field="#252a35", field_hover="#2e3441",
        border="#2c3240", border_strong="#3f4757", text="#e3e7ef", text_dim="#a2aabb", text_faint="#6c7486",
        accent="#4c8dff", accent_hover="#6aa1ff", accent_text="#ffffff", danger="#ef5b5b", warning="#f2a93b",
        success="#39b86f", pasteboard="#101218", selection="#2c4a7c",
    ),
    "daylight": Palette(
        key="daylight", name="Daylight (Light)", dark=False,
        window="#e9eaed", panel="#f5f5f7", panel_alt="#ececef", field="#ffffff", field_hover="#f0f1f4",
        border="#d4d6db", border_strong="#b8bbc2", text="#1d1f23", text_dim="#50545c", text_faint="#868a93",
        accent="#2f6fdf", accent_hover="#2560c8", accent_text="#ffffff", danger="#d93d42", warning="#c98216",
        success="#2a9a55", pasteboard="#cfd1d6", selection="#cfe0fb",
    ),
}

DEFAULT_THEME = "graphite"

# Spacing scale (px) used across panels for a consistent rhythm.
SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL = 2, 4, 8, 12, 16
RADIUS = 4

_current: Palette = THEMES[DEFAULT_THEME]


def current() -> Palette:
    """The active palette (widgets doing custom painting should read colors from here)."""
    return _current


def set_current(key: str, accent: str | None = None) -> Palette:
    global _current
    pal = THEMES.get(key, THEMES[DEFAULT_THEME])
    if accent:
        pal = replace(pal, accent=accent, accent_hover=accent)
    _current = pal
    return pal


def build_stylesheet(p: Palette, font_px: int = 12) -> str:
    return f"""
* {{ font-size: {font_px}px; }}
QMainWindow, QDialog {{ background: {p.window}; color: {p.text}; }}
QWidget {{ color: {p.text}; }}
QWidget#Panel, QDockWidget > QWidget, QScrollArea#PanelScroll > QWidget > QWidget {{ background: {p.panel}; }}
QScrollArea {{ border: none; background: transparent; }}
QToolTip {{ background: {p.panel_alt}; color: {p.text}; border: 1px solid {p.border_strong}; padding: 5px 7px; border-radius: {RADIUS}px; }}

/* Menus */
QMenuBar {{ background: {p.window}; border-bottom: 1px solid {p.border}; padding: 1px 4px; }}
QMenuBar::item {{ padding: 5px 9px; background: transparent; border-radius: {RADIUS}px; }}
QMenuBar::item:selected {{ background: {p.field_hover}; }}
QMenu {{ background: {p.panel}; border: 1px solid {p.border_strong}; padding: 4px; }}
QMenu::item {{ padding: 5px 26px 5px 22px; border-radius: 3px; }}
QMenu::item:selected {{ background: {p.accent}; color: {p.accent_text}; }}
QMenu::item:disabled {{ color: {p.text_faint}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 6px; }}
QMenu::icon {{ padding-left: 6px; }}

/* Docks */
QDockWidget {{ titlebar-close-icon: none; color: {p.text_dim}; }}
QDockWidget::title {{ background: {p.panel_alt}; padding: 5px 8px; border-bottom: 1px solid {p.border}; text-transform: uppercase; }}
QMainWindow::separator {{ background: {p.window}; width: 3px; height: 3px; }}
QMainWindow::separator:hover {{ background: {p.accent}; }}
QTabBar::tab {{ background: {p.panel_alt}; color: {p.text_dim}; padding: 5px 12px; border: 1px solid {p.border}; border-bottom: none; margin-right: 1px; border-top-left-radius: {RADIUS}px; border-top-right-radius: {RADIUS}px; }}
QTabBar::tab:selected {{ background: {p.panel}; color: {p.text}; }}
QTabBar::tab:hover {{ color: {p.text}; }}
QTabWidget::pane {{ border: 1px solid {p.border}; background: {p.panel}; }}
QTabBar#DocTabs::tab {{ padding: 6px 14px; min-width: 80px; }}
QTabBar#DocTabs::tab:selected {{ border-top: 2px solid {p.accent}; }}

/* Buttons */
QPushButton {{ background: {p.field}; border: 1px solid {p.border}; border-radius: {RADIUS}px; padding: 5px 12px; min-height: 18px; }}
QPushButton:hover {{ background: {p.field_hover}; border-color: {p.border_strong}; }}
QPushButton:pressed {{ background: {p.panel_alt}; }}
QPushButton:checked {{ background: {p.selection}; border-color: {p.accent}; }}
QPushButton:disabled {{ color: {p.text_faint}; background: {p.panel}; border-color: {p.border}; }}
QPushButton#Primary {{ background: {p.accent}; color: {p.accent_text}; border: 1px solid {p.accent}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {p.accent_hover}; }}
QPushButton#Primary:disabled {{ background: {p.field}; color: {p.text_faint}; border-color: {p.border}; }}
QPushButton#Danger {{ color: {p.danger}; }}
QPushButton#Flat, QToolButton#Flat {{ background: transparent; border: none; }}
QPushButton#Flat:hover, QToolButton#Flat:hover {{ background: {p.field_hover}; }}

QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: {RADIUS}px; padding: 4px; }}
QToolButton:hover {{ background: {p.field_hover}; }}
QToolButton:checked {{ background: {p.selection}; border-color: {p.accent}; }}
QToolButton:disabled {{ color: {p.text_faint}; }}
QToolButton::menu-indicator {{ image: none; }}
QToolButton#WorkspaceTab {{ padding: 6px 14px; border-radius: 0; border: none; border-bottom: 2px solid transparent; color: {p.text_dim}; font-weight: 600; }}
QToolButton#WorkspaceTab:hover {{ color: {p.text}; background: transparent; }}
QToolButton#WorkspaceTab:checked {{ color: {p.text}; border-bottom: 2px solid {p.accent}; background: transparent; }}

QToolBar {{ background: {p.panel}; border: none; spacing: 2px; padding: 3px; }}
QToolBar#ToolsBar {{ border-right: 1px solid {p.border}; }}
QToolBar#OptionsBar {{ border-bottom: 1px solid {p.border}; padding: 3px 8px; }}
QToolBar::separator {{ background: {p.border}; width: 1px; height: 1px; margin: 4px; }}

/* Inputs */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
  background: {p.field}; border: 1px solid {p.border}; border-radius: {RADIUS}px; padding: 3px 6px;
  selection-background-color: {p.accent}; selection-color: {p.accent_text}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {p.accent}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {p.text_faint}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 14px; border: none; background: transparent; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {p.panel}; border: 1px solid {p.border_strong}; selection-background-color: {p.accent}; selection-color: {p.accent_text}; outline: 0; }}
QCheckBox, QRadioButton {{ spacing: 7px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {p.border_strong}; background: {p.field}; }}
QCheckBox::indicator {{ border-radius: 3px; }}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; }}
QSlider::groove:horizontal {{ height: 4px; background: {p.field_hover}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p.text}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
QSlider::handle:horizontal:hover {{ background: {p.accent_hover}; }}
QSlider::groove:horizontal:disabled {{ background: {p.panel_alt}; }}
QSlider::sub-page:horizontal:disabled {{ background: {p.border_strong}; }}
QProgressBar {{ background: {p.field}; border: 1px solid {p.border}; border-radius: 3px; text-align: center; color: {p.text}; max-height: 14px; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 2px; }}

/* Lists & trees */
QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView {{
  background: {p.panel}; border: 1px solid {p.border}; alternate-background-color: {p.panel_alt}; outline: 0; }}
QListWidget::item, QTreeWidget::item, QTreeView::item {{ padding: 3px 4px; }}
QListWidget::item:selected, QTreeWidget::item:selected, QTreeView::item:selected, QTableView::item:selected {{ background: {p.selection}; color: {p.text}; }}
QListWidget::item:hover, QTreeWidget::item:hover, QTreeView::item:hover {{ background: {p.panel_alt}; }}
QHeaderView::section {{ background: {p.panel_alt}; color: {p.text_dim}; border: none; border-right: 1px solid {p.border}; border-bottom: 1px solid {p.border}; padding: 4px 6px; }}

QGroupBox {{ border: 1px solid {p.border}; border-radius: {RADIUS}px; margin-top: 14px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {p.text_dim}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {p.border_strong}; min-height: 24px; border-radius: 4px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {p.border_strong}; min-width: 24px; border-radius: 4px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QStatusBar {{ background: {p.window}; border-top: 1px solid {p.border}; color: {p.text_dim}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {p.text_dim}; padding: 0 6px; }}
QSplitter::handle {{ background: {p.border}; }}

/* Design-system helpers */
QLabel#SectionTitle {{ color: {p.text_dim}; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; padding: 6px 0 2px 0; }}
QLabel#Hint {{ color: {p.text_faint}; }}
QLabel#Badge {{ background: {p.panel_alt}; border: 1px solid {p.border}; border-radius: 3px; padding: 1px 6px; color: {p.text_dim}; }}
QLabel#Warning {{ color: {p.warning}; }}
QLabel#Error {{ color: {p.danger}; }}
QLabel#Success {{ color: {p.success}; }}
QFrame#Separator {{ background: {p.border}; max-height: 1px; min-height: 1px; }}
QFrame#Card {{ background: {p.panel_alt}; border: 1px solid {p.border}; border-radius: {RADIUS + 2}px; }}
QWidget#WorkspaceBar {{ background: {p.window}; border-bottom: 1px solid {p.border}; }}
QToolButton#SectionHeader {{ border: none; border-radius: 0; background: {p.panel_alt}; color: {p.text_dim}; font-weight: 600; padding: 5px 6px; text-align: left; }}
QToolButton#SectionHeader:hover {{ color: {p.text}; }}
"""
