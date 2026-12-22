"""Xarray, aether, Dask, and boreal-io / FST integration for ``boreal.tz``."""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from boreal.tz.core import (
    BackendName,
    UnitsName,
    _normalize_times,
    _resolve_asset,
    build_offset_lut,
    lookup_zones,
    offsets_from_zones,
)
from boreal.tz.format import TzAsset

_LAT_NAMES = ("lat", "latitude", "nav_lat")
_LON_NAMES = ("lon", "longitude", "nav_lon")
_TIME_NAMES = ("valid_time", "time")


def _find_coord(obj: xr.Dataset | xr.DataArray, candidates: tuple[str, ...]) -> xr.DataArray | None:
    for name in candidates:
        if name in obj.coords:
            return obj.coords[name]
    if isinstance(obj, xr.Dataset):
        for name in candidates:
            if name in obj.data_vars:
                return obj.data_vars[name]
    return None


def _preserve_float_dtype(arr: np.ndarray) -> np.ndarray:
    if arr.dtype == np.float32:
        return np.ascontiguousarray(arr, dtype=np.float32)
    return np.ascontiguousarray(arr, dtype=np.float64)


def _extract_lonlat(
    obj: Any,
) -> tuple[np.ndarray, np.ndarray, tuple[str, ...], dict[str, xr.DataArray]]:
    """Return ``(lat_arr, lon_arr, spatial_dims, spatial_coords)``."""
    if isinstance(obj, tuple) and len(obj) == 2:
        lat = _preserve_float_dtype(np.asarray(obj[0]))
        lon = _preserve_float_dtype(np.asarray(obj[1]))
        if lat.shape != lon.shape:
            lat, lon = np.broadcast_arrays(lat, lon)
        dims = tuple(f"dim_{i}" for i in range(lat.ndim)) if lat.ndim != 2 else ("y", "x")
        return lat, lon, dims, {}

    # Duck-typed aether.Grid (has .lat, .lon, and typically .grtyp)
    if hasattr(obj, "lat") and hasattr(obj, "lon") and not isinstance(obj, (xr.Dataset, xr.DataArray)):
        lat = _preserve_float_dtype(np.asarray(obj.lat))
        lon = _preserve_float_dtype(np.asarray(obj.lon))
        dims = ("y", "x") if lat.ndim == 2 else tuple(f"dim_{i}" for i in range(lat.ndim))
        return lat, lon, dims, {}

    if not isinstance(obj, (xr.Dataset, xr.DataArray)):
        raise TypeError(f"Expected xr.Dataset, xr.DataArray, Grid, or (lat, lon) tuple; got {type(obj)!r}")

    lat_da = _find_coord(obj, _LAT_NAMES)
    lon_da = _find_coord(obj, _LON_NAMES)

    if lat_da is not None and lon_da is not None:
        # 2D or 3D (e.g. Yin-Yang panel, y, x) curvilinear coords
        if lat_da.ndim >= 2 and lon_da.ndim == lat_da.ndim and lat_da.dims == lon_da.dims:
            coords = {k: obj.coords[k] for k in obj.coords if set(obj.coords[k].dims).issubset(set(lat_da.dims))}
            return (
                _preserve_float_dtype(np.asarray(lat_da.values)),
                _preserve_float_dtype(np.asarray(lon_da.values)),
                tuple(str(d) for d in lat_da.dims),
                coords,
            )
        if lat_da.ndim == 1 and lon_da.ndim == 1:
            if lat_da.dims == lon_da.dims:
                dims = (str(lat_da.dims[0]),)
                return (
                    _preserve_float_dtype(np.asarray(lat_da.values)),
                    _preserve_float_dtype(np.asarray(lon_da.values)),
                    dims,
                    {dims[0]: lat_da},
                )
            lon_raw = _preserve_float_dtype(np.asarray(lon_da.values))
            lat_raw = _preserve_float_dtype(np.asarray(lat_da.values))
            lon_2d, lat_2d = np.meshgrid(lon_raw, lat_raw, indexing="xy")
            dims = (str(lat_da.dims[0]), str(lon_da.dims[0]))
            coords = {dims[0]: lat_da, dims[1]: lon_da}
            return lat_2d, lon_2d, dims, coords

    # Fallback: materialize geographic lat/lon via aether.Grid.from_dataset (handles N/S/L/G/A/B/E/Z/U)
    if isinstance(obj, xr.Dataset):
        try:
            aether_grid_mod = importlib.import_module("aether.grid")
            grid = aether_grid_mod.Grid.from_dataset(obj)
            lat = _preserve_float_dtype(np.asarray(grid.lat))
            lon = _preserve_float_dtype(np.asarray(grid.lon))
            # Match existing spatial dims in ds if shape matches
            spatial_dims: tuple[str, ...] = ("y", "x")
            for dv in obj.data_vars.values():
                if dv.ndim >= 2 and dv.shape[-2:] == lat.shape:
                    spatial_dims = tuple(str(d) for d in dv.dims[-2:])
                    break
            coords = {k: obj.coords[k] for k in obj.coords if set(obj.coords[k].dims).issubset(set(spatial_dims))}
            return lat, lon, spatial_dims, coords
        except Exception:
            pass

    raise ValueError("Could not extract lat/lon coordinates from input object")


