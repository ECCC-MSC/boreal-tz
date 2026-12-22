"""Core spatial zone lookup and temporal UTC offset evaluation."""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import numpy as np

from boreal.tz._fallback import gather_offsets_py, lookup_zones_py
from boreal.tz._mojo import available as available_mojo
from boreal.tz._mojo import kernels as mojo_kernels
from boreal.tz.format import TzAsset, load_tzbin

UnitsName = Literal["hours", "minutes"]
BackendName = Literal["auto", "mojo", "python"]

_DEFAULT_ASSET_PATH = Path(__file__).resolve().parent / "data" / "boreal_tz.tzbin"
_ASSET_CACHE: dict[Path, TzAsset] = {}
_ZONEINFO_CACHE: dict[str, ZoneInfo] = {}


def _get_zoneinfo(name: str) -> ZoneInfo:
    zi = _ZONEINFO_CACHE.get(name)
    if zi is None:
        zi = ZoneInfo(name)
        _ZONEINFO_CACHE[name] = zi
    return zi


def default_asset_path() -> Path:
    env_path = os.environ.get("BOREAL_TZ_ASSET", "").strip()
    return Path(env_path) if env_path else _DEFAULT_ASSET_PATH


def default_asset() -> TzAsset:
    """Load and cache the default memory-mapped ``boreal_tz.tzbin`` asset."""
    path = default_asset_path().resolve()
    asset = _ASSET_CACHE.get(path)
    if asset is None:
        asset = load_tzbin(path)
        asset.check_freshness()
        _ASSET_CACHE[path] = asset
    return asset


def _resolve_asset(asset: TzAsset | str | Path | None) -> TzAsset:
    if asset is None:
        return default_asset()
    if isinstance(asset, TzAsset):
        return asset
    return load_tzbin(asset)


def _use_mojo(backend: BackendName) -> bool:
    if backend == "python":
        return False
    if backend == "mojo":
        if not available_mojo():
            raise RuntimeError("Mojo backend requested but boreal_tz_kernels is unavailable")
        return True
    if backend == "auto":
        return available_mojo()
    raise ValueError(f"Unknown backend {backend!r}; expected 'auto', 'mojo', or 'python'")


