"""Complete Studio Shortcut Registrations across all 15 Categories & 8 Creative Suite Workspaces."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

import numpy as np

from lasercraft.core.document import RasterLayer, VectorLayer
from lasercraft.ui.shortcuts import ShortcutManager
from lasercraft.ui.workspaces import WORKSPACE_MODES

if TYPE_CHECKING:
    from lasercraft.ui.main_window import LaserCraftWindow


def _cycle_tools(win: "LaserCraftWindow", tool_ids: list[str]) -> None:
    """Select first tool in group, or cycle to next tool when already active in the group."""
    valid = [t for t in tool_ids if t in win._tools]
    if not valid:
        return
    cur = win.canvas._tool.id if win.canvas._tool else ""
    if cur in valid and len(valid) > 1:
        nxt = valid[(valid.index(cur) + 1) % len(valid)]
    else:
        nxt = valid[0]
    win.select_tool(nxt)
    if len(valid) > 1:
        info = win._tool_catalog.get(nxt, {})
        win.canvas.show_hud_feedback("Tool", info.get("name", nxt), info.get("icon", "select"))


def _adjust_brush_size(win: "LaserCraftWindow", delta_sign: int) -> None:
    tool = win.canvas._tool
    if tool is None or not hasattr(tool, "size"):
        tool = win._tools.get("brush")
    if tool is None or not hasattr(tool, "size"):
        return
    cur = int(getattr(tool, "size", 24))
    step = max(2, int(round(cur * 0.14))) if cur >= 20 else 2
    nxt = max(1, min(300, cur + delta_sign * step))
    tool.size = nxt
    win.properties_panel.refresh()
    win.canvas.show_hud_feedback("Brush Size", f"{nxt} px", getattr(tool, "icon_name", "brush"))


def _adjust_brush_hardness(win: "LaserCraftWindow", delta: float) -> None:
    tool = win.canvas._tool
    if tool is None or not (hasattr(tool, "hardness") or hasattr(tool, "opacity")):
        tool = win._tools.get("brush")
    if tool is None:
        return
    if hasattr(tool, "hardness"):
        cur = float(getattr(tool, "hardness", 0.8))
        nxt = max(0.05, min(1.0, round(cur + delta, 2)))
        tool.hardness = nxt
        win.properties_panel.refresh()
        win.canvas.show_hud_feedback("Hardness", f"{int(round(nxt * 100))}%", "brush")
    elif hasattr(tool, "opacity"):
        cur = float(getattr(tool, "opacity", 1.0))
        nxt = max(0.05, min(1.0, round(cur + delta, 2)))
        tool.opacity = nxt
        win.properties_panel.refresh()
        win.canvas.show_hud_feedback("Brush Opacity", f"{int(round(nxt * 100))}%", "brush")


def _adjust_sel_tolerance(win: "LaserCraftWindow", delta: int) -> None:
    updated = None
    for tid in ("select_wand", "select_color"):
        t = win._tools.get(tid)
        if t is not None and hasattr(t, "tolerance"):
            nxt = max(0, min(255, int(t.tolerance) + delta))
            t.tolerance = nxt
            updated = nxt
    if updated is not None:
        win.properties_panel.refresh()
        win.canvas.show_hud_feedback("Selection Tolerance", str(updated), "wand")


def _adjust_z_order(win: "LaserCraftWindow", mode: str) -> None:
    ctrl = win.active_controller
    sel_ids = set(win.canvas.selected_shape_ids)
    if not ctrl or not sel_ids:
        return
    label_map = {
        "fwd": "Bring Forward",
        "back": "Send Backward",
        "front": "Bring to Front",
        "bottom": "Send to Back",
    }
    changed = False
    with ctrl.edit(label_map.get(mode, "Arrange")):
        for lyr in ctrl.doc.all_layers():
            if not isinstance(lyr, VectorLayer) or ctrl.doc.is_effectively_locked(lyr):
                continue
            shapes = list(lyr.shapes)
            if not any(s.id in sel_ids for s in shapes):
                continue
            if mode == "front":
                rest = [s for s in shapes if s.id not in sel_ids]
                picked = [s for s in shapes if s.id in sel_ids]
                new_order = rest + picked
            elif mode == "bottom":
                rest = [s for s in shapes if s.id not in sel_ids]
                picked = [s for s in shapes if s.id in sel_ids]
                new_order = picked + rest
            elif mode == "fwd":
                new_order = list(shapes)
                for i in range(len(new_order) - 2, -1, -1):
                    if new_order[i].id in sel_ids and new_order[i + 1].id not in sel_ids:
                        new_order[i], new_order[i + 1] = new_order[i + 1], new_order[i]
            else:  # back
                new_order = list(shapes)
                for i in range(1, len(new_order)):
                    if new_order[i].id in sel_ids and new_order[i - 1].id not in sel_ids:
                        new_order[i], new_order[i - 1] = new_order[i - 1], new_order[i]
            if new_order != shapes:
                lyr.shapes = new_order
                changed = True
    if changed:
        win.canvas.show_hud_feedback("Arrange", label_map.get(mode, ""), "arrange_up")


def _reset_selected_transform(win: "LaserCraftWindow") -> None:
    ctrl = win.active_controller
    if not ctrl:
        return
    shapes = win.canvas.selected_shapes()
    if shapes:
        with ctrl.edit("Reset Shape Transform"):
            for s in shapes:
                if hasattr(s, "rotation"):
                    s.rotation = 0.0
        win.properties_panel.refresh()
        win.canvas.show_hud_feedback("Transform", "Reset 0°", "reset")
    else:
        win.canvas.reset_view_rotation()
        win.canvas.show_hud_feedback("Canvas View", "0°", "rotate_view")


def _clipboard_copy(win: "LaserCraftWindow", *, cut: bool = False) -> None:
    ctrl = win.active_controller
    if not ctrl:
        return
    shapes = win.canvas.selected_shapes()
    if shapes:
        win._clipboard_shapes = [copy.deepcopy(s) for s in shapes]
        win._clipboard_raster = None
        if cut:
            want = set(win.canvas.selected_shape_ids)
            with ctrl.edit("Cut Selected Shapes"):
                for lyr in ctrl.doc.all_layers():
                    if isinstance(lyr, VectorLayer) and not ctrl.doc.is_effectively_locked(lyr):
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want]
            win.canvas.set_selected_shapes([])
            win.canvas.show_hud_feedback("Cut", f"{len(shapes)} object(s)", "scissors")
        else:
            win.canvas.show_hud_feedback("Copied", f"{len(shapes)} object(s)", "copy")
        return

    lyr = ctrl.doc.active_raster()
    if lyr is not None:
        arr = lyr.rendered().copy()
        sel = ctrl.doc.selection
        if sel is not None and sel.shape == (ctrl.doc.height, ctrl.doc.width):
            # Extract masked copy inside layer bounds
            mask_local = np.zeros((arr.shape[0], arr.shape[1]), dtype=np.uint8)
            x0 = max(0, lyr.x)
            y0 = max(0, lyr.y)
            x1 = min(ctrl.doc.width, lyr.x + arr.shape[1])
            y1 = min(ctrl.doc.height, lyr.y + arr.shape[0])
            if x1 > x0 and y1 > y0:
                mask_local[y0 - lyr.y : y1 - lyr.y, x0 - lyr.x : x1 - lyr.x] = sel[y0:y1, x0:x1]
                arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * (mask_local.astype(np.float32) / 255.0)).astype(np.uint8)
                if cut and not ctrl.doc.is_effectively_locked(lyr):
                    with ctrl.edit("Cut Raster Selection"):
                        rem = lyr.image.copy()
                        inv = 1.0 - (mask_local.astype(np.float32) / 255.0)
                        rem[:, :, 3] = (rem[:, :, 3].astype(np.float32) * inv).astype(np.uint8)
                        lyr.image = rem
        win._clipboard_raster = (arr, int(lyr.x), int(lyr.y), lyr.name)
        win._clipboard_shapes = []
        win.canvas.show_hud_feedback("Cut" if cut else "Copied", lyr.name, "copy")


def _clipboard_paste(win: "LaserCraftWindow") -> None:
    ctrl = win.active_controller
    if not ctrl:
        return
    if getattr(win, "_clipboard_shapes", None):
        from lasercraft.vector.model import translate_shape

        pasted_ids: list[str] = []
        with ctrl.edit("Paste Shapes"):
            target = ctrl.doc.active_vector()
            if target is None:
                target = VectorLayer(name="Pasted Vector")
                ctrl.doc.add_layer(target)
            for src in win._clipboard_shapes:
                clone = src.clone(fresh_id=True)
                translate_shape(clone, 18.0, 18.0)
                target.shapes.append(clone)
                pasted_ids.append(clone.id)
        win.canvas.set_selected_shapes(pasted_ids)
        win.canvas.show_hud_feedback("Pasted", f"{len(pasted_ids)} object(s)", "copy")
        return
    if getattr(win, "_clipboard_raster", None):
        arr, lx, ly, name = win._clipboard_raster
        with ctrl.edit("Paste Raster Layer"):
            nl = RasterLayer(name=f"{name} Copy", image=arr.copy(), x=lx + 14, y=ly + 14)
            ctrl.doc.add_layer(nl)
        win.canvas.show_hud_feedback("Pasted", nl.name, "layer_raster")


def _duplicate_selection_or_layer(win: "LaserCraftWindow") -> None:
    if win.canvas.selected_shape_ids:
        win.properties_panel._duplicate_shapes()
        win.canvas.show_hud_feedback("Duplicated", f"{len(win.canvas.selected_shape_ids)} object(s)", "duplicate")
    else:
        win.layers_panel._duplicate()
        win.canvas.show_hud_feedback("Duplicated", "Active Layer", "duplicate")


def _cycle_trace_mode(win: "LaserCraftWindow") -> None:
    cmb = win.trace_panel.cmb_mode
    if cmb.count() <= 0:
        return
    nxt = (cmb.currentIndex() + 1) % cmb.count()
    cmb.setCurrentIndex(nxt)
    win.canvas.show_hud_feedback("Trace Mode", cmb.currentText(), "ws_trace")


def _adjust_trace_threshold(win: "LaserCraftWindow", delta: int) -> None:
    sl = win.trace_panel.sl_thresh
    nxt = max(1, min(254, sl.int_value() + delta))
    sl.setValue(nxt)
    win.canvas.show_hud_feedback("Trace Threshold", str(nxt), "ws_trace")


def _adjust_trace_smoothing(win: "LaserCraftWindow", delta: float) -> None:
    sl = win.trace_panel.sl_smooth
    nxt = max(0.0, min(1.34, round(float(sl.value()) + delta, 2)))
    sl.setValue(nxt)
    win.canvas.show_hud_feedback("Trace Smoothing", f"{nxt:.2f}", "ws_trace")


def _toggle_trace_source_result(win: "LaserCraftWindow") -> None:
    if win.canvas._overlay_qimg is not None:
        win._saved_trace_overlay = win.canvas._overlay_qimg
        win.canvas.set_overlay_image(None)
        win.canvas.show_hud_feedback("Trace View", "Source Image", "eye")
    elif getattr(win, "_saved_trace_overlay", None) is not None:
        win.canvas.set_overlay_image(win._saved_trace_overlay, opacity=0.92)
        win.canvas.show_hud_feedback("Trace View", "Traced Result", "ws_trace")
    else:
        win.trace_panel._preview_trace()


def _adjust_photo_exposure(win: "LaserCraftWindow", delta: float) -> None:
    sl = win.photo_panel.sl_exp
    nxt = max(-3.0, min(3.0, round(float(sl.value()) + delta, 2)))
    sl.setValue(nxt)
    win.photo_panel._commit()
    win.canvas.show_hud_feedback("Exposure", f"{nxt:+.2f} EV", "brightness")


def _laser_toggle_op_vis(win: "LaserCraftWindow") -> None:
    ops = win.laser_panel.ops_widget
    if ops.op_list.count() > 0:
        if ops.op_list.currentRow() < 0:
            ops.op_list.setCurrentRow(0)
        ops.chk_enabled.setChecked(not ops.chk_enabled.isChecked())
        state = "ON" if ops.chk_enabled.isChecked() else "OFF"
        win.canvas.show_hud_feedback("Laser Operation", f"Output {state}", "ws_laser")


def _laser_move_op(win: "LaserCraftWindow", delta: int) -> None:
    ops = win.laser_panel.ops_widget
    row = ops.op_list.currentRow()
    if row < 0 and ops.op_list.count() > 0:
        row = 0
    nxt = max(0, min(ops.op_list.count() - 1, row + delta))
    if ops.op_list.count() > 0:
        ops.op_list.setCurrentRow(nxt)


def _timeline_play_pause(win: "LaserCraftWindow") -> None:
    if win._active_mode == "motion":
        win.motion_workspace.toggle_play()
    elif win._active_mode == "video":
        win.video_workspace.toggle_play()


def _timeline_stop(win: "LaserCraftWindow") -> None:
    if win._active_mode == "motion":
        win.motion_workspace.stop_play()
    elif win._active_mode == "video":
        win.video_workspace.stop_play()


def _timeline_step(win: "LaserCraftWindow", frames: int) -> None:
    if win._active_mode == "motion":
        mw = win.motion_workspace
        dt = frames / max(1.0, float(mw.comp.fps))
        mw.set_time(mw._time + dt)
    elif win._active_mode == "video":
        vw = win.video_workspace
        dt = frames / max(1.0, float(vw.project.fps))
        vw.set_time(vw._time + dt)


def _timeline_jump(win: "LaserCraftWindow", to_end: bool) -> None:
    if win._active_mode == "motion":
        mw = win.motion_workspace
        mw.set_time(mw.comp.duration if to_end else 0.0)
    elif win._active_mode == "video":
        vw = win.video_workspace
        vw.set_time(vw.project.total_duration() if to_end else 0.0)


def _timeline_zoom(win: "LaserCraftWindow", factor: float) -> None:
    if win._active_mode == "video":
        tl = win.video_workspace.timeline
        tl.set_zoom(tl._px_per_sec * factor)


def _timeline_fit(win: "LaserCraftWindow") -> None:
    if win._active_mode == "video":
        vw = win.video_workspace
        dur = max(1.0, vw.project.total_duration())
        avail = max(320.0, float(vw.timeline.width() - vw.timeline.GUTTER_W - 30))
        vw.timeline.set_zoom(avail / dur)


def _video_trim_selected(win: "LaserCraftWindow", delta_s: float) -> None:
    vw = win.video_workspace
    clip = vw.project.find_clip(vw._selected_clip_id)
    if clip is not None:
        vw.project.trim_clip(clip.id, new_duration=max(0.2, clip.duration + delta_s))
        vw._persist()
        vw.refresh_all()


def _toggle_active_layer_vis(win: "LaserCraftWindow") -> None:
    ctrl = win.active_controller
    if not ctrl or ctrl.doc.active_layer is None:
        return
    lyr = ctrl.doc.active_layer
    with ctrl.edit("Toggle Layer Visibility"):
        lyr.visible = not lyr.visible
    win.canvas.show_hud_feedback(lyr.name, "Visible" if lyr.visible else "Hidden", "eye" if lyr.visible else "eye_off")


def register_studio_shortcuts(win: "LaserCraftWindow", mgr: ShortcutManager) -> None:
    """Register every studio command cleanly into the centralized ShortcutManager (zero conflicts!)."""
    reg = mgr.register

    # ==================== 1. Application & Workspace Navigation ====================
    reg(
        "app.command_palette", "Command Search", "Application",
        ("Ctrl+Shift+P", "Ctrl+K"), win.open_command_palette,
        contexts=("global",), icon="search", allow_in_text_input=True,
        description="Search and run any command, tool, workspace, or theme instantly.",
        keywords="palette search find run quick action",
    )
    reg(
        "app.shortcuts", "Keyboard Shortcuts...", "Application",
        "Ctrl+Alt+K", win.open_shortcut_manager,
        contexts=("global",), icon="keyboard",
        description="Customize keyboard shortcuts, resolve conflicts, and import/export profiles.",
        keywords="hotkeys bindings keys customize",
    )
    reg(
        "app.preferences", "Preferences...", "Application",
        "Ctrl+,", win.preferences_dialog,
        contexts=("global",), icon="settings",
        description="Open LaserCraft Studio preferences and defaults.",
        keywords="settings options config",
    )
    reg(
        "app.theme_studio", "Theme Studio...", "Application",
        "Ctrl+Shift+T", win.open_theme_studio,
        contexts=("global",), icon="palette",
        description="Customize colors, visual atmosphere, presets, and theme mixing.",
        keywords="appearance dark light colors theme",
    )
    reg(
        "app.home", "Studio Home Hub", "Application",
        "Ctrl+Shift+H", lambda: win.switch_workspace("home"),
        contexts=("global",), icon="home",
        description="Return to the Studio Home Hub.",
    )
    reg(
        "app.toggle_inspector", "Toggle Side Panel", "Application",
        "Ctrl+\\", win._toggle_inspector_visible,
        contexts=("global",), icon="panel_right",
        description="Show or hide the right contextual inspector panel.",
        keywords="inspector sidebar panels",
    )
    reg(
        "app.mode_prev", "Return to Previous Workspace", "Application",
        "Alt+Left", win.return_to_previous_mode,
        contexts=("global",), icon="chevron_left",
        description="Jump quickly back to the previous creative workspace.",
    )
    for mode in WORKSPACE_MODES:
        reg(
            f"app.mode_{mode.id}", f"Switch to {mode.label} Workspace", "Application",
            mode.shortcut, lambda m=mode.id: win.switch_workspace(m),
            contexts=("global",), icon=mode.icon,
            description=mode.description,
            keywords=f"workspace mode {mode.id} {mode.tagline}",
        )

    # ==================== 2. File ====================
    reg("file.new", "New Document...", "File", "Ctrl+N", win.new_document_dialog, icon="new", description="Create a new layered studio document.")
    reg("file.open", "Open File...", "File", "Ctrl+O", win.open_file_dialog, icon="open", description="Open an image, SVG, DXF, RAW, or project file.")
    reg("file.open_project", "Open Project (.lcproj)...", "File", "Ctrl+Shift+O", win.open_project_dialog, icon="folder", description="Open a saved LaserCraft .lcproj project.")
    reg("file.import_layer", "Import Image as Layer...", "File", "Ctrl+Shift+I", win.import_image_as_layer, icon="import", description="Place an external image, SVG, or DXF as a new layer.")
    reg("file.save", "Save Project", "File", "Ctrl+S", win.save_current_project, icon="save", allow_in_text_input=True, description="Save the active project (.lcproj).")
    reg("file.save_as", "Save Project As...", "File", "Ctrl+Shift+S", win.save_project_as, icon="save", description="Save the active project to a new location.")
    reg("file.export", "Export / Convert...", "File", "Ctrl+E", win.export_dialog, icon="export", description="Export artwork as PNG, JPG, SVG, PDF, DXF, EPS, or WebP.", keywords="png jpg svg pdf dxf")
    reg("file.close", "Close Document Tab", "File", "Ctrl+W", lambda: win.close_document(win._active_idx), icon="close", description="Close the currently active document tab.")
    reg("file.quit", "Quit LaserCraft Studio", "File", "Ctrl+Q", win.close, icon="close", description="Exit LaserCraft Studio safely.")

    # ==================== 3. Edit ====================
    reg("edit.undo", "Undo", "Edit", "Ctrl+Z", lambda: win.active_controller.undo() if win.active_controller else None, icon="undo", description="Undo the previous edit step.")
    reg("edit.redo", "Redo", "Edit", ("Ctrl+Shift+Z", "Ctrl+Y"), lambda: win.active_controller.redo() if win.active_controller else None, icon="redo", description="Redo the last undone edit step.")
    reg("edit.cut", "Cut", "Edit", "Ctrl+X", lambda: _clipboard_copy(win, cut=True), contexts=("canvas",), icon="scissors", description="Cut selected shapes or raster selection to clipboard.")
    reg("edit.copy", "Copy", "Edit", "Ctrl+C", lambda: _clipboard_copy(win, cut=False), contexts=("canvas",), icon="copy", description="Copy selected shapes or active raster region.")
    reg("edit.paste", "Paste", "Edit", "Ctrl+V", lambda: _clipboard_paste(win), contexts=("canvas",), icon="copy", description="Paste shapes or raster layer from clipboard.")
    reg("edit.duplicate", "Duplicate", "Edit", "Ctrl+D", lambda: _duplicate_selection_or_layer(win), contexts=("canvas",), icon="duplicate", description="Duplicate selected vector objects or the active layer.")
    reg("edit.delete", "Delete Selected", "Edit", "Delete", lambda: win._on_canvas_quick_action("delete") if win.canvas.selected_shape_ids else win._deselect(), contexts=("canvas",), icon="trash", description="Delete selected objects or clear selection.")

    # ==================== 4. Selection ====================
    reg("sel.all", "Select All", "Selection", "Ctrl+A", win._select_all, contexts=("canvas",), icon="select_all", description="Select the entire canvas.")
    reg("sel.deselect", "Deselect", "Selection", "Ctrl+Shift+A", win._deselect, contexts=("canvas",), icon="deselect", description="Clear active pixel and object selections.")
    reg("sel.invert", "Invert Selection", "Selection", "Ctrl+Shift+V", lambda: win.cutout_panel._mod_sel("invert"), contexts=("canvas",), icon="selection_invert", description="Invert the active raster selection mask.")
    reg("sel.tolerance_up", "Increase Selection Tolerance", "Selection", "Alt+=", lambda: _adjust_sel_tolerance(win, 5), contexts=("canvas",), icon="wand", description="Increase Magic Wand & Color Range tolerance by +5.")
    reg("sel.tolerance_down", "Decrease Selection Tolerance", "Selection", "Alt+-", lambda: _adjust_sel_tolerance(win, -5), contexts=("canvas",), icon="wand", description="Decrease Magic Wand & Color Range tolerance by -5.")

    # ==================== 5. Canvas Navigation & View ====================
    reg("canvas.zoom_in", "Zoom In", "Canvas", "Ctrl+=", lambda: (win._zoom_step(1.25), win.canvas.show_hud_feedback("Zoom", f"{int(round(win.canvas._target_zoom * 100))}%", "zoom_in")), contexts=("canvas",), icon="zoom_in", description="Zoom smoothly into the canvas.")
    reg("canvas.zoom_out", "Zoom Out", "Canvas", "Ctrl+-", lambda: (win._zoom_step(1.0 / 1.25), win.canvas.show_hud_feedback("Zoom", f"{int(round(win.canvas._target_zoom * 100))}%", "zoom_out")), contexts=("canvas",), icon="zoom_out", description="Zoom smoothly out from the canvas.")
    reg("canvas.fit", "Fit Canvas to Screen", "Canvas", "Ctrl+0", lambda: (win.canvas.fit_to_screen(animate=True), win.canvas.show_hud_feedback("Zoom", "Fit", "fit")), contexts=("canvas",), icon="fit", description="Fit the entire artboard comfortably into view.")
    reg("canvas.actual_size", "Actual Size (100%)", "Canvas", "Ctrl+1", lambda: (win.canvas.set_zoom(1.0, animate=True), win.canvas.show_hud_feedback("Zoom", "100%", "actual_size")), contexts=("canvas",), icon="actual_size", description="Set canvas zoom to exact 100% pixel scale.")
    reg("canvas.fit_selection", "Zoom to Selection", "Canvas", "Ctrl+2", win.canvas.fit_selection, contexts=("canvas",), icon="fit", description="Frame the current selection cleanly in the viewport.")
    reg("canvas.rotate_cw", "Rotate Canvas View +15°", "Canvas", "Alt+]", lambda: (win.canvas.set_view_rotation(win.canvas.view_rotation + 15.0), win.canvas.show_hud_feedback("View Angle", f"{win.canvas.view_rotation:+.0f}°", "rotate_view")), contexts=("canvas",), icon="rotate_view", description="Rotate viewport preview angle clockwise by 15°.")
    reg("canvas.rotate_ccw", "Rotate Canvas View -15°", "Canvas", "Alt+[", lambda: (win.canvas.set_view_rotation(win.canvas.view_rotation - 15.0), win.canvas.show_hud_feedback("View Angle", f"{win.canvas.view_rotation:+.0f}°", "rotate_view")), contexts=("canvas",), icon="rotate_view", description="Rotate viewport preview angle counter-clockwise by 15°.")
    reg("canvas.rotate_reset", "Reset Canvas Rotation", "Canvas", "Alt+0", lambda: (win.canvas.reset_view_rotation(), win.canvas.show_hud_feedback("View Angle", "0°", "rotate_view")), contexts=("canvas",), icon="rotate_view", description="Reset viewport rotation back to 0°.")
    reg("canvas.rulers", "Toggle Rulers", "Canvas", "Ctrl+R", lambda: (win._set_canvas_flag("show_rulers", not win.canvas.show_rulers), win.canvas.show_hud_feedback("Rulers", "ON" if win.canvas.show_rulers else "OFF", "ruler")), contexts=("canvas",), icon="ruler", description="Show or hide canvas rulers.")
    reg("canvas.guides", "Toggle Guides", "Canvas", "Ctrl+;", lambda: (win._set_canvas_flag("show_guides", not win.canvas.show_guides), win.canvas.show_hud_feedback("Guides", "ON" if win.canvas.show_guides else "OFF", "guides")), contexts=("canvas",), icon="guides", description="Show or hide alignment guides.")
    reg("canvas.grid", "Toggle Grid", "Canvas", "Ctrl+'", lambda: (win._set_canvas_flag("show_grid", not win.canvas.show_grid), win.canvas.show_hud_feedback("Grid", "ON" if win.canvas.show_grid else "OFF", "grid")), contexts=("canvas",), icon="grid", description="Show or hide canvas grid overlay.")
    reg("canvas.snap", "Toggle Snapping", "Canvas", "Ctrl+Shift+;", lambda: (win._set_canvas_flag("snap_to_objects", not win.canvas.snap_to_objects), win.canvas.show_hud_feedback("Snap", "ON" if win.canvas.snap_to_objects else "OFF", "magnet")), contexts=("canvas",), icon="magnet", description="Toggle smart object & guide snapping.")

    # ==================== 6. Shared Tools & Quick Transforms ====================
    reg("tool.move", "Select / Move Tool", "Tools", "V", lambda: _cycle_tools(win, ["vec_select", "move_layer"] if win._active_mode == "raster" else ["vec_select"]), contexts=("canvas",), icon="select", tool_ids=("vec_select",), description="Select, transform, or move objects and layers.")
    reg("tool.hand", "Hand (Pan) Tool", "Tools", "H", lambda: _cycle_tools(win, ["hand", "rotate_canvas"]), contexts=("canvas",), icon="hand", tool_ids=("hand",), description="Pan around the canvas (or hold Space + Drag).")
    reg("tool.zoom", "Zoom Tool", "Tools", "Z", lambda: win.select_tool("zoom"), contexts=("canvas",), icon="zoom", tool_ids=("zoom",), description="Click to zoom in or Alt+Click to zoom out.")
    reg("tool.eyedropper", "Eyedropper (Color Picker)", "Tools", "I", lambda: win.select_tool("eyedropper"), contexts=("canvas",), icon="eyedropper", tool_ids=("eyedropper",), description="Sample colors directly from the canvas.")
    reg("tool.text", "Text Tool", "Tools", "T", lambda: _cycle_tools(win, ["vec_text", "vec_vtext", "vec_text_path"]), contexts=("canvas",), icon="text", tool_ids=("vec_text",), description="Create editable vector typography (press again to cycle vertical/path text).")
    reg("tool.pen", "Pen Tool", "Tools", "P", lambda: _cycle_tools(win, ["vec_pen", "vec_freehand"]), contexts=("photo", "raster", "vector", "laser"), icon="pen", tool_ids=("vec_pen",), description="Draw Bézier curves (press again to cycle Freehand path).")
    reg("tool.trace", "Image Trace Tool", "Tools", "X", lambda: win.select_tool("trace_tool"), contexts=("canvas",), icon="ws_trace", tool_ids=("trace_tool",), description="Activate Image-to-Vector tracing.")
    reg("tool.rotate_selected", "Rotate Selected +15°", "Tools", "Shift+R", lambda: (win.properties_panel._rotate(15) if win.canvas.selected_shape_ids else win._transform_raster("rot_cw"), win.canvas.show_hud_feedback("Rotate", "+15°" if win.canvas.selected_shape_ids else "+90°", "rotate_cw")), contexts=("canvas",), icon="rotate_cw", description="Rotate selected vector object(s) or active raster layer.")
    reg("tool.flip_h", "Flip Horizontally", "Tools", "Shift+H", lambda: (win.properties_panel._mirror(True) if win.canvas.selected_shape_ids else win._transform_raster("flip_h"), win.canvas.show_hud_feedback("Flip", "Horizontal", "flip_h")), contexts=("canvas",), icon="flip_h", description="Mirror selected object(s) or raster layer horizontally.")
    reg("tool.flip_v", "Flip Vertically", "Tools", "Shift+V", lambda: (win.properties_panel._mirror(False) if win.canvas.selected_shape_ids else win._transform_raster("flip_v"), win.canvas.show_hud_feedback("Flip", "Vertical", "flip_v")), contexts=("canvas",), icon="flip_v", description="Mirror selected object(s) or raster layer vertically.")
    reg("tool.reset_transform", "Reset Transformation", "Tools", "Alt+Shift+R", lambda: _reset_selected_transform(win), contexts=("canvas",), icon="reset", description="Reset rotation on selected objects or canvas view.")

    # ==================== 7. Raster Workspace Tools & Adjustments ====================
    reg("raster.marquee", "Selection Tool (Cycle)", "Raster", "M", lambda: _cycle_tools(win, ["select_rect", "select_ellipse", "select_object"]), contexts=("raster", "photo", "trace"), icon="marquee_rect", tool_ids=("select_rect",), description="Rectangle, Ellipse, and Object selection tools.")
    reg("raster.lasso", "Lasso Tool (Cycle)", "Raster", "L", lambda: _cycle_tools(win, ["select_lasso", "select_polygon"]), contexts=("raster", "trace"), icon="lasso", tool_ids=("select_lasso",), description="Freehand and Polygon Lasso selection.")
    reg("raster.wand", "Magic Wand (Cycle)", "Raster", "W", lambda: _cycle_tools(win, ["select_wand", "select_color"]), contexts=("raster", "trace"), icon="wand", tool_ids=("select_wand",), description="Magic Wand and Color Range selection.")
    reg("raster.crop", "Crop Tool (Cycle)", "Raster", "C", lambda: _cycle_tools(win, ["crop", "perspective_crop", "straighten"]), contexts=("raster", "photo", "trace"), icon="crop", tool_ids=("crop",), description="Crop, Perspective Crop, and Straighten Horizon.")
    reg("raster.brush", "Brush Tool (Cycle)", "Raster", "B", lambda: _cycle_tools(win, ["brush", "pencil", "airbrush"]), contexts=("raster", "photo"), icon="brush", tool_ids=("brush",), description="Paint Brush, Pencil, and Airbrush.")
    reg("raster.eraser", "Eraser Tool (Cycle)", "Raster", "E", lambda: _cycle_tools(win, ["eraser", "bg_eraser", "obj_eraser"]), contexts=("raster",), icon="eraser", tool_ids=("eraser",), description="Eraser, Background Eraser, and Object Eraser.")
    reg("raster.clone", "Clone Stamp", "Raster", "S", lambda: win.select_tool("clone_stamp"), contexts=("raster", "photo"), icon="clone_stamp", tool_ids=("clone_stamp",), description="Duplicate pixels from an Alt+Click source point.")
    reg("raster.heal", "Healing Tool (Cycle)", "Raster", "J", lambda: _cycle_tools(win, ["healing_brush", "spot_heal"]), contexts=("raster", "photo"), icon="healing", tool_ids=("healing_brush",), description="Healing Brush and Spot Removal.")
    reg("raster.shapes", "Shapes Tool (Cycle)", "Raster", "U", lambda: _cycle_tools(win, ["vec_rect", "vec_rounded_rect", "vec_ellipse", "vec_polygon", "vec_star", "vec_line"]), contexts=("raster",), icon="rect", description="Cycle through vector shape creation tools.")
    reg("raster.brush_inc", "Increase Brush Size", "Raster", "]", lambda: _adjust_brush_size(win, +1), contexts=("raster",), icon="brush", description="Increase active brush or eraser size.", keywords="bigger larger size")
    reg("raster.brush_dec", "Decrease Brush Size", "Raster", "[", lambda: _adjust_brush_size(win, -1), contexts=("raster",), icon="brush", description="Decrease active brush or eraser size.", keywords="smaller size")
    reg("raster.hardness_inc", "Increase Brush Hardness / Opacity", "Raster", "Shift+]", lambda: _adjust_brush_hardness(win, +0.10), contexts=("raster",), icon="brush", description="Increase active brush hardness or opacity by +10%.")
    reg("raster.hardness_dec", "Decrease Brush Hardness / Opacity", "Raster", "Shift+[", lambda: _adjust_brush_hardness(win, -0.10), contexts=("raster",), icon="brush", description="Decrease active brush hardness or opacity by -10%.")

    # ==================== 8. Photo Workspace ====================
    reg("photo.compare", "Toggle Before / After Compare", "Photo", "\\", lambda: win._on_toolbar_action("act:compare"), contexts=("photo",), icon="compare", description="Split canvas to compare original vs edited photo.")
    reg("photo.exp_inc", "Increase Exposure (+0.20 EV)", "Photo", "]", lambda: _adjust_photo_exposure(win, +0.20), contexts=("photo",), icon="brightness", description="Brighten photo exposure by +0.20 EV.")
    reg("photo.exp_dec", "Decrease Exposure (-0.20 EV)", "Photo", "[", lambda: _adjust_photo_exposure(win, -0.20), contexts=("photo",), icon="brightness", description="Darken photo exposure by -0.20 EV.")
    reg("photo.reset_edits", "Reset Photo Adjustments", "Photo", "Alt+Shift+0", win.photo_panel._reset_all, contexts=("photo",), icon="reset", description="Reset all non-destructive photo grading adjustments.")

    # ==================== 9. Vector Workspace ====================
    reg("vector.node", "Node Editor Tool", "Vector", "A", lambda: win.select_tool("vec_node"), contexts=("vector", "laser", "trace"), icon="direct_select", tool_ids=("vec_node",), description="Select and edit individual path anchor points and handles.")
    reg("vector.rect", "Rectangle Tool (Cycle)", "Vector", "R", lambda: _cycle_tools(win, ["vec_rect", "vec_rounded_rect"]), contexts=("vector", "laser"), icon="rect", tool_ids=("vec_rect",), description="Draw editable vector rectangles and rounded rectangles.")
    reg("vector.ellipse", "Ellipse / Circle Tool", "Vector", "E", lambda: win.select_tool("vec_ellipse"), contexts=("vector", "laser"), icon="ellipse", tool_ids=("vec_ellipse",), description="Draw precision vector ellipses and circles.")
    reg("vector.group", "Group Objects", "Vector", "Ctrl+G", win.properties_panel._group_shapes, contexts=("canvas",), icon="group", description="Group selected vector shapes together.")
    reg("vector.ungroup", "Ungroup Objects", "Vector", "Ctrl+Shift+G", win.properties_panel._ungroup_shapes, contexts=("canvas",), icon="ungroup", description="Ungroup selected vector group.")
    reg("vector.bring_fwd", "Bring Forward", "Vector", "Ctrl+]", lambda: _adjust_z_order(win, "fwd"), contexts=("canvas",), icon="arrange_up", description="Move selected shape one step forward in Z-order.")
    reg("vector.send_back", "Send Backward", "Vector", "Ctrl+[", lambda: _adjust_z_order(win, "back"), contexts=("canvas",), icon="arrange_down", description="Move selected shape one step backward in Z-order.")
    reg("vector.bring_front", "Bring to Front", "Vector", "Ctrl+Shift+]", lambda: _adjust_z_order(win, "front"), contexts=("canvas",), icon="arrange_top", description="Move selected shape to top of layer.")
    reg("vector.send_bottom", "Send to Back", "Vector", "Ctrl+Shift+[", lambda: _adjust_z_order(win, "bottom"), contexts=("canvas",), icon="arrange_bottom", description="Move selected shape to bottom of layer.")
    reg("vector.align_center", "Align Center on Canvas", "Vector", "Ctrl+Alt+C", lambda: (win._on_canvas_quick_action("align_center"), win.canvas.show_hud_feedback("Align", "Centered", "align_hcenter")), contexts=("canvas",), icon="align_hcenter", description="Center selected objects horizontally and vertically.")
    reg("vector.align_left", "Align Left", "Vector", "Ctrl+Alt+L", lambda: win.properties_panel._align("left"), contexts=("canvas",), icon="align_left", description="Align selected objects to their left edge.")
    reg("vector.align_right", "Align Right", "Vector", "Ctrl+Alt+R", lambda: win.properties_panel._align("right"), contexts=("canvas",), icon="align_right", description="Align selected objects to their right edge.")
    reg("vector.distribute_h", "Distribute Horizontally", "Vector", "Ctrl+Alt+H", lambda: win.properties_panel._distribute(True), contexts=("canvas",), icon="distribute_h", description="Space 3+ selected objects evenly across X.")
    reg("vector.node_smooth", "Convert Node to Smooth", "Vector", "Shift+N", lambda: win.properties_panel._node_convert("smooth"), contexts=("vector", "laser"), icon="node_smooth", description="Convert active path node into a smooth Bézier curve.")
    reg("vector.node_corner", "Convert Node to Corner", "Vector", "Shift+C", lambda: win.properties_panel._node_convert("corner"), contexts=("vector", "laser"), icon="node_corner", description="Convert active path node into a sharp corner.")
    reg("vector.node_split", "Split Path at Node", "Vector", "Shift+X", win.properties_panel._node_split, contexts=("vector", "laser"), icon="path_split", description="Split the selected path cleanly at the active node.")
    reg("vector.bool_union", "Boolean Union (Merge)", "Vector", "Ctrl+Alt+U", lambda: win.properties_panel._boolean("union"), contexts=("vector", "laser"), icon="layers", description="Unite selected overlapping vector shapes.")
    reg("vector.bool_sub", "Boolean Subtract", "Vector", "Ctrl+Alt+S", lambda: win.properties_panel._boolean("subtract"), contexts=("vector", "laser"), icon="layers", description="Subtract top vector shape from bottom shape.")

    # ==================== 10. Trace Workspace ====================
    reg("trace.open_studio", "Open Trace Studio...", "Trace", "Ctrl+Alt+T", lambda: win.open_trace_studio(), contexts=("canvas",), icon="ws_trace", description="Open the dedicated Trace Studio for precision image-to-vector tracing, comparison views, and node editing.", keywords="trace studio vectorize svg convert")
    reg("trace.start", "Start Image Trace", "Trace", "F5", win.trace_panel._preview_trace, contexts=("trace",), icon="ws_trace", description="Run vector trace and show live preview overlay.", keywords="trace vectorize convert")
    reg("trace.preview", "Toggle Trace Preview", "Trace", "P", lambda: win.trace_panel._clear_overlay() if win.canvas._overlay_qimg is not None else win.trace_panel._preview_trace(), contexts=("trace",), icon="eye", description="Toggle the live vector trace preview overlay.")
    reg("trace.cycle_mode", "Switch Tracing Mode", "Trace", "Tab", lambda: _cycle_trace_mode(win), contexts=("trace",), icon="curves", description="Cycle between B&W Silhouette, Outlines, Centerline, and Color modes.")
    reg("trace.thresh_inc", "Increase Trace Threshold", "Trace", "]", lambda: _adjust_trace_threshold(win, +8), contexts=("trace",), icon="contrast", description="Raise B&W tracing threshold by +8.")
    reg("trace.thresh_dec", "Decrease Trace Threshold", "Trace", "[", lambda: _adjust_trace_threshold(win, -8), contexts=("trace",), icon="contrast", description="Lower B&W tracing threshold by -8.")
    reg("trace.smooth_inc", "Increase Trace Smoothing", "Trace", "Shift+]", lambda: _adjust_trace_smoothing(win, +0.15), contexts=("trace",), icon="curves", description="Increase Bezier curve smoothing.")
    reg("trace.smooth_dec", "Decrease Trace Smoothing", "Trace", "Shift+[", lambda: _adjust_trace_smoothing(win, -0.15), contexts=("trace",), icon="curves", description="Decrease Bezier curve smoothing.")
    reg("trace.apply", "Apply Trace to Layer", "Trace", "Return", win.trace_panel._commit_trace, contexts=("trace",), icon="check", description="Commit the current trace preview as an editable vector layer.")
    reg("trace.cancel", "Cancel Trace Preview", "Trace", "Escape", win.trace_panel._clear_overlay, contexts=("trace",), icon="close", description="Clear the trace preview overlay.")
    reg("trace.toggle_view", "Switch Source / Result", "Trace", "\\", lambda: _toggle_trace_source_result(win), contexts=("trace",), icon="compare", description="Compare original source bitmap against traced paths.")

    # ==================== 11. Laser Workspace (Safe Fabrication Shortcuts) ====================
    reg("laser.assign_cut", "Assign Selected to Cut", "Laser", "1", lambda: (win.laser_panel.ops_widget._assign_selected("cut"), win.canvas.show_hud_feedback("Laser Op", "Cut (Red)", "ws_laser")), contexts=("laser",), icon="ws_laser", description="Assign selected vector shapes to Cut operation.")
    reg("laser.assign_score", "Assign Selected to Score", "Laser", "2", lambda: (win.laser_panel.ops_widget._assign_selected("score"), win.canvas.show_hud_feedback("Laser Op", "Score (Cyan)", "ws_laser")), contexts=("laser",), icon="ws_laser", description="Assign selected vector shapes to Score operation.")
    reg("laser.assign_engrave", "Assign Selected to Engrave", "Laser", "3", lambda: (win.laser_panel.ops_widget._assign_selected("engrave"), win.canvas.show_hud_feedback("Laser Op", "Engrave (Amber)", "ws_laser")), contexts=("laser",), icon="ws_laser", description="Assign selected vector shapes to Engrave operation.")
    reg("laser.assign_mark", "Assign Selected to Mark", "Laser", "4", lambda: (win.laser_panel.ops_widget._assign_selected("mark"), win.canvas.show_hud_feedback("Laser Op", "Mark (Violet)", "ws_laser")), contexts=("laser",), icon="ws_laser", description="Assign selected vector shapes to Mark operation.")
    reg("laser.toggle_op_vis", "Toggle Operation Output", "Laser", "Alt+V", lambda: _laser_toggle_op_vis(win), contexts=("laser",), icon="eye", description="Enable or disable output on the selected laser operation.")
    reg("laser.op_up", "Select Previous Operation", "Laser", "Alt+Up", lambda: _laser_move_op(win, -1), contexts=("laser",), icon="arrange_up", description="Move selection up in the laser operations list.")
    reg("laser.op_down", "Select Next Operation", "Laser", "Alt+Down", lambda: _laser_move_op(win, +1), contexts=("laser",), icon="arrange_down", description="Move selection down in the laser operations list.")
    reg("laser.op_duplicate", "Duplicate Laser Paths", "Laser", "Shift+D", lambda: _duplicate_selection_or_layer(win), contexts=("laser",), icon="duplicate", description="Duplicate selected cutting/engraving paths.")
    reg("laser.material", "Focus Material Presets", "Laser", "Shift+M", lambda: (win._focus_inspector_panel("laser"), win.laser_panel.ops_widget.cmb_material.setFocus()), contexts=("laser",), icon="sliders", description="Focus laser material preset selector.")
    reg("laser.preview", "Toggle Cut / Travel Preview", "Laser", "Shift+P", lambda: (win.laser_panel.chk_preview.setChecked(not win.laser_panel.chk_preview.isChecked()), win.canvas.show_hud_feedback("Laser Preview", "ON" if win.laser_panel.chk_preview.isChecked() else "OFF", "eye")), contexts=("laser",), icon="eye", description="Preview cut, score, and rapid travel paths on the bed.")
    reg("laser.optimize", "Optimize Laser Paths", "Laser", "Shift+O", win.laser_panel._run_optimize, contexts=("laser",), icon="optimize", description="Deduplicate, join open endpoints, and sort inner-first cut order.")
    reg("laser.validate", "Check Geometry & Overlaps", "Laser", "Shift+G", win.laser_panel._run_validate, contexts=("laser",), icon="warning", description="Inspect geometry for open shapes, duplicates, and overlaps.")
    reg("laser.export_svg", "Export Laser Job SVG...", "Laser", "Ctrl+Shift+E", win.laser_panel._export_laser_svg, contexts=("laser",), icon="export", description="Open save confirmation dialog to export laser-ready SVG (never auto-fires machine).")

    # ==================== 12. Timeline (Motion & Video Shared) ====================
    reg("timeline.play_pause", "Play / Pause Timeline", "Timeline", "Space", lambda: _timeline_play_pause(win), contexts=("timeline",), icon="play", description="Start or pause timeline playback.")
    reg("timeline.stop", "Stop Playback", "Timeline", "K", lambda: _timeline_stop(win), contexts=("timeline",), icon="stop", description="Stop playback immediately.")
    reg("timeline.prev_frame", "Previous Frame", "Timeline", "Left", lambda: _timeline_step(win, -1), contexts=("timeline",), icon="chevron_left", description="Step playhead backward by 1 frame.")
    reg("timeline.next_frame", "Next Frame", "Timeline", "Right", lambda: _timeline_step(win, +1), contexts=("timeline",), icon="chevron_right", description="Step playhead forward by 1 frame.")
    reg("timeline.start", "Jump to Beginning", "Timeline", "Home", lambda: _timeline_jump(win, False), contexts=("timeline",), icon="skip_start", description="Jump playhead to 00:00.00.")
    reg("timeline.end", "Jump to End", "Timeline", "End", lambda: _timeline_jump(win, True), contexts=("timeline",), icon="skip_end", description="Jump playhead to end of timeline.")
    reg("timeline.zoom_in", "Zoom Timeline In", "Timeline", "=", lambda: _timeline_zoom(win, 1.28), contexts=("timeline",), icon="plus", description="Expand timeline horizontal zoom.")
    reg("timeline.zoom_out", "Zoom Timeline Out", "Timeline", "-", lambda: _timeline_zoom(win, 0.78), contexts=("timeline",), icon="minus", description="Zoom timeline out to view more clips.")
    reg("timeline.fit", "Fit Timeline View", "Timeline", "Shift+Z", lambda: _timeline_fit(win), contexts=("timeline",), icon="fit", description="Scale timeline zoom to fit total duration.")

    # ==================== 13. Motion Workspace ====================
    reg("motion.add_kf", "Insert Transform Keyframe", "Motion", "Shift+K", win.motion_workspace.keyframe_transform_now, contexts=("motion",), icon="keyframe", description="Insert transform keyframes for active layer at playhead.")
    reg("motion.del_kf", "Clear Layer Keyframes", "Motion", "Shift+Delete", win.motion_workspace.clear_active_layer_keys, contexts=("motion",), icon="trash", description="Remove all keyframes from the active layer.")
    reg("motion.toggle_path", "Toggle Motion Path", "Motion", "M", lambda: win.motion_workspace.chk_path.setChecked(not win.motion_workspace.chk_path.isChecked()), contexts=("motion",), icon="mode_motion", description="Show or hide the motion path trajectory spline.")

    # ==================== 14. Video Workspace ====================
    reg("video.select_tool", "Select & Move Clips", "Video", "V", lambda: win.video_workspace.set_edit_tool("select"), contexts=("video",), icon="select", description="Switch timeline to Select, Move, and Trim mode.")
    reg("video.blade", "Blade / Split Clip", "Video", "S", lambda: win.video_workspace.set_edit_tool("blade", split_now=True), contexts=("video",), icon="split_clip", description="Split selected clip at playhead and activate Blade tool.")
    reg("video.trim_short", "Trim Clip Shorter (-0.25s)", "Video", "[", lambda: _video_trim_selected(win, -0.25), contexts=("video",), icon="minus", description="Shorten selected clip duration by 0.25 seconds.")
    reg("video.trim_long", "Trim Clip Longer (+0.25s)", "Video", "]", lambda: _video_trim_selected(win, +0.25), contexts=("video",), icon="plus", description="Extend selected clip duration by 0.25 seconds.")
    reg("video.delete_clip", "Delete Selected Clip", "Video", "Delete", win.video_workspace.delete_selected_clip, contexts=("video",), icon="trash", description="Remove the currently selected clip from the timeline.")
    reg("video.add_title", "Add Title Overlay", "Video", "T", win.video_workspace.add_title_clip, contexts=("video",), icon="text", description="Insert a new editable text title card at the playhead.")

    # ==================== 15. Layers ====================
    reg("layers.new_raster", "New Raster Layer", "Layers", "Ctrl+Shift+N", win.layers_panel._add_raster, contexts=("canvas",), icon="layer_raster", description="Add a blank transparent raster layer.")
    reg("layers.duplicate", "Duplicate Active Layer", "Layers", "Ctrl+J", win.layers_panel._duplicate, contexts=("canvas",), icon="duplicate", description="Duplicate the currently active layer.")
    reg("layers.toggle_vis", "Toggle Layer Visibility", "Layers", "Alt+Shift+V", lambda: _toggle_active_layer_vis(win), contexts=("canvas",), icon="eye", description="Show or hide the currently active layer.")