def _decode_fst_datev(datev_int: int) -> datetime | None:
    """Decode CMC datev stamp via boreal-io if available."""
    try:
        dates_mod = importlib.import_module("boreal.io.fst.dates")
        tdate, _ = dates_mod._stamp_to_true(int(datev_int))
        epoch_1980 = datetime(1980, 1, 1, tzinfo=UTC)
        return epoch_1980 + timedelta(seconds=int(tdate) * 5)
    except Exception:
        pass
    return None


def _extract_times_from_ds(
    obj: xr.Dataset | xr.DataArray,
    valid_time: Any,
) -> tuple[list[datetime], str | None, xr.DataArray | None, bool]:
    """Return ``(utc_datetimes, time_dim_name, time_coord_da, is_scalar)``."""
    if valid_time is not None:
        times, is_scalar = _normalize_times(valid_time)
        return times, (None if is_scalar else "time"), None, is_scalar

    for tname in _TIME_NAMES:
        if tname not in obj.coords:
            continue
        tcoord = obj.coords[tname]
        if tcoord.ndim == 0:
            vals = [tcoord.values.item()]
            return [_normalize_times(vals[0])[0][0]], None, tcoord, True
        if np.issubdtype(tcoord.dtype, np.datetime64):
            times, _ = _normalize_times(tcoord.values)
            return times, str(tcoord.dims[0]), tcoord, False
        if np.issubdtype(tcoord.dtype, np.timedelta64):
            if "forecast_reference_time" in obj.coords:
                ref = obj.coords["forecast_reference_time"].values
                dt_vals = ref + tcoord.values
                times, _ = _normalize_times(dt_vals)
                return times, str(tcoord.dims[0]), tcoord, False
            datevs = tcoord.attrs.get("fst_datev")
            if isinstance(datevs, Sequence) and len(datevs) == tcoord.size:
                decoded = [_decode_fst_datev(int(dv)) for dv in datevs]
                if all(d is not None for d in decoded):
                    return [d for d in decoded if d is not None], str(tcoord.dims[0]), tcoord, False

    raise ValueError(
        "Dataset has no usable UTC datetime coordinate ('valid_time' or 'time'); pass valid_time=... explicitly."
    )


def _template_var(obj: Any, skip_names: set[str]) -> xr.DataArray | None:
    if isinstance(obj, xr.DataArray):
        return obj
    if not isinstance(obj, xr.Dataset):
        return None
    for vname, dv in obj.data_vars.items():
        if str(vname) in skip_names:
            continue
        if dv.ndim >= 2:
            return dv
    for vname, dv in obj.data_vars.items():
        if str(vname) not in skip_names:
            return dv
    return None


def _template_grid_attrs(
    obj: Any,
    spatial_dims: tuple[str, ...],
    spatial_coords: dict[str, xr.DataArray],
    skip_names: set[str],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, xr.Dataset):
        for vname, dv in obj.data_vars.items():
            if str(vname) in skip_names:
                continue
            for k in (
                "grid_mapping",
                "coordinates",
                "fst_grtyp",
                "fst_ig1",
                "fst_ig2",
                "fst_ig3",
                "fst_ig4",
                "fst_etiket",
            ):
                if k in dv.attrs:
                    out[k] = dv.attrs[k]
            if out:
                break
        if "grid_mapping" not in out:
            for gm_name in ("rotated_pole_grid", "latitude_longitude_grid", "crs", "spatial_ref"):
                if gm_name in obj.data_vars or gm_name in obj.coords:
                    out["grid_mapping"] = gm_name
                    break
        if "fst_grtyp" not in out and "grtyp" in obj.attrs:
            out["fst_grtyp"] = obj.attrs["grtyp"]
    elif hasattr(obj, "grtyp") and not isinstance(obj, (xr.Dataset, xr.DataArray)):
        out["fst_grtyp"] = str(obj.grtyp)
        grid_attrs = getattr(obj, "attrs", {}) or {}
        for k in ("ig1", "ig2", "ig3", "ig4"):
            if k in grid_attrs:
                out[f"fst_{k}"] = int(grid_attrs[k])

    if (
        "coordinates" not in out
        and len(spatial_dims) >= 2
        and "lat" in spatial_coords
        and "lon" in spatial_coords
        and spatial_coords["lat"].ndim >= 2
    ):
        out["coordinates"] = "lat lon"
    return out


