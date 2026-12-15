"""Octork dispatches named workflow tasks on demand."""

from pathlib import Path

# VERSION lives in the source root or the installed private library.
_root = Path(__file__).resolve().parents[1]
if _root.name == "src":
    _root = _root.parent
__version__ = (_root / "VERSION").read_text(encoding="ascii").strip()
