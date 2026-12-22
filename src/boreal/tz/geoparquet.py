"""GeoParquet and Apache Arrow integration for ``boreal.tz``."""

from __future__ import annotations

import importlib
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

from boreal.tz.core import (
    BackendName,
    UnitsName,
    _resolve_asset,
    lookup_zones,
    offsets_from_zones,
)
from boreal.tz.format import TzAsset


def _extract_wkb_lonlat(geom_col: Any) -> tuple[np.ndarray, np.ndarray]:
    """Extract ``(lon, lat)`` float64 arrays from a WKB Arrow geometry column.

    Fast path unpacks 2D/3D WKB Points directly with ``struct``; falls back to
    ``shapely.from_wkb`` + ``representative_point`` for Polygons / Multi* / mixed.
    """
    n = len(geom_col)
    lons = np.full(n, np.nan, dtype=np.float64)
    lats = np.full(n, np.nan, dtype=np.float64)
    fallback_indices: list[int] = []
    fallback_wkbs: list[bytes] = []

    raw_list = geom_col.to_pylist()
    for i, wkb in enumerate(raw_list):
        if wkb is None or len(wkb) < 21:
            continue
        endian = "<" if wkb[0] == 1 else ">"
        gtype = struct.unpack_from(f"{endian}I", wkb, 1)[0]
        # Standard WKB Point (1), PointZ (1001), PointM (2001), PointZM (3001)
        if gtype in (1, 1001, 2001, 3001) and len(wkb) >= 21:
            x, y = struct.unpack_from(f"{endian}dd", wkb, 5)
            lons[i] = x
            lats[i] = y
        # EWKB Point with SRID (0x20000001) or Z+SRID (0xA0000001)
        elif (gtype & 0xFFFF) == 1 and (gtype & 0x20000000) and len(wkb) >= 25:
            x, y = struct.unpack_from(f"{endian}dd", wkb, 9)
            lons[i] = x
            lats[i] = y
        else:
            fallback_indices.append(i)
            fallback_wkbs.append(bytes(wkb))

    if fallback_indices:
        import shapely

        geoms = shapely.from_wkb(fallback_wkbs)
        pts = shapely.point_on_surface(geoms)
        xs = shapely.get_x(pts)
        ys = shapely.get_y(pts)
        for idx, x, y in zip(fallback_indices, xs, ys, strict=True):
            lons[idx] = x
            lats[idx] = y

    return lons, lats


def _crs_to_lonlat(xs: np.ndarray, ys: np.ndarray, crs: Any) -> tuple[np.ndarray, np.ndarray]:
    if crs is None:
        return xs, ys
    if isinstance(crs, dict):
        crs_id = crs.get("id", {})
        if crs_id.get("authority") in {"EPSG", "OGC"} and str(crs_id.get("code")) in {"4326", "CRS84"}:
            return xs, ys
    elif isinstance(crs, str) and crs.upper() in {"EPSG:4326", "OGC:CRS84", "CRS84"}:
        return xs, ys

    try:
        pyproj = importlib.import_module("pyproj")
        transformer = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        lon, lat = transformer.transform(xs, ys)
        return np.asarray(lon, dtype=np.float64), np.asarray(lat, dtype=np.float64)
    except ImportError as exc:
        raise ValueError(
            "GeoParquet geometry uses a projected CRS; install `pyproj` to transform coordinates to WGS84."
        ) from exc


def attach_tzo_arrow(
    table: Any,
    *,
    valid_time: Any = None,
    time_col: str | None = None,
    geometry_col: str | None = None,
    col_name: str = "TimeZoneOffset",
    tzid_col: str | None = None,
    units: UnitsName = "hours",
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> Any:
    """Attach ``TimeZoneOffset`` (and optional ``tzid``) column to a GeoArrow/PyArrow Table."""
    import pyarrow as pa

    tz_asset = _resolve_asset(asset)
    meta = dict(table.schema.metadata or {})
    geo_meta: dict[str, Any] = {}
    if b"geo" in meta:
        try:
            geo_meta = json.loads(meta[b"geo"].decode("utf-8"))
        except Exception:
            geo_meta = {}

    if geometry_col is None:
        geometry_col = str(geo_meta.get("primary_column", "geometry"))
    if geometry_col not in table.column_names:
        raise ValueError(f"Geometry column {geometry_col!r} not found in Arrow table")

    xs, ys = _extract_wkb_lonlat(table[geometry_col])
    col_crs = ((geo_meta.get("columns") or {}).get(geometry_col) or {}).get("crs")
    lons, lats = _crs_to_lonlat(xs, ys, col_crs)

    zidx = lookup_zones(lats, lons, asset=tz_asset, backend=backend)

    if time_col is not None:
        raw_times = table[time_col].to_numpy(zero_copy_only=False)
        out_dtype = np.float32 if units == "hours" else np.int16
        offs = np.empty(zidx.size, dtype=out_dtype)
        uniq_vals, inv = np.unique(raw_times, return_inverse=True)
        for u_i, tval in enumerate(uniq_vals):
            mask = inv == u_i
            offs[mask] = offsets_from_zones(zidx[mask], tval, units=units, asset=tz_asset, backend=backend)
    else:
        if valid_time is None:
            raise ValueError("valid_time or time_col is required for attach_tzo_arrow")
        offs = offsets_from_zones(zidx, valid_time, units=units, asset=tz_asset, backend=backend)

    pa_type = pa.float32() if units == "hours" else pa.int16()
    tzo_arr = pa.array(offs, type=pa_type)

    out_table = table
    if col_name in out_table.column_names:
        idx = out_table.column_names.index(col_name)
        out_table = out_table.set_column(idx, col_name, tzo_arr)
    else:
        out_table = out_table.append_column(col_name, tzo_arr)

    if tzid_col is not None:
        names = tz_asset.zone_names
        tz_arr = pa.array([names[int(z)] if 0 <= int(z) < len(names) else None for z in zidx], type=pa.string())
        if tzid_col in out_table.column_names:
            idx = out_table.column_names.index(tzid_col)
            out_table = out_table.set_column(idx, tzid_col, tz_arr)
        else:
            out_table = out_table.append_column(tzid_col, tz_arr)

    return out_table.replace_schema_metadata(meta)


def attach_tzo_geoparquet(
    in_path: str | Path,
    out_path: str | Path,
    *,
    valid_time: Any = None,
    time_col: str | None = None,
    geometry_col: str | None = None,
    col_name: str = "TimeZoneOffset",
    tzid_col: str | None = None,
    units: UnitsName = "hours",
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> Path:
    """Read a GeoParquet file, attach ``TimeZoneOffset``, and write preserving ``geo`` metadata."""
    import pyarrow.parquet as pq

    src = Path(in_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    table = pq.read_table(src)
    out_table = attach_tzo_arrow(
        table,
        valid_time=valid_time,
        time_col=time_col,
        geometry_col=geometry_col,
        col_name=col_name,
        tzid_col=tzid_col,
        units=units,
        asset=asset,
        backend=backend,
    )
    pq.write_table(out_table, dst)
    return dst