def _to_utc_datetime(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val.astimezone(UTC) if val.tzinfo is not None else val.replace(tzinfo=UTC)
    if isinstance(val, np.datetime64):
        us = val.astype("datetime64[us]").astype("int64")
        return datetime.fromtimestamp(float(us) / 1_000_000.0, tz=UTC)
    if isinstance(val, str):
        s = val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    to_py = getattr(val, "to_pydatetime", None)
    if callable(to_py):
        dt = to_py()
        if isinstance(dt, datetime):
            return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    raise TypeError(f"Unsupported timestamp value: {val!r}")


def _normalize_times(valid_times: Any) -> tuple[list[datetime], bool]:
    if isinstance(valid_times, (datetime, np.datetime64, str)):
        return [_to_utc_datetime(valid_times)], True
    if isinstance(valid_times, np.ndarray) and valid_times.ndim == 0:
        return [_to_utc_datetime(valid_times.item())], True
    if isinstance(valid_times, (Sequence, np.ndarray)):
        seq = list(valid_times)
        if not seq:
            raise ValueError("valid_times cannot be empty")
        return [_to_utc_datetime(t) for t in seq], False
    return [_to_utc_datetime(valid_times)], True


def lookup_zones(
    lat: Any,
    lon: Any,
    *,
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> np.ndarray:
    """Resolve latitude/longitude arrays (degrees) into ``int16`` zone indices."""
    tz_asset = _resolve_asset(asset)
    lat_raw = np.asarray(lat)
    lon_raw = np.asarray(lon)

    use_f32 = lat_raw.dtype == np.float32 and lon_raw.dtype == np.float32
    target_dtype = np.float32 if use_f32 else np.float64

    lat_arr = np.asarray(lat_raw, dtype=target_dtype)
    lon_arr = np.asarray(lon_raw, dtype=target_dtype)
    if lat_arr.shape != lon_arr.shape:
        lat_arr, lon_arr = np.broadcast_arrays(lat_arr, lon_arr)

    out_shape = lat_arr.shape
    lat_1d = np.ascontiguousarray(lat_arr, dtype=target_dtype).reshape(-1)
    lon_1d = np.ascontiguousarray(lon_arr, dtype=target_dtype).reshape(-1)

    if _use_mojo(backend):
        mod = mojo_kernels()
        assert mod is not None
        out_1d = np.empty(lat_1d.size, dtype=np.int16)
        fn = mod.lookup_zones_f32 if use_f32 else mod.lookup_zones_f64
        fn(
            lat_1d,
            lon_1d,
            out_1d,
            tz_asset.coarse_grid,
            tz_asset.fine_grid,
            tz_asset.cand_offsets,
            tz_asset.cand_polys,
            tz_asset.poly_zones,
            tz_asset.poly_bboxes,
            tz_asset.poly_ring_offsets,
            tz_asset.ring_pt_offsets,
            tz_asset.ring_lons,
            tz_asset.ring_lats,
            tz_asset.coarse_nx,
            tz_asset.coarse_ny,
            tz_asset.sub_div,
        )
    else:
        out_1d = lookup_zones_py(
            np.asarray(lat_1d, dtype=np.float64),
            np.asarray(lon_1d, dtype=np.float64),
            tz_asset,
        )

    return out_1d.reshape(out_shape)


def build_offset_lut(
    zones: Sequence[str],
    valid_times: Sequence[datetime],
    *,
    units: UnitsName = "hours",
) -> np.ndarray:
    """Evaluate UTC offset LUT ``[n_times, n_zones]`` via cached ``ZoneInfo``."""
    n_times = len(valid_times)
    n_zones = len(zones)
    zinfos = [_get_zoneinfo(z) for z in zones]

    # Deduplicate identical UTC timestamps before evaluating ZoneInfo.
    unique_dts: list[datetime] = []
    dt_to_idx: dict[datetime, int] = {}
    inv = np.empty(n_times, dtype=np.intp)
    for t_idx, dt in enumerate(valid_times):
        uid = dt_to_idx.get(dt)
        if uid is None:
            uid = len(unique_dts)
            dt_to_idx[dt] = uid
            unique_dts.append(dt)
        inv[t_idx] = uid

    n_uniq = len(unique_dts)
    if units == "hours":
        ulut = np.empty((n_uniq, n_zones), dtype=np.float32)
        for u_idx, dt in enumerate(unique_dts):
            for z_idx, zi in enumerate(zinfos):
                off = dt.astimezone(zi).utcoffset()
                ulut[u_idx, z_idx] = np.float32(off.total_seconds() / 3600.0) if off is not None else np.float32("nan")
        return ulut if n_uniq == n_times else ulut[inv]
    if units == "minutes":
        ulut_i = np.empty((n_uniq, n_zones), dtype=np.int16)
        for u_idx, dt in enumerate(unique_dts):
            for z_idx, zi in enumerate(zinfos):
                off = dt.astimezone(zi).utcoffset()
                ulut_i[u_idx, z_idx] = (
                    np.int16(round(off.total_seconds() / 60.0)) if off is not None else np.int16(-32768)
                )
        return ulut_i if n_uniq == n_times else ulut_i[inv]
    raise ValueError(f"Unsupported units {units!r}; expected 'hours' or 'minutes'")


def offsets_from_zones(
    zone_idx: np.ndarray,
    valid_times: Any,
    *,
    units: UnitsName = "hours",
    fill_value: float | int | None = None,
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> np.ndarray:
    """Gather UTC offsets from ``zone_idx`` for ``valid_times`` with LUT deduplication."""
    tz_asset = _resolve_asset(asset)
    times_list, is_scalar = _normalize_times(valid_times)
    lut = build_offset_lut(tz_asset.zone_names, times_list, units=units)

    z_arr = np.ascontiguousarray(zone_idx, dtype=np.int16)
    spatial_shape = z_arr.shape
    z_1d = z_arr.reshape(-1)
    n_times, n_zones = lut.shape

    if fill_value is None:
        fill_val: float | int = float("nan") if units == "hours" else -32768
    else:
        fill_val = fill_value

    # Deduplicate identical LUT rows (e.g., 145-step VOF run with 1 or 2 DST regimes).
    if n_times > 1:
        unique_lut, inv = np.unique(lut, axis=0, return_inverse=True)
        n_unique = int(unique_lut.shape[0])
        if n_unique == n_times:
            unique_lut = lut
            inv = None
    else:
        unique_lut = lut
        inv = None
        n_unique = 1

    if _use_mojo(backend):
        mod = mojo_kernels()
        assert mod is not None
        unique_out = np.empty((n_unique, z_1d.size), dtype=lut.dtype)
        lut_flat = np.ascontiguousarray(unique_lut).reshape(-1)
        out_flat = unique_out.reshape(-1)
        if units == "hours":
            mod.gather_offsets_f32(z_1d, lut_flat, out_flat, n_unique, n_zones, float(fill_val))
        else:
            mod.gather_offsets_i16(z_1d, lut_flat, out_flat, n_unique, n_zones, int(fill_val))
    else:
        unique_out = gather_offsets_py(z_1d, unique_lut, fill_val)

    if is_scalar:
        return unique_out[0].reshape(spatial_shape)

    if inv is None:
        return unique_out.reshape((n_times, *spatial_shape))

    out_2d = np.empty((n_times, z_1d.size), dtype=lut.dtype)
    for t_idx in range(n_times):
        out_2d[t_idx] = unique_out[inv[t_idx]]
    return out_2d.reshape((n_times, *spatial_shape))


def zone_names(*, asset: TzAsset | str | Path | None = None) -> tuple[str, ...]:
    """Return the ordered IANA zone names stored in the spatial asset."""
    return _resolve_asset(asset).zone_names


def asset_info(*, asset: TzAsset | str | Path | None = None) -> dict[str, Any]:
    """Return provenance and structural metadata for the active spatial asset."""
    tz_asset = _resolve_asset(asset)
    meta = dict(tz_asset.meta)
    meta.pop("sections", None)
    meta.pop("zone_names", None)
    meta["asset_path"] = str(tz_asset.path)
    meta["n_zones"] = len(tz_asset.zone_names)
    return meta
