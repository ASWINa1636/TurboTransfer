"""Resolve pre-rendered brand assets without a runtime imaging dependency."""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path


def directory() -> Path:
    """Asset folder in development and in a frozen/pyinstaller bundle."""
    candidates = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "assets" / "branding")
    candidates.append(Path(__file__).resolve().parents[1] / "assets" / "branding")
    for candidate in candidates:
        if (candidate / "icon.png").is_file():
            return candidate
    return candidates[-1]


def path(name: str) -> Path:
    return directory() / name


def photo(root: tk.Misc, name: str) -> tk.PhotoImage | None:
    """Load a PNG and keep the caller responsible for retaining the reference."""
    try:
        return tk.PhotoImage(master=root, file=str(path(name)))
    except (OSError, tk.TclError):
        return None
