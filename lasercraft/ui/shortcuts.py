"""Centralized, Platform-Aware, Context-Sensitive Keyboard Shortcut Engine for LaserCraft Studio.

Features:
- Single authoritative shortcut dispatcher (zero scattered widget key grabs & zero double-firing)
- Context-aware scoping (global, canvas, photo, raster, vector, trace, laser, motion, video, timeline)
- Multi-shortcut support per action (e.g. Redo = Ctrl+Shift+Z and Ctrl+Y; Command Search = Ctrl+Shift+P and Ctrl+K)
- Tool-group cycling when multiple tools share a shortcut
- Full focus & dialog protection (never interferes with QLineEdit, QTextEdit, QSpinBox, popups, or modal dialogs)
- Live conflict detection across overlapping contexts
- JSON profile export/import & persistent user customization via StudioPreferences
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QKeyEvent, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QKeySequenceEdit,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

from . import preferences

SHORTCUT_CATEGORIES: tuple[str, ...] = (
    "Application",
    "File",
    "Edit",
    "Canvas",
    "Selection",
    "Raster",
    "Vector",
    "Photo",
    "Trace",
    "Laser",
    "Motion",
    "Video",
    "Timeline",
    "Layers",
    "Tools",
)

CANVAS_MODES: frozenset[str] = frozenset({"photo", "raster", "vector", "trace", "laser", "cutout", "enhance"})
TIMELINE_MODES: frozenset[str] = frozenset({"motion", "video"})

# Keys that must always pass straight to text / spinbox inputs when focused
_TEXT_EDIT_MODIFIED_KEYS: frozenset[str] = frozenset(
    {"Ctrl+A", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Z", "Ctrl+Y", "Ctrl+Shift+Z"}
)

# Shifted punctuation normalization so Shift+] / } and Ctrl+Shift+; / Ctrl+: match reliably across keyboards
_SHIFTED_KEY_UNMAP: dict[int, int] = {
    Qt.Key.Key_BraceRight: Qt.Key.Key_BracketRight,
    Qt.Key.Key_BraceLeft: Qt.Key.Key_BracketLeft,
    Qt.Key.Key_Colon: Qt.Key.Key_Semicolon,
    Qt.Key.Key_QuoteDbl: Qt.Key.Key_Apostrophe,
    Qt.Key.Key_Plus: Qt.Key.Key_Equal,
    Qt.Key.Key_Underscore: Qt.Key.Key_Minus,
    Qt.Key.Key_Less: Qt.Key.Key_Comma,
    Qt.Key.Key_Greater: Qt.Key.Key_Period,
    Qt.Key.Key_Question: Qt.Key.Key_Slash,
    Qt.Key.Key_Bar: Qt.Key.Key_Backslash,
    Qt.Key.Key_Exclam: Qt.Key.Key_1,
    Qt.Key.Key_At: Qt.Key.Key_2,
    Qt.Key.Key_NumberSign: Qt.Key.Key_3,
    Qt.Key.Key_Dollar: Qt.Key.Key_4,
    Qt.Key.Key_Percent: Qt.Key.Key_5,
    Qt.Key.Key_AsciiCircum: Qt.Key.Key_6,
    Qt.Key.Key_Ampersand: Qt.Key.Key_7,
    Qt.Key.Key_Asterisk: Qt.Key.Key_8,
    Qt.Key.Key_ParenLeft: Qt.Key.Key_9,
    Qt.Key.Key_ParenRight: Qt.Key.Key_0,
}


def normalize_shortcut(seq: str) -> str:
    """Normalize a shortcut string into canonical Qt PortableText (e.g. 'Ctrl+Shift+P')."""
    if not seq or not isinstance(seq, str):
        return ""
    s = seq.strip()
    if not s:
        return ""
    # Normalize common aliases cleanly
    if s in ("Ctrl++", "Ctrl+Plus"):
        s = "Ctrl+="
    elif s == "Ctrl+Shift++":
        s = "Ctrl+Shift+="
    parsed = QKeySequence(s).toString(QKeySequence.SequenceFormat.PortableText)
    if parsed == "Ctrl++":
        parsed = "Ctrl+="
    return parsed


def display_shortcut(seq: str) -> str:
    """Format a shortcut cleanly for display on the current platform (Linux/Windows/macOS)."""
    norm = normalize_shortcut(seq)
    if not norm:
        return ""
    if norm == "Ctrl+=":
        # More recognizable label for zoom in
        native = QKeySequence("Ctrl++").toString(QKeySequence.SequenceFormat.NativeText)
        return native or "Ctrl++"
    return QKeySequence(norm).toString(QKeySequence.SequenceFormat.NativeText) or norm


def event_to_shortcut(event: QKeyEvent) -> str:
    """Convert a QKeyEvent into a normalized PortableText shortcut string."""
    key = event.key()
    if key in (
        Qt.Key.Key_unknown,
        Qt.Key.Key_Control,
        Qt.Key.Key_Shift,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Meta,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_CapsLock,
        Qt.Key.Key_NumLock,
        Qt.Key.Key_ScrollLock,
    ):
        return ""

    mods = event.modifiers()
    # Map Keypad Enter to Return
    if key == Qt.Key.Key_Enter:
        key = Qt.Key.Key_Return

    # Normalize shifted punctuation back to base key + Shift modifier so Shift+] works reliably
    if (mods & Qt.KeyboardModifier.ShiftModifier) and key in _SHIFTED_KEY_UNMAP:
        key = _SHIFTED_KEY_UNMAP[key]

    # Drop Shift when pressing '+' on a US keyboard with Ctrl (so Ctrl++ == Ctrl+=)
    if key == Qt.Key.Key_Plus and (mods & Qt.KeyboardModifier.ControlModifier):
        key = Qt.Key.Key_Equal
        mods = mods & ~Qt.KeyboardModifier.ShiftModifier

    # Drop keypad modifier bit so numpad digits/+- work identically
    clean_mods = mods & (
        Qt.KeyboardModifier.ControlModifier
        | Qt.KeyboardModifier.ShiftModifier
        | Qt.KeyboardModifier.AltModifier
        | Qt.KeyboardModifier.MetaModifier
    )
    combo = int(clean_mods.value) | int(key)
    return normalize_shortcut(QKeySequence(combo).toString(QKeySequence.SequenceFormat.PortableText))


def _expand_contexts(contexts: tuple[str, ...]) -> set[str]:
    out: set[str] = set()
    for c in contexts:
        if c == "global":
            out.update({"global", "home", "export", *CANVAS_MODES, *TIMELINE_MODES})
        elif c == "canvas":
            out.update(CANVAS_MODES)
        elif c == "timeline":
            out.update(TIMELINE_MODES)
        else:
            out.add(c)
    return out


def contexts_overlap(a: tuple[str, ...], b: tuple[str, ...]) -> list[str]:
    return sorted(_expand_contexts(a) & _expand_contexts(b))


@dataclass
class ShortcutAction:
    """Definition of one keyboard-accessible command in LaserCraft Studio."""

    id: str
    title: str
    category: str
    default_shortcuts: tuple[str, ...] = ()
    contexts: tuple[str, ...] = ("global",)
    description: str = ""
    icon: str = "keyboard"
    handler: Callable[[], None] | None = None
    qaction: QAction | None = None
    keywords: str = ""
    allow_in_text_input: bool = False  # True only for safe commands like Command Search / Save


@dataclass(frozen=True)
class ShortcutConflict:
    shortcut: str
    action_a: str
    action_b: str
    overlapping_contexts: tuple[str, ...]


class ShortcutManager(QObject):
    """Centralized shortcut registry, context dispatcher, conflict checker & persistence layer."""

    shortcutsChanged = pyqtSignal()
    shortcutTriggered = pyqtSignal(str)

    def __init__(self, window: QWidget, mode_getter: Callable[[], str]) -> None:
        super().__init__(window)
        self._window = window
        self._mode_getter = mode_getter
        self._actions: dict[str, ShortcutAction] = {}
        self._order: list[str] = []
        self._custom: dict[str, list[str]] = {}
        self._tool_bindings: dict[str, str] = {}  # tool_id -> action_id
        self._can_consume_nav_key: Callable[[QKeyEvent], bool] | None = None
        self.reload_custom_bindings()

    def install(self) -> None:
        """Install centralized event filter on QApplication (strictly scoped to our window)."""
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def uninstall(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def set_tool_passthrough_predicate(self, fn: Callable[[QKeyEvent], bool] | None) -> None:
        """Optional hook returning True when active canvas tool should consume a key (e.g. Crop Enter/Esc)."""
        self._can_consume_nav_key = fn

    def register(
        self,
        action_id: str,
        title: str,
        category: str,
        default_shortcuts: str | list[str] | tuple[str, ...] = (),
        handler: Callable[[], None] | None = None,
        *,
        contexts: tuple[str, ...] = ("global",),
        description: str = "",
        icon: str = "keyboard",
        qaction: QAction | None = None,
        keywords: str = "",
        allow_in_text_input: bool = False,
        tool_ids: tuple[str, ...] = (),
    ) -> ShortcutAction:
        if isinstance(default_shortcuts, str):
            defaults = (normalize_shortcut(default_shortcuts),) if normalize_shortcut(default_shortcuts) else ()
        else:
            defaults = tuple(n for n in (normalize_shortcut(s) for s in default_shortcuts) if n)

        act = ShortcutAction(
            id=action_id,
            title=title,
            category=category,
            default_shortcuts=defaults,
            contexts=contexts,
            description=description,
            icon=icon,
            handler=handler,
            qaction=qaction,
            keywords=keywords,
            allow_in_text_input=allow_in_text_input,
        )
        if action_id not in self._actions:
            self._order.append(action_id)
        self._actions[action_id] = act
        for tid in tool_ids:
            self._tool_bindings[tid] = action_id
        if qaction is not None:
            self._sync_single_qaction(act)
        return act

    def bind_qaction(self, action_id: str, qaction: QAction) -> None:
        act = self._actions.get(action_id)
        if act is not None:
            act.qaction = qaction
            self._sync_single_qaction(act)

    def all_actions(self) -> list[ShortcutAction]:
        return [self._actions[aid] for aid in self._order if aid in self._actions]

    def get(self, action_id: str) -> ShortcutAction | None:
        return self._actions.get(action_id)

    def shortcuts_for(self, action_id: str) -> list[str]:
        """Return effective normalized shortcuts for ``action_id`` (custom override or defaults)."""
        if action_id in self._custom:
            return list(self._custom[action_id])
        act = self._actions.get(action_id)
        return list(act.default_shortcuts) if act else []

    def primary_shortcut(self, action_id: str) -> str:
        seqs = self.shortcuts_for(action_id)
        return seqs[0] if seqs else ""

    def display_for(self, action_id: str) -> str:
        seqs = self.shortcuts_for(action_id)
        return display_shortcut(seqs[0]) if seqs else ""

    def display_for_tool(self, tool_id: str, fallback: str = "") -> str:
        aid = self._tool_bindings.get(tool_id)
        if aid:
            return self.display_for(aid)
        return display_shortcut(fallback) if fallback else ""

    def set_shortcuts(self, action_id: str, shortcuts: list[str], *, save: bool = True) -> None:
        if action_id not in self._actions:
            return
        cleaned: list[str] = []
        for s in shortcuts:
            n = normalize_shortcut(s)
            if n and n not in cleaned:
                cleaned.append(n)
        defaults = list(self._actions[action_id].default_shortcuts)
        if cleaned == defaults:
            self._custom.pop(action_id, None)
        else:
            self._custom[action_id] = cleaned
        self._sync_single_qaction(self._actions[action_id])
        if save:
            self._save_custom_bindings()
        self.shortcutsChanged.emit()

    def reset_action(self, action_id: str, *, save: bool = True) -> None:
        self._custom.pop(action_id, None)
        if action_id in self._actions:
            self._sync_single_qaction(self._actions[action_id])
        if save:
            self._save_custom_bindings()
        self.shortcutsChanged.emit()

    def reset_all(self, *, save: bool = True) -> None:
        self._custom.clear()
        self.sync_all_qactions()
        if save:
            self._save_custom_bindings()
        self.shortcutsChanged.emit()

    def reload_custom_bindings(self) -> None:
        raw = getattr(preferences.current(), "custom_shortcuts", None) or {}
        cleaned: dict[str, list[str]] = {}
        if isinstance(raw, dict):
            for aid, vals in raw.items():
                if isinstance(vals, list):
                    cleaned[str(aid)] = [n for n in (normalize_shortcut(str(v)) for v in vals) if n]
        self._custom = cleaned
        self.sync_all_qactions()

    def _save_custom_bindings(self) -> None:
        preferences.current().custom_shortcuts = {k: list(v) for k, v in self._custom.items()}
        preferences.manager().save(emit=False)

    def _sync_single_qaction(self, act: ShortcutAction) -> None:
        qa = act.qaction
        if qa is None:
            return
        primary = self.primary_shortcut(act.id)
        # Keep shortcut visually displayed in QMenu, while WidgetShortcut prevents Qt from double-firing
        qa.setShortcut(QKeySequence(primary) if primary else QKeySequence())
        qa.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)

    def sync_all_qactions(self) -> None:
        for act in self._actions.values():
            self._sync_single_qaction(act)

    # ------------------------------------------------------------------
    # Conflict Detection & Export / Import
    # ------------------------------------------------------------------
    def detect_conflicts(self, override_map: dict[str, list[str]] | None = None) -> list[ShortcutConflict]:
        """Detect duplicate key bindings whose active workspace contexts overlap."""
        by_key: dict[str, list[ShortcutAction]] = {}
        for act in self.all_actions():
            seqs = (
                override_map[act.id]
                if (override_map is not None and act.id in override_map)
                else self.shortcuts_for(act.id)
            )
            for s in seqs:
                n = normalize_shortcut(s)
                if n:
                    by_key.setdefault(n, []).append(act)

        conflicts: list[ShortcutConflict] = []
        for seq, acts in by_key.items():
            if len(acts) < 2:
                continue
            for i in range(len(acts)):
                for j in range(i + 1, len(acts)):
                    ov = contexts_overlap(acts[i].contexts, acts[j].contexts)
                    if ov:
                        conflicts.append(
                            ShortcutConflict(
                                shortcut=seq,
                                action_a=acts[i].id,
                                action_b=acts[j].id,
                                overlapping_contexts=tuple(ov),
                            )
                        )
        return conflicts

    def export_json(self, path: str) -> None:
        payload: dict[str, Any] = {
            "schema": "lasercraft_shortcuts_v1",
            "bindings": {act.id: self.shortcuts_for(act.id) for act in self.all_actions()},
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def import_json(self, path: str) -> int:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        bindings = data.get("bindings", data) if isinstance(data, dict) else {}
        if not isinstance(bindings, dict):
            raise ValueError("Invalid shortcut configuration JSON.")
        applied = 0
        for aid, vals in bindings.items():
            if aid not in self._actions or not isinstance(vals, list):
                continue
            cleaned = [n for n in (normalize_shortcut(str(v)) for v in vals) if n]
            defaults = list(self._actions[aid].default_shortcuts)
            if cleaned == defaults:
                self._custom.pop(aid, None)
            else:
                self._custom[aid] = cleaned
            applied += 1
        self.sync_all_qactions()
        self._save_custom_bindings()
        self.shortcutsChanged.emit()
        return applied

    # ------------------------------------------------------------------
    # Centralized Focus-Safe Event Dispatch
    # ------------------------------------------------------------------
    @staticmethod
    def _is_text_input(widget: QWidget | None) -> bool:
        w = widget
        while w is not None:
            if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QKeySequenceEdit)):
                return True
            if isinstance(w, QComboBox) and w.isEditable():
                return True
            w = w.parentWidget()
        return False

    def _widget_belongs_to_window(self, widget: QWidget | None) -> bool:
        if widget is None:
            return False
        return widget.window() is self._window

    def resolve_action(self, shortcut: str, mode_id: str | None = None) -> ShortcutAction | None:
        """Resolve the highest-priority action matching ``shortcut`` in ``mode_id``."""
        norm = normalize_shortcut(shortcut)
        if not norm:
            return None
        mode = mode_id if mode_id is not None else self._mode_getter()
        # Priority tiers: 0 = exact mode match, 1 = canvas/timeline group match, 2 = global
        best_rank = 99
        best_act: ShortcutAction | None = None
        for act in self.all_actions():
            if norm not in self.shortcuts_for(act.id):
                continue
            ctxs = act.contexts
            rank = 99
            if mode in ctxs:
                rank = 0
            elif ("canvas" in ctxs and mode in CANVAS_MODES) or ("timeline" in ctxs and mode in TIMELINE_MODES):
                rank = 1
            elif "global" in ctxs:
                rank = 2
            if rank < best_rank:
                best_rank = rank
                best_act = act
                if rank == 0:
                    break
        return best_act

    def trigger_shortcut(self, shortcut: str, *, mode_id: str | None = None) -> bool:
        """Programmatically dispatch a shortcut string in the current or given workspace mode."""
        act = self.resolve_action(shortcut, mode_id=mode_id)
        if act is None or act.handler is None:
            return False
        act.handler()
        self.shortcutTriggered.emit(act.id)
        return True

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.KeyPress:
            return False
        if not isinstance(event, QKeyEvent):
            return False
        # Never fire while a modal dialog or popup menu is active
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return False
        # Only intercept events targeted at our main window or its direct children
        focus_w = QApplication.focusWidget()
        if isinstance(obj, QWidget):
            if obj.window() is not self._window:
                return False
        elif not self._widget_belongs_to_window(focus_w):
            return False

        # Never swallow Space auto-repeat or Space while canvas is in canvas mode (used for Space+Drag pan)
        mode = self._mode_getter()
        if event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if mode in CANVAS_MODES:
                return False

        # Give active canvas tools first refusal on Enter/Escape (e.g. CropTool Apply/Cancel, PenTool Close)
        if self._can_consume_nav_key is not None and self._can_consume_nav_key(event):
            return False

        seq = event_to_shortcut(event)
        if not seq:
            return False

        in_text = self._is_text_input(focus_w)
        if in_text:
            # Never hijack typing, arrows, Delete/Backspace, Return, or standard text editing combos!
            if seq in _TEXT_EDIT_MODIFIED_KEYS:
                return False
            has_ctrl_or_meta = bool(
                event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
            )
            if not has_ctrl_or_meta:
                return False

        act = self.resolve_action(seq, mode_id=mode)
        if act is None or act.handler is None:
            return False
        if in_text and not act.allow_in_text_input:
            return False

        event.accept()
        act.handler()
        self.shortcutTriggered.emit(act.id)
        return True
