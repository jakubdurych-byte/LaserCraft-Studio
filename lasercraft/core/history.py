"""Snapshot-based undo/redo history with a memory budget.

Because pixel arrays are immutable (see :mod:`lasercraft.core.document`), a snapshot
is a cheap structural copy; only arrays that changed between steps cost memory.
"""

from __future__ import annotations

from dataclasses import dataclass

from .document import DocState, Document


@dataclass
class HistoryEntry:
    label: str
    state: DocState
    entry_id: int = 0


class History:
    def __init__(self, max_steps: int = 80, max_bytes: int = 1_500_000_000) -> None:
        self.entries: list[HistoryEntry] = []
        self.index: int = -1
        self.max_steps = max(2, int(max_steps))
        self.max_bytes = max_bytes
        self._next_id: int = 1

    def _alloc_id(self) -> int:
        eid = self._next_id
        self._next_id += 1
        return eid

    @property
    def current_entry_id(self) -> int | None:
        if 0 <= self.index < len(self.entries):
            return self.entries[self.index].entry_id
        return None

    # ------------------------------------------------------------------
    def reset(self, doc: Document, label: str = "Open") -> None:
        self.entries = [HistoryEntry(label, doc.snapshot(), self._alloc_id())]
        self.index = 0

    def push(self, doc: Document, label: str) -> None:
        """Record the document's *current* state as a new step after the current index."""
        del self.entries[self.index + 1:]
        self.entries.append(HistoryEntry(label, doc.snapshot(), self._alloc_id()))
        self.index = len(self.entries) - 1
        self._enforce_limits()

    def can_undo(self) -> bool:
        return self.index > 0

    def can_redo(self) -> bool:
        return self.index < len(self.entries) - 1

    def undo(self, doc: Document) -> str | None:
        if not self.can_undo():
            return None
        label = self.entries[self.index].label
        self.index -= 1
        doc.restore(self.entries[self.index].state)
        return label

    def redo(self, doc: Document) -> str | None:
        if not self.can_redo():
            return None
        self.index += 1
        doc.restore(self.entries[self.index].state)
        return self.entries[self.index].label

    def jump(self, doc: Document, index: int) -> bool:
        if not (0 <= index < len(self.entries)) or index == self.index:
            return False
        self.index = index
        doc.restore(self.entries[index].state)
        return True

    def revert_current(self, doc: Document) -> None:
        """Discard uncommitted in-progress modifications (restore the current step)."""
        if 0 <= self.index < len(self.entries):
            doc.restore(self.entries[self.index].state)

    @property
    def labels(self) -> list[str]:
        return [e.label for e in self.entries]

    # ------------------------------------------------------------------
    def memory_bytes(self) -> int:
        seen: set[int] = set()
        total = 0
        for entry in self.entries:
            for arr in entry.state.arrays():
                if id(arr) not in seen:
                    seen.add(id(arr))
                    total += arr.nbytes
        return total

    def _enforce_limits(self) -> None:
        while len(self.entries) > self.max_steps and self.index > 0:
            self.entries.pop(0)
            self.index -= 1
        while len(self.entries) > 2 and self.index > 0 and self.memory_bytes() > self.max_bytes:
            self.entries.pop(0)
            self.index -= 1
