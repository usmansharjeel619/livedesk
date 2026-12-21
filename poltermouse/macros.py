"""Local Macro / Skill Replay Cache (~/.poltermouse/macros.json).

Learns verified, strictly deterministic, coordinate-free desktop recipes (e.g.
multi-app workspace tiling, repeated launches, deterministic keyboard flows)
so repeated commands replay locally in milliseconds at ZERO model tokens.

Safety invariants:
  - Exact normalized command match only (never fuzz-matches different numbers/targets).
  - Never caches coordinate-dependent clicks/drags (layout could change).
  - Never caches destructive keys/text or failed/steered/aborted runs.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import CONFIG_DIR
from .safety_policy import assess_action_risk, contains_secret_or_sensitive_input

MACROS_PATH = CONFIG_DIR / "macros.json"

SAFE_MACRO_TOOLS = frozenset({
    "open_app",
    "open_url",
    "focus_window",
    "tile_window",
    "type",
    "paste",
    "key",
    "clipboard_get",
    "clear_screen_drawings",
})

RISKY_KEYS = {"alt+f4", "ctrl+q", "super+q", "shift+delete", "delete"}
RISKY_SUBSTRS = ("rm -rf", "sudo rm", "mkfs", "dd if=", "shutdown", "reboot")


def normalize_task_key(task: str) -> str:
    return re.sub(r"\s+", " ", (task or "").strip().rstrip(".!?")).casefold()


def is_safe_macro_plan(actions: list[tuple[str, dict[str, Any]]]) -> bool:
    """Only cache short, deterministic, coordinate-free, non-destructive action plans."""
    if not actions or len(actions) > 12:
        return False
    # Must contain at least one OS/window/app/URL/drawing anchor so blind keystrokes aren't replayed on random windows!
    has_anchor = any(name in ("open_app", "open_url", "focus_window", "tile_window", "clear_screen_drawings") for name, _ in actions)
    if not has_anchor:
        return False
    for name, args in actions:
        if name not in SAFE_MACRO_TOOLS:
            return False
        risky, _ = assess_action_risk(name, args)
        if risky:
            return False
        if name == "key":
            k = str(args.get("keys", "")).lower().replace(" ", "")
            if k in RISKY_KEYS:
                return False
        elif name in ("type", "paste"):
            txt = str(args.get("text", ""))
            if any(bad in txt.lower() for bad in RISKY_SUBSTRS):
                return False
            if contains_secret_or_sensitive_input(txt):
                return False
    return True


@dataclass
class SavedMacro:
    key: str
    task: str
    actions: list[list[Any]] = field(default_factory=list)  # [[tool_name, args_dict], ...]
    hits: int = 0
    saved_at: float = 0.0


class MacroCache:
    """Persistent exact-match replay cache for verified deterministic desktop recipes."""

    def __init__(self, path: Path = MACROS_PATH, max_entries: int = 64):
        self.path = Path(path)
        self.max_entries = max_entries
        self._items: dict[str, SavedMacro] = {}
        self.load()

    def load(self) -> None:
        self._items.clear()
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for entry in raw if isinstance(raw, list) else []:
                if isinstance(entry, dict) and entry.get("key") and entry.get("actions"):
                    m = SavedMacro(
                        key=str(entry["key"]),
                        task=str(entry.get("task", "")),
                        actions=list(entry["actions"]),
                        hits=int(entry.get("hits", 0)),
                        saved_at=float(entry.get("saved_at", 0.0)),
                    )
                    self._items[m.key] = m
        except Exception:
            self._items.clear()

    def save(self) -> None:
        tmp_name: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            ordered = sorted(self._items.values(), key=lambda m: (m.hits, m.saved_at), reverse=True)[: self.max_entries]
            payload = json.dumps([asdict(m) for m in ordered], indent=2)
            fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), prefix=".macros.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(tmp_name, 0o600)
            except Exception:
                pass
            os.replace(tmp_name, self.path)
            tmp_name = None
        except Exception:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except Exception:
                    pass

    def lookup(self, task: str) -> list[tuple[str, dict[str, Any]]] | None:
        key = normalize_task_key(task)
        m = self._items.get(key)
        if m is None:
            return None
        plan = [(str(a[0]), dict(a[1])) for a in m.actions if isinstance(a, list) and len(a) == 2 and isinstance(a[1], dict)]
        if not is_safe_macro_plan(plan):
            return None
        return plan

    def mark_hit(self, task: str) -> None:
        key = normalize_task_key(task)
        m = self._items.get(key)
        if m is not None:
            m.hits += 1
            self.save()

    def record(self, task: str, actions: list[tuple[str, dict[str, Any]]]) -> bool:
        if contains_secret_or_sensitive_input(task):
            return False
        for name, args in actions:
            risky, _ = assess_action_risk(name, args)
            if risky:
                return False
            if name in ("type", "paste", "fill", "fill_text", "dom_fill"):
                if contains_secret_or_sensitive_input(str((args or {}).get("text", ""))):
                    return False
        if not is_safe_macro_plan(actions):
            return False
        key = normalize_task_key(task)
        if not key or len(key) < 4:
            return False
        self._items[key] = SavedMacro(
            key=key,
            task=task.strip()[:160],
            actions=[[n, dict(a)] for n, a in actions],
            hits=self._items[key].hits if key in self._items else 0,
            saved_at=time.time(),
        )
        self.save()
        return True

    def count(self) -> int:
        return len(self._items)

    def clear(self) -> None:
        self._items.clear()
        try:
            if self.path.exists():
                self.path.unlink()
        except Exception:
            pass
