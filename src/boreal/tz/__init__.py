"""Boreal-tz: Mojo-accelerated UTC timezone offset (TZO) library."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from boreal.tz._mojo import available as available_mojo
from boreal.tz.core import (
    asset_info,
    build_offset_lut,
    default_asset,
    lookup_zones,
    offsets_from_zones,
    zone_names,
)
from boreal.tz.fst_api import attach_tzo_dataframe, attach_tzo_fst
from boreal.tz.geoparquet import attach_tzo_arrow, attach_tzo_geoparquet
from boreal.tz.upstream import check_upstream
from boreal.tz.xarray_api import attach_tzo, timezone_offset

try:
    __version__ = version("boreal-tz")
except PackageNotFoundError:
    __version__ = "2026.12.0.dev0"

__all__ = [
    "__version__",
    "asset_info",
    "attach_tzo",
    "attach_tzo_arrow",
    "attach_tzo_dataframe",
    "attach_tzo_fst",
    "attach_tzo_geoparquet",
    "available_mojo",
    "build_offset_lut",
    "check_upstream",
    "default_asset",
    "lookup_zones",
    "offsets_from_zones",
    "timezone_offset",
    "zone_names",
]