def _resolve_dask_chunks(
    obj: Any,
    dims: tuple[str, ...],
    shape: tuple[int, ...],
    chunks: Any,
    skip_names: set[str],
) -> tuple[tuple[int, ...], ...] | None:
    if chunks is None or chunks is False:
        return None
    if chunks == "auto":
        tmpl = _template_var(obj, skip_names)
        if tmpl is None or tmpl.chunks is None:
            return None
        dim_to_chunks = dict(zip(tmpl.dims, tmpl.chunks, strict=True))
        if all(d in dim_to_chunks for d in dims):
            return tuple(dim_to_chunks[d] for d in dims)
        return None
    if isinstance(chunks, dict):
        return tuple(_split_chunks(sz, chunks.get(d, sz)) for d, sz in zip(dims, shape, strict=True))
    if isinstance(chunks, (tuple, list)) and len(chunks) == len(dims):
        return tuple(
            tuple(c) if isinstance(c, (tuple, list)) else _split_chunks(sz, int(c))
            for sz, c in zip(shape, chunks, strict=True)
        )
    return None


def _split_chunks(size: int, chunk_size: int) -> tuple[int, ...]:
    if chunk_size <= 0 or chunk_size >= size:
        return (size,)
    n_full, rem = divmod(size, chunk_size)
    parts = [chunk_size] * n_full
    if rem:
        parts.append(rem)
    return tuple(parts)


def _lazy_dask_tzo(
    zone_idx: np.ndarray,
    lut: np.ndarray,
    fill_val: float | int,
    chunk_tuples: tuple[tuple[int, ...], ...],
    has_time: bool,
    tz_asset: TzAsset,
    backend: BackendName,
) -> Any:
    import dask
    import dask.array as da

    from boreal.tz._fallback import gather_offsets_py
    from boreal.tz._mojo import kernels as mojo_kernels
    from boreal.tz.core import _use_mojo

    use_mojo = _use_mojo(backend)
    dtype = lut.dtype
    n_zones = lut.shape[1]

    def _eval_block(z_blk: np.ndarray, lut_blk: np.ndarray) -> np.ndarray:
        z_1d = np.ascontiguousarray(z_blk, dtype=np.int16).reshape(-1)
        nt = int(lut_blk.shape[0])
        if use_mojo:
            mod = mojo_kernels()
            assert mod is not None
            out_2d = np.empty((nt, z_1d.size), dtype=dtype)
            lut_flat = np.ascontiguousarray(lut_blk).reshape(-1)
            out_flat = out_2d.reshape(-1)
            if dtype == np.float32:
                mod.gather_offsets_f32(z_1d, lut_flat, out_flat, nt, n_zones, float(fill_val))
            else:
                mod.gather_offsets_i16(z_1d, lut_flat, out_flat, nt, n_zones, int(fill_val))
        else:
            out_2d = gather_offsets_py(z_1d, lut_blk, fill_val)
        if not has_time:
            return out_2d[0].reshape(z_blk.shape)
        return out_2d.reshape((nt, *z_blk.shape))

    spatial_chunks = chunk_tuples[1:] if has_time else chunk_tuples
    spatial_slices: list[list[slice]] = []
    for dim_chunks in spatial_chunks:
        pos = 0
        sl_list: list[slice] = []
        for sz in dim_chunks:
            sl_list.append(slice(pos, pos + sz))
            pos += sz
        spatial_slices.append(sl_list)

    import itertools

    delayed_fn = dask.delayed(_eval_block)
    _ = tz_asset  # keep asset alive in closure

    if not has_time:
        grid = np.empty(tuple(len(s) for s in spatial_slices), dtype=object)
        for idx in itertools.product(*(range(len(s)) for s in spatial_slices)):
            sl = tuple(spatial_slices[d][idx[d]] for d in range(len(idx)))
            z_blk = np.ascontiguousarray(zone_idx[sl])
            blk_shape = z_blk.shape
            grid[idx] = da.from_delayed(delayed_fn(z_blk, lut), shape=blk_shape, dtype=dtype)
        return da.block(grid.tolist())

    time_chunks = chunk_tuples[0]
    time_slices: list[slice] = []
    pos = 0
    for sz in time_chunks:
        time_slices.append(slice(pos, pos + sz))
        pos += sz

    grid = np.empty((len(time_slices), *(len(s) for s in spatial_slices)), dtype=object)
    for t_i, t_sl in enumerate(time_slices):
        lut_blk = np.ascontiguousarray(lut[t_sl])
        nt = int(lut_blk.shape[0])
        for s_idx in itertools.product(*(range(len(s)) for s in spatial_slices)):
            sl = tuple(spatial_slices[d][s_idx[d]] for d in range(len(s_idx)))
            z_blk = np.ascontiguousarray(zone_idx[sl])
            blk_shape = (nt, *z_blk.shape)
            grid[(t_i, *s_idx)] = da.from_delayed(delayed_fn(z_blk, lut_blk), shape=blk_shape, dtype=dtype)
    return da.block(grid.tolist())


