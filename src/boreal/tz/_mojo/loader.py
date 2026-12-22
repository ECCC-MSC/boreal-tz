"""Lazy Mojo extension loader — prefer prebuilt ``.so``, else ``mojo.importer``."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_MOD: Any = None
_TRIED = False
_NAME = "boreal_tz_kernels"


def _bundle_dir(name: str) -> Path:
    """Site-packages or ``src/`` holding the top-level Mojo module."""
    here = Path(__file__).resolve()
    for directory in (here.parent, *here.parents):
        if (directory / f"{name}.so").is_file() or (directory / f"{name}.mojo").is_file():
            return directory
        sibling = directory / "src"
        if (sibling / f"{name}.so").is_file() or (sibling / f"{name}.mojo").is_file():
            return sibling
    if len(here.parents) > 3:
        return here.parents[3]
    return here.parents[2]


_SRC_DIR = _bundle_dir(_NAME)
_EXPORTS = (
    "lookup_zones_f32",
    "lookup_zones_f64",
    "gather_offsets_f32",
    "gather_offsets_i16",
)


def _ensure_runtime_libs() -> None:
    """Resolve KGEN from the active pixi/conda prefix when .so RPATH was stripped."""
    prefix = os.environ.get("CONDA_PREFIX")
    if not prefix:
        return
    lib = Path(prefix) / "lib"
    if lib.is_dir():
        cur = os.environ.get("LD_LIBRARY_PATH", "")
        if str(lib) not in cur.split(":"):
            os.environ["LD_LIBRARY_PATH"] = f"{lib}{':' + cur if cur else ''}"


def _ensure_mojo_path() -> None:
    src = str(_SRC_DIR)
    if src not in sys.path:
        sys.path.insert(0, src)


def _try_so(path: Path) -> Any | None:
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(_NAME, path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[_NAME] = mod
        spec.loader.exec_module(mod)
        if all(hasattr(mod, name) for name in _EXPORTS):
            return mod
        logger.debug("%s missing expected symbols; falling back", path)
    except Exception as exc:
        logger.debug("Loading %s failed (%s); falling back", path, exc)
    return None


def _try_mojo_jit() -> Any | None:
    if not (_SRC_DIR / f"{_NAME}.mojo").is_file():
        return None
    try:
        import mojo.importer  # noqa: F401
    except ImportError:
        return None
    _ensure_mojo_path()
    try:
        mod = importlib.import_module(_NAME)
        if all(hasattr(mod, name) for name in _EXPORTS):
            return mod
    except Exception as exc:
        logger.debug("mojo.importer %s failed (%s)", _NAME, exc)
    return None


def _load() -> Any | None:
    global _MOD, _TRIED
    if _TRIED:
        return _MOD
    _TRIED = True
    _ensure_runtime_libs()
    _MOD = _try_so(_SRC_DIR / f"{_NAME}.so") or _try_mojo_jit()
    return _MOD


def available() -> bool:
    """Return True if Mojo kernels are loaded or loadable."""
    return _load() is not None


def kernels() -> Any | None:
    """Return the loaded Mojo module, or None if unavailable."""
    return _load()
