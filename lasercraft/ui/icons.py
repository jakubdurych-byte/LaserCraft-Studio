"""Built-in monochrome stroke icon set, tinted to the active theme.

Icons are tiny inline SVGs on a 24x24 grid (stroke-based, 1.6px), rendered through
QSvgRenderer so they stay crisp at any DPI. Use :func:`icon` everywhere for consistency.
Feature modules may add icons at import time with :func:`register_icon`.
"""

from __future__ import annotations

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from . import theme

# Each entry is the inner SVG markup. "C" is replaced by the tint color.
_ICONS: dict[str, str] = {
    # --- tools -----------------------------------------------------------
    "select": '<path d="M5 3l14 8-6 1.6L10 19z" fill="C" fill-opacity=".15"/>',
    "direct_select": '<path d="M5 3l14 8-6 1.6L10 19z"/><circle cx="17.5" cy="18.5" r="2" fill="C"/>',
    "hand": '<path d="M8 12V6.5a1.5 1.5 0 013 0V11m0-5.5V4.5a1.5 1.5 0 013 0V11m0-5a1.5 1.5 0 013 0v5m0-2.5a1.5 1.5 0 013 0V14a7 7 0 01-7 7h-1a7 7 0 01-5.5-2.7L4 15.5a1.6 1.6 0 012.4-2.1L8 15"/>',
    "zoom": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/>',
    "zoom_in": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21M8 10.5h5M10.5 8v5"/>',
    "zoom_out": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21M8 10.5h5"/>',
    "move": '<path d="M12 3v18M3 12h18M12 3l-3 3M12 3l3 3M12 21l-3-3M12 21l3-3M3 12l3-3M3 12l3 3M21 12l-3-3M21 12l-3 3"/>',
    "marquee_rect": '<rect x="4" y="5" width="16" height="14" rx="1" stroke-dasharray="3 2.4"/>',
    "marquee_ellipse": '<ellipse cx="12" cy="12" rx="8.5" ry="6.5" stroke-dasharray="3 2.4"/>',
    "lasso": '<path d="M7 17c-2.5-1.3-4-3.4-4-5.8C3 7.2 7 4 12 4s9 3.2 9 7.2-4 7.2-9 7.2c-1 0-2-.1-2.9-.4"/><circle cx="7.5" cy="18" r="1.6"/><path d="M7 19.5c0 1.2-.6 2-1.6 2.5"/>',
    "polygon_lasso": '<path d="M4 8l7-4 9 5-3 9-9 1z" stroke-dasharray="3 2.4"/>',
    "wand": '<path d="M4 20L15 9M13.5 7.5l3 3"/><path d="M18 3v3M16.5 4.5h3M20.5 9v2M19.5 10h2M9 3v2M8 4h2"/>',
    "object_select": '<rect x="3.5" y="3.5" width="17" height="17" rx="1.5" stroke-dasharray="3 2.4"/><path d="M8 16c1-3 2.4-6 4-6s3 3 4 6z" fill="C" fill-opacity=".2"/>',
    "brush": '<path d="M19.5 3.5l-9 9M9 13c-2 0-4 1.5-4 4 0 1.5-.7 2.6-2 3 4 .7 8-.5 8-4.5z"/><path d="M12 11.5l1.5 1.5"/>',
    "pencil": '<path d="M4 20l1-4L16.5 4.5a2.1 2.1 0 013 3L8 19z"/><path d="M14.5 6.5l3 3"/>',
    "eraser": '<path d="M8.5 20H20M4.6 15.4l9.9-9.9a2 2 0 012.8 0l2.2 2.2a2 2 0 010 2.8L11 19.1a3 3 0 01-2 .9H8.3a3 3 0 01-2.1-.9l-1.6-1.6a1.5 1.5 0 010-2.1z"/><path d="M9.5 10.5l5 5"/>',
    "crop": '<path d="M6 2v14a2 2 0 002 2h14M2 6h14a2 2 0 012 2v14"/>',
    "eyedropper": '<path d="M14.5 5.5l4 4M17 2.8a2.5 2.5 0 013.5 3.5L18 8.8l-2.8-2.8z"/><path d="M15.2 6L5 16.2V19h2.8L18 8.8"/>',
    "pen": '<path d="M12 19l7-7 2 2-7 7zM18 13l-1.5-7.5L3 2l3.5 13.5L14 17zM3 2l7.6 7.6"/><circle cx="11" cy="11" r="2"/>',
    "freehand": '<path d="M3 17c3-6 5-9 7-9s1 6 3 6 3-7 5-7 2 3 3 4"/>',
    "line": '<path d="M5 19L19 5"/><circle cx="5" cy="19" r="1.5" fill="C"/><circle cx="19" cy="5" r="1.5" fill="C"/>',
    "rect": '<rect x="4" y="5" width="16" height="14" rx="1"/>',
    "rounded_rect": '<rect x="4" y="5" width="16" height="14" rx="4.5"/>',
    "ellipse": '<ellipse cx="12" cy="12" rx="8.5" ry="7"/>',
    "polygon": '<path d="M12 3l8.5 6.2-3.2 10H6.7L3.5 9.2z"/>',
    "star": '<path d="M12 3l2.7 5.6 6.1.8-4.5 4.3 1.1 6.1L12 17l-5.4 2.8 1.1-6.1-4.5-4.3 6.1-.8z"/>',
    "text": '<path d="M5 6V4h14v2M12 4v16M9 20h6"/>',
    "node": '<path d="M4 18C8 6 16 6 20 18"/><rect x="10" y="7" width="4" height="4" fill="C"/><path d="M5 9h14" stroke-dasharray="2 2"/>',
    "node_add": '<path d="M4 18C8 6 16 6 20 18"/><rect x="10" y="7" width="4" height="4"/><path d="M18 3v5M15.5 5.5h5"/>',
    "node_delete": '<path d="M4 18C8 6 16 6 20 18"/><rect x="10" y="7" width="4" height="4"/><path d="M15.5 5.5h5"/>',
    "node_corner": '<path d="M4 18l8-12 8 12"/><rect x="10" y="4" width="4" height="4" fill="C"/>',
    "node_smooth": '<path d="M4 18C6 8 18 8 20 18M5 6h14"/><circle cx="12" cy="9.5" r="2" fill="C"/>',
    "path_join": '<path d="M3 17c3 0 5-2 6-5M21 17c-3 0-5-2-6-5"/><path d="M9 12h6"/><circle cx="12" cy="12" r="1.5" fill="C"/>',
    "path_split": '<path d="M3 17c3 0 5-2 6-5M21 17c-3 0-5-2-6-5"/><path d="M12 6v12" stroke-dasharray="2 2"/>',
    "fill": '<path d="M19 11l-8-8-8.5 8.5a2 2 0 000 2.8l5.2 5.2a2 2 0 002.8 0z"/><path d="M5 2l5 5M2 13h15M22 20a2 2 0 11-4 0c0-1.6 2-4 2-4s2 2.4 2 4z"/>',
    "gradient": '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 9h16M4 14h16" stroke-opacity=".5"/><path d="M8 4v16" stroke-opacity=".25"/>',
    "measure": '<path d="M3 17L17 3l4 4L7 21z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>',
    # --- file & edit -----------------------------------------------------
    "new": '<path d="M14 3H6a1 1 0 00-1 1v16a1 1 0 001 1h12a1 1 0 001-1V8z"/><path d="M14 3v5h5M12 11v6M9 14h6"/>',
    "open": '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v1H7l-4 9z"/><path d="M3 19l3-9h16l-3 9z"/>',
    "save": '<path d="M5 3h11l4 4v13a1 1 0 01-1 1H5a1 1 0 01-1-1V4a1 1 0 011-1z"/><path d="M8 3v5h7V3M8 21v-7h8v7"/>',
    "export": '<path d="M12 3v12M7 8l5-5 5 5M5 14v5a2 2 0 002 2h10a2 2 0 002-2v-5"/>',
    "import": '<path d="M12 15V3M7 10l5 5 5-5M5 14v5a2 2 0 002 2h10a2 2 0 002-2v-5"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 010 11H11"/>',
    "redo": '<path d="M15 14l5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 000 11H13"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V5.5A1.5 1.5 0 0014.5 4h-9A1.5 1.5 0 004 5.5v9A1.5 1.5 0 005.5 16H8"/>',
    "duplicate": '<rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V5.5A1.5 1.5 0 0014.5 4h-9A1.5 1.5 0 004 5.5v9A1.5 1.5 0 005.5 16H8M14 11v6M11 14h6"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13a1 1 0 001 1h8a1 1 0 001-1l1-13M10 11v6M14 11v6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
    "warning": '<path d="M12 3L2 20h20z"/><path d="M12 10v4.5M12 17v.5"/>',
    "error": '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    "play": '<path d="M7 4l13 8-13 8z"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1"/>',
    "refresh": '<path d="M20 11a8 8 0 10-2.3 5.7M20 4v7h-7"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M16 16l5 5"/>',
    "chevron_down": '<path d="M6 9l6 6 6-6"/>',
    "chevron_right": '<path d="M9 6l6 6-6 6"/>',
    "chevron_up": '<path d="M6 15l6-6 6 6"/>',
    "chevron_left": '<path d="M15 6l-6 6 6 6"/>',
    "more": '<circle cx="5" cy="12" r="1" fill="C"/><circle cx="12" cy="12" r="1" fill="C"/><circle cx="19" cy="12" r="1" fill="C"/>',
    "swap": '<path d="M7 4L3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7"/>',
    "link": '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
    "unlink": '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1M3 3l18 18"/>',
    "folder": '<path d="M3 6a2 2 0 012-2h4l2 2h8a2 2 0 012 2v10a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
    "file": '<path d="M14 3H6a1 1 0 00-1 1v16a1 1 0 001 1h12a1 1 0 001-1V8z"/><path d="M14 3v5h5"/>',
    # --- layers ---------------------------------------------------------
    "layers": '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 12.5l9 5 9-5M3 16.5l9 5 9-5"/>',
    "layer_raster": '<rect x="3.5" y="4.5" width="17" height="15" rx="1.5"/><circle cx="9" cy="10" r="1.7"/><path d="M4 18l5.5-5 4 3.5 2.5-2 4.5 4"/>',
    "layer_vector": '<path d="M5 18C7 9 17 9 19 18"/><rect x="3" y="16.5" width="4" height="4"/><rect x="17" y="16.5" width="4" height="4"/><path d="M12 7v4M9 5h6" /><circle cx="12" cy="5" r="1.5" fill="C"/>',
    "layer_group": '<path d="M3 6a2 2 0 012-2h4l2 2h8a2 2 0 012 2v10a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
    "eye": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "eye_off": '<path d="M3 3l18 18M10.6 5.1A10 10 0 0112 5c6.5 0 10 7 10 7a17 17 0 01-3 3.9M6.6 6.6C3.8 8.4 2 12 2 12s3.5 7 10 7a9.6 9.6 0 004.4-1.1M9.9 9.9a3 3 0 004.2 4.2"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="1.5"/><path d="M8 11V7a4 4 0 018 0v4"/>',
    "unlock": '<rect x="5" y="11" width="14" height="10" rx="1.5"/><path d="M8 11V7a4 4 0 017.8-1.2"/>',
    "group": '<rect x="3" y="3" width="18" height="18" rx="2" stroke-dasharray="3 2"/><rect x="7" y="7" width="6" height="6"/><rect x="11" y="11" width="6" height="6"/>',
    "ungroup": '<rect x="4" y="4" width="7" height="7"/><rect x="13" y="13" width="7" height="7"/>',
    "mask": '<rect x="3.5" y="4.5" width="17" height="15" rx="1.5"/><circle cx="12" cy="12" r="4.5" fill="C" fill-opacity=".35"/>',
    "merge_down": '<path d="M12 4v10M8 10l4 4 4-4M4 19h16"/>',
    "arrange_up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "arrange_down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "arrange_top": '<path d="M12 21V8M6 14l6-6 6 6M5 3h14"/>',
    "arrange_bottom": '<path d="M12 3v13M6 10l6 6 6-6M5 21h14"/>',
    # --- transform & align ------------------------------------------------
    "flip_h": '<path d="M12 3v18" stroke-dasharray="2 2"/><path d="M9 6L3 18h6zM15 6l6 12h-6z"/>',
    "flip_v": '<path d="M3 12h18" stroke-dasharray="2 2"/><path d="M6 9L18 3v6zM6 15l12 6v-6z"/>',
    "rotate_cw": '<path d="M20 12a8 8 0 11-2.3-5.7M20 4v5h-5"/>',
    "rotate_ccw": '<path d="M4 12a8 8 0 102.3-5.7M4 4v5h5"/>',
    "align_left": '<path d="M4 3v18"/><rect x="7" y="6" width="12" height="4" rx="1"/><rect x="7" y="14" width="7" height="4" rx="1"/>',
    "align_hcenter": '<path d="M12 3v18"/><rect x="5" y="6" width="14" height="4" rx="1"/><rect x="8" y="14" width="8" height="4" rx="1"/>',
    "align_right": '<path d="M20 3v18"/><rect x="5" y="6" width="12" height="4" rx="1"/><rect x="10" y="14" width="7" height="4" rx="1"/>',
    "align_top": '<path d="M3 4h18"/><rect x="6" y="7" width="4" height="12" rx="1"/><rect x="14" y="7" width="4" height="7" rx="1"/>',
    "align_vcenter": '<path d="M3 12h18"/><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="8" width="4" height="8" rx="1"/>',
    "align_bottom": '<path d="M3 20h18"/><rect x="6" y="5" width="4" height="12" rx="1"/><rect x="14" y="10" width="4" height="7" rx="1"/>',
    "distribute_h": '<path d="M4 3v18M20 3v18"/><rect x="9" y="7" width="6" height="10" rx="1"/>',
    "distribute_v": '<path d="M3 4h18M3 20h18"/><rect x="7" y="9" width="10" height="6" rx="1"/>',
    "transform": '<rect x="5" y="5" width="14" height="14"/><rect x="3" y="3" width="4" height="4" fill="C"/><rect x="17" y="3" width="4" height="4" fill="C"/><rect x="3" y="17" width="4" height="4" fill="C"/><rect x="17" y="17" width="4" height="4" fill="C"/>',
    "resize": '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    "canvas_size": '<rect x="6" y="6" width="12" height="12" rx="1"/><path d="M3 3l3 3M21 3l-3 3M3 21l3-3M21 21l-3-3"/>',
    "straighten": '<path d="M3 17h18" /><path d="M5 13l14-4" stroke-dasharray="2 2"/><path d="M8 20a6 6 0 01-1-6"/>',
    "perspective": '<path d="M6 4h12l3 16H3z"/><path d="M12 4v16M4.5 12h15" stroke-opacity=".5"/>',
    # --- view -------------------------------------------------------------
    "grid": '<path d="M3 9h18M3 15h18M9 3v18M15 3v18"/><rect x="3" y="3" width="18" height="18" rx="1.5"/>',
    "pixel_grid": '<rect x="3" y="3" width="18" height="18"/><path d="M7.5 3v18M12 3v18M16.5 3v18M3 7.5h18M3 12h18M3 16.5h18" stroke-opacity=".6"/>',
    "ruler": '<rect x="2.5" y="7" width="19" height="10" rx="1"/><path d="M6 7v3M9.5 7v4M13 7v3M16.5 7v4"/>',
    "guides": '<path d="M3 8h18M16 3v18" stroke-dasharray="3 2"/><rect x="5" y="11" width="8" height="8" rx="1"/>',
    "magnet": '<path d="M6 3v8a6 6 0 0012 0V3M6 7h4M14 7h4"/><path d="M10 3v8a2 2 0 004 0V3"/>',
    "fit": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/><rect x="8" y="8" width="8" height="8" rx="1"/>',
    "actual_size": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/><path d="M10 9.5l2-1.5v8"/>',
    "compare": '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M12 2v20"/><path d="M3 4l9 8" stroke-opacity=".4"/>',
    "checker": '<rect x="3" y="3" width="18" height="18" rx="1.5"/><path d="M3 9h6V3M9 15h6V9h6M3 15h6v6M15 21v-6h6" fill="C" fill-opacity=".25"/>',
    "theme": '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 000 18z" fill="C"/>',
    "fullscreen": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    # --- workspaces & features ---------------------------------------------
    "ws_design": '<path d="M12 19l7-7 2 2-7 7zM18 13l-1.5-7.5L3 2l3.5 13.5L14 17zM3 2l7.6 7.6"/><circle cx="11" cy="11" r="2"/>',
    "ws_cutout": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M8.1 8.1L20 20M8.1 15.9L20 4"/>',
    "ws_trace": '<path d="M3 20C6 4 18 4 21 20" stroke-dasharray="3 2.2"/><path d="M3 20C6 10 18 10 21 20"/><circle cx="12" cy="12.5" r="1.6" fill="C"/>',
    "ws_laser": '<path d="M12 2v7"/><path d="M8 5l4 4 4-4"/><path d="M4 21h16M7 21l5-9 5 9"/><circle cx="12" cy="12" r="1.5" fill="C"/>',
    "ws_batch": '<rect x="3" y="3" width="13" height="13" rx="1.5"/><path d="M8 21h11a2 2 0 002-2V8"/><path d="M7 8l2 2 4-4"/>',
    "ws_enhance": '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/>',
    "sparkle": '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/>',
    "adjust": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    "filter": '<path d="M3 4h18l-7 9v6l-4 2v-8z"/>',
    "image": '<rect x="3.5" y="4.5" width="17" height="15" rx="1.5"/><circle cx="9" cy="10" r="1.7"/><path d="M4 18l5.5-5 4 3.5 2.5-2 4.5 4"/>',
    "vector": '<path d="M5 18C7 9 17 9 19 18"/><rect x="3" y="16.5" width="4" height="4"/><rect x="17" y="16.5" width="4" height="4"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="1.5"/><rect x="9.5" y="9.5" width="5" height="5"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    "cloud": '<path d="M7 18a5 5 0 01-.9-9.9A6 6 0 0117.7 9 4.5 4.5 0 0117.5 18z"/>',
    "download": '<path d="M12 3v12M7 10l5 5 5-5M4 20h16"/>',
    "palette": '<path d="M12 3a9 9 0 100 18c1.1 0 2-.9 2-2 0-.5-.2-1-.5-1.3-.3-.4-.5-.8-.5-1.3 0-1.1.9-2 2-2h2.3A4.7 4.7 0 0022 9.7C22 5.9 17.5 3 12 3z"/><circle cx="7.5" cy="11" r="1.2" fill="C"/><circle cx="10.5" cy="7" r="1.2" fill="C"/><circle cx="15.5" cy="7.5" r="1.2" fill="C"/>',
    "brightness": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "contrast": '<circle cx="12" cy="12" r="9"/><path d="M12 3v18a9 9 0 000-18z" fill="C"/>',
    "curves": '<rect x="3" y="3" width="18" height="18" rx="1.5"/><path d="M4 20C10 20 9 4 20 4"/>',
    "levels": '<path d="M3 20h18"/><path d="M4 20l3-6 3 3 3-9 3 5 4-3v10z" fill="C" fill-opacity=".2"/>',
    "blur": '<path d="M12 3s7 7 7 12a7 7 0 01-14 0c0-5 7-12 7-12z"/>',
    "sharpen": '<path d="M12 3l9 18H3z"/>',
    "noise": '<circle cx="6" cy="6" r="1" fill="C"/><circle cx="12" cy="8" r="1" fill="C"/><circle cx="18" cy="5" r="1" fill="C"/><circle cx="8" cy="13" r="1" fill="C"/><circle cx="15" cy="14" r="1" fill="C"/><circle cx="5" cy="19" r="1" fill="C"/><circle cx="11" cy="18" r="1" fill="C"/><circle cx="19" cy="18" r="1" fill="C"/>',
    "invert": '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 010 18z" fill="C"/>',
    "scissors": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M8.1 8.1L20 20M8.1 15.9L20 4"/>',
    "subject": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-8 8-8s8 3.6 8 8"/>',
    "selection_invert": '<rect x="3" y="3" width="18" height="18" rx="1.5" stroke-dasharray="3 2"/><circle cx="12" cy="12" r="5" fill="C" fill-opacity=".35"/>',
    "selection_expand": '<rect x="7" y="7" width="10" height="10" stroke-dasharray="2 2"/><path d="M3 7V3h4M21 7V3h-4M3 17v4h4M21 17v4h-4"/>',
    "selection_contract": '<rect x="3" y="3" width="18" height="18" stroke-dasharray="2 2"/><path d="M8 11V8h3M16 11V8h-3M8 13v3h3M16 13v3h-3"/>',
    "feather": '<path d="M20.2 3.8a6 6 0 00-8.5 0L5 10.5V19h8.5l6.7-6.7a6 6 0 000-8.5zM16 8L2 22M17.5 15H9"/>',
    "deselect": '<rect x="3" y="3" width="18" height="18" rx="1.5" stroke-dasharray="3 2"/><path d="M8 8l8 8M16 8l-8 8"/>',
    "select_all": '<rect x="3" y="3" width="18" height="18" rx="1.5" stroke-dasharray="3 2"/><rect x="7" y="7" width="10" height="10" fill="C" fill-opacity=".3"/>',
    "path_cleanup": '<path d="M3 18c3-7 5 2 8-4s5 1 10-6"/><path d="M15 21l6-6" /><path d="M14 16l5 5" />',
    "optimize": '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    "power": '<path d="M12 3v9M6.3 6.3a8 8 0 1011.4 0"/>',
}