def timezone_offset(
    obj: Any,
    valid_time: Any = None,
    *,
    units: UnitsName = "hours",
    name: str = "TZO",
    collapse_time: bool = False,
    chunks: Any = "auto",
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> xr.DataArray:
    """Compute a CF-, OpenData-, and FST-annotated ``xr.DataArray`` of UTC offsets."""
    tz_asset = _resolve_asset(asset)
    lat, lon, spatial_dims, spatial_coords = _extract_lonlat(obj)
    zone_idx = lookup_zones(lat, lon, asset=tz_asset, backend=backend)

    if isinstance(obj, (xr.Dataset, xr.DataArray)):
        times, time_dim, time_coord, is_scalar = _extract_times_from_ds(obj, valid_time)
    else:
        if valid_time is None:
            raise ValueError("valid_time is required when input is not an xarray Dataset/DataArray")
        times, is_scalar = _normalize_times(valid_time)
        time_dim = None if is_scalar else "time"
        time_coord = None

    skip_names = {name, "TZO", "TimeZoneOffset"}
    has_time = not is_scalar
    if has_time and collapse_time and len(times) > 1:
        lut_check = build_offset_lut(tz_asset.zone_names, times, units=units)
        if np.all(lut_check == lut_check[:1]):
            has_time = False
            times = times[:1]

    if not has_time:
        dims = spatial_dims
        shape = zone_idx.shape
        coords: dict[str, Any] = dict(spatial_coords)
    else:
        assert time_dim is not None
        dims = (time_dim, *spatial_dims)
        shape = (len(times), *zone_idx.shape)
        coords = dict(spatial_coords)
        if time_coord is not None:
            coords[time_dim] = time_coord
        else:
            coords[time_dim] = xr.DataArray(
                np.asarray(
                    [np.datetime64(t.replace(tzinfo=None), "ns") for t in times],
                    dtype="datetime64[ns]",
                ),
                dims=[time_dim],
            )

    chunk_tuples = _resolve_dask_chunks(obj, dims, shape, chunks, skip_names)
    if chunk_tuples is not None:
        lut = build_offset_lut(tz_asset.zone_names, times, units=units)
        fill_val: float | int = float("nan") if units == "hours" else -32768
        data: Any = _lazy_dask_tzo(zone_idx, lut, fill_val, chunk_tuples, has_time, tz_asset, backend)
    elif not has_time:
        data = offsets_from_zones(zone_idx, times[0], units=units, asset=tz_asset, backend=backend)
    else:
        data = offsets_from_zones(zone_idx, times, units=units, asset=tz_asset, backend=backend)

    unit_str = "h" if units == "hours" else "min"
    attrs: dict[str, Any] = {
        "units": unit_str,
        "long_name": "Time zone offset from UTC",
        "comment": "local_time = utc_time + TZO",
        "opendata_name": "TimeZoneOffset",
        "fst_nomvar": "TZO",
        "fst_typvar": "P",
        "fst_datyp": 1,
        "fst_nbits": 16,
        "fst_ip1": 0,
        "fst_etiket": "TZO",
        "tz_asset_tbb_release": tz_asset.meta.get("tbb_release", ""),
        "tz_asset_nrcan_author": tz_asset.meta.get("nrcan_author", ""),
        "tz_asset_built_at": tz_asset.meta.get("built_at", ""),
    }
    attrs.update(_template_grid_attrs(obj, spatial_dims, spatial_coords, skip_names))

    return xr.DataArray(data, dims=dims, coords=coords, name=name, attrs=attrs)


def attach_tzo(
    ds: xr.Dataset,
    valid_time: Any = None,
    *,
    name: str = "TZO",
    units: UnitsName = "hours",
    collapse_time: bool = False,
    chunks: Any = "auto",
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> xr.Dataset:
    """Return a copy of ``ds`` with ``TZO`` / ``TimeZoneOffset`` attached."""
    if not isinstance(ds, xr.Dataset):
        raise TypeError(f"attach_tzo expects xr.Dataset, got {type(ds)!r}")
    da = timezone_offset(
        ds,
        valid_time=valid_time,
        units=units,
        name=name,
        collapse_time=collapse_time,
        chunks=chunks,
        asset=asset,
        backend=backend,
    )
    return ds.assign({name: da})
