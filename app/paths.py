"""Where things live, both when run from source and as a packaged app (PyInstaller).

RES   read-only bundled files: app/web, default config/, models/
HOME  writable data: data/ (settings, databases, evidence, lane), config/ (editable copy)

  source checkout : RES = HOME = project root
  Windows .exe    : RES = bundle, HOME = folder next to the .exe
  macOS app       : RES = bundle, HOME = ~/BagCounter
  BAGCOUNTER_HOME (environment variable) overrides HOME.
"""
import os, shutil, sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    RES = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    if os.environ.get("BAGCOUNTER_HOME"):
        HOME = Path(os.environ["BAGCOUNTER_HOME"])
    elif sys.platform == "darwin":
        HOME = Path.home() / "BagCounter"
    else:
        HOME = Path(sys.executable).resolve().parent
else:
    RES = Path(__file__).resolve().parents[1]
    HOME = Path(os.environ.get("BAGCOUNTER_HOME", RES))


def in_temp():
    """True when the app runs from a temp folder, e.g. double-clicked inside a zip/rar without extracting:
    everything it saves (counts, settings) would be lost when that folder is cleaned."""
    import tempfile
    try:
        return FROZEN and Path(tempfile.gettempdir()).resolve() in HOME.resolve().parents
    except Exception:
        return False


def first_run():
    """Create HOME/data and an editable HOME/config (copied from the bundled defaults)."""
    (HOME / "data/videos").mkdir(parents=True, exist_ok=True)
    (HOME / "config").mkdir(parents=True, exist_ok=True)
    for f in (RES / "config").glob("*.yaml"):
        dst = HOME / "config" / f.name
        if not dst.exists():
            shutil.copy2(f, dst)


def resolve(p):
    """A config path: absolute as is, else HOME/p if it exists, else the bundled RES/p."""
    p = Path(p)
    if p.is_absolute(): return p
    return HOME / p if (HOME / p).exists() else RES / p


def device(pref):
    """'auto' -> CUDA GPU if present, Apple GPU (mps) if present, else CPU."""
    if str(pref).lower() != "auto":
        return pref
    try:
        import torch
        if torch.cuda.is_available(): return 0
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available(): return "mps"
    except Exception:
        pass
    return "cpu"