_cache: dict[tuple[str, str, int], QPixmap] = {}


def register_icon(name: str, inner_svg: str) -> None:
    """Add/override an icon (24x24 grid, use 'C' as the color placeholder)."""
    _ICONS[name] = inner_svg


def has_icon(name: str) -> bool:
    return name in _ICONS


def svg_markup(name: str, color: str) -> str:
    inner = _ICONS.get(name, _ICONS["file"]).replace('"C"', f'"{color}"')
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{inner}</svg>'
    )


def pixmap(name: str, size: int = 18, color: str | None = None) -> QPixmap:
    color = color or theme.current().text
    key = (name, color, size)
    pm = _cache.get(key)
    if pm is None:
        renderer = QSvgRenderer(QByteArray(svg_markup(name, color).encode()))
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        renderer.render(p, QRectF(0, 0, size, size))
        p.end()
        _cache[key] = pm
    return pm


class _ThemedIconEngine(QIconEngine):
    """Icon engine that renders with the *current* theme colors at paint time."""

    def __init__(self, name: str, color: str | None = None) -> None:
        super().__init__()
        self.name = name
        self.color = color

    def paint(self, painter: QPainter, rect, mode, state) -> None:  # noqa: N802 (Qt API)
        pal = theme.current()
        if self.color:
            color = self.color
        elif mode == QIcon.Mode.Disabled:
            color = pal.text_faint
        elif mode == QIcon.Mode.Selected or state == QIcon.State.On:
            color = pal.text
        else:
            color = pal.text_dim if mode != QIcon.Mode.Active else pal.text
        renderer = QSvgRenderer(QByteArray(svg_markup(self.name, color).encode()))
        renderer.render(painter, QRectF(rect))

    def pixmap(self, size: QSize, mode, state) -> QPixmap:  # noqa: N802
        pm = QPixmap(size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        self.paint(p, pm.rect(), mode, state)
        p.end()
        return pm

    def clone(self) -> "QIconEngine":
        return _ThemedIconEngine(self.name, self.color)


def icon(name: str, color: str | None = None) -> QIcon:
    """Theme-aware icon. Pass ``color`` to force a fixed tint (e.g. accent)."""
    return QIcon(_ThemedIconEngine(name, color))


def clear_cache() -> None:
    _cache.clear()
