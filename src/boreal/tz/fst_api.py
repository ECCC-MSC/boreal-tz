"""Direct FST (XDF/RSF) and Pandas/Polars DataFrame integration for ``boreal.tz``."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from boreal.tz.core import (
    BackendName,
    UnitsName,
    _resolve_asset,
    lookup_zones,
    offsets_from_zones,
)
from boreal.tz.format import TzAsset
from boreal.tz.xarray_api import _extract_lonlat, attach_tzo

_FST_META_NOMVARS = frozenset({"^>", ">>", "^^", "LA", "LO", "!!", "!!SF", "HY", "P0", "PT", "P0LS", "E1"})


def _is_polars_df(df: Any) -> bool:
    return type(df).__module__.startswith("polars")


def _detect_fst_storage(path: Path) -> str:
    try:
        container_mod = importlib.import_module("boreal.io.fst.container")
        kind = container_mod.detect_container(path)
        if kind == container_mod.ContainerKind.RSF_STDF:
            return "rsf"
    except Exception:
        pass
    return "xdf"


def attach_tzo_fst(
    in_path: str | Path,
    out_path: str | Path,
    *,
    storage: str = "auto",
    pack: str = "source",
    units: UnitsName = "hours",
    name: str = "TZO",
    overwrite: bool = False,
    valid_time: Any = None,
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> int:
    """Read an FST file (XDF or RSF), attach ``TZO``, and write out via ``boreal.io``."""
    boreal_io = importlib.import_module("boreal.io")
    src = Path(in_path).resolve()
    dst = Path(out_path).resolve()
    out_storage = _detect_fst_storage(src) if storage == "auto" else storage

    opened = boreal_io.open_fst(src, chunks=False)
    cubes = opened if isinstance(opened, list) else [opened]
    out_cubes = []
    for ds in cubes:
        try:
            out_cubes.append(
                attach_tzo(
                    ds,
                    valid_time=valid_time,
                    name=name,
                    units=units,
                    chunks=None,
                    asset=asset,
                    backend=backend,
                )
            )
        except ValueError:
            out_cubes.append(ds)

    payload: Any = out_cubes[0] if len(out_cubes) == 1 else out_cubes
    return int(
        boreal_io.write_fst(
            payload,
            dst,
            storage=out_storage,
            pack=pack,
            overwrite=overwrite,
            validate=False,
        )
    )


def _decode_row_datetime(row: dict[str, Any]) -> datetime | None:
    if "date_of_validity" in row and row["date_of_validity"] is not None:
        val = row["date_of_validity"]
        if isinstance(val, datetime):
            return val.astimezone(UTC) if val.tzinfo is not None else val.replace(tzinfo=UTC)
        try:
            ts = pd.to_datetime(val, errors="coerce")
            if not pd.isna(ts):
                dt = ts.to_pydatetime()
                return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except Exception:
            pass
    if "datev" in row and row["datev"] is not None:
        try:
            dates_mod = importlib.import_module("boreal.io.fst.dates")
            tdate, _ = dates_mod._stamp_to_true(int(row["datev"]))
            return datetime(1980, 1, 1, tzinfo=UTC) + timedelta(seconds=int(tdate) * 5)
        except Exception:
            pass
    return None


def _attach_tzo_fst_records_df(
    pdf: pd.DataFrame,
    *,
    is_polars: bool,
    valid_time: Any,
    units: UnitsName,
    asset: TzAsset,
    backend: BackendName,
) -> Any:
    """Append ``TZO`` record rows to a ``boreal.io.scan()`` FST record DataFrame."""
    boreal_io = importlib.import_module("boreal.io")
    data_rows = pdf[~pdf["nomvar"].astype(str).str.strip().isin(_FST_META_NOMVARS)]
    if data_rows.empty:
        return importlib.import_module("polars").from_pandas(pdf) if is_polars else pdf.copy()

    # Cache open_fst lat/lon meshes per (path, grid_sig)
    grid_zone_cache: dict[tuple[Any, ...], np.ndarray] = {}
    new_rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()

    for _, row_s in data_rows.iterrows():
        row = row_s.to_dict()
        gkey = (
            str(row.get("path", "")),
            str(row.get("grtyp", "")),
            int(row.get("ni", 0)),
            int(row.get("nj", 0)),
            int(row.get("ig1", 0)),
            int(row.get("ig2", 0)),
            int(row.get("ig3", 0)),
            int(row.get("ig4", 0)),
        )
        tkey = (
            gkey,
            int(row.get("datev", 0)),
            int(row.get("dateo", 0)),
            int(row.get("npas", 0)),
            int(row.get("deet", 0)),
        )
        if tkey in seen_keys:
            continue
        seen_keys.add(tkey)

        zidx = grid_zone_cache.get(gkey)
        if zidx is None:
            src_path = row.get("path")
            if src_path and Path(str(src_path)).is_file():
                opened = boreal_io.open_fst(str(src_path), chunks=False)
                cubes = opened if isinstance(opened, list) else [opened]
                for ds in cubes:
                    try:
                        lat, lon, _, _ = _extract_lonlat(ds)
                    except Exception:
                        continue
                    if lat.shape == (int(row["nj"]), int(row["ni"])) or lat.shape == (int(row["ni"]), int(row["nj"])):
                        zidx = lookup_zones(lat, lon, asset=asset, backend=backend)
                        break
            if zidx is None:
                continue
            grid_zone_cache[gkey] = zidx

        dt = _decode_row_datetime(row)
        if dt is None:
            if valid_time is None:
                raise ValueError("Cannot resolve valid_time for FST record row; pass valid_time=...")
            dt = valid_time

        tzo_2d = offsets_from_zones(zidx, dt, units=units, asset=asset, backend=backend)
        tzo_rec = dict(row)
        tzo_rec["nomvar"] = "TZO"
        tzo_rec["typvar"] = "P"
        tzo_rec["ip1"] = 0
        tzo_rec["ip3"] = 0
        tzo_rec["datyp"] = 1
        tzo_rec["nbits"] = 16
        tzo_rec["d"] = np.ascontiguousarray(tzo_2d.T if tzo_2d.shape == (int(row["nj"]), int(row["ni"])) else tzo_2d)
        new_rows.append(tzo_rec)

    if not new_rows:
        out_pdf = pdf.copy()
    else:
        out_pdf = pd.concat([pdf, pd.DataFrame(new_rows)], ignore_index=True)

    if is_polars:
        pl = importlib.import_module("polars")
        if "d" in out_pdf.columns:
            pl_df = pl.from_pandas(out_pdf.drop(columns=["d"]))
            return pl_df.with_columns(pl.Series("d", out_pdf["d"].tolist(), dtype=pl.Object))
        return pl.from_pandas(out_pdf)
    return out_pdf


def _offsets_for_points_with_times(
    zidx: np.ndarray,
    raw_times: Any,
    *,
    units: UnitsName,
    asset: TzAsset,
    backend: BackendName,
) -> np.ndarray:
    if raw_times is None:
        raise ValueError("valid_time or time_col is required")
    n = zidx.size
    out_dtype = np.float32 if units == "hours" else np.int16
    out = np.empty(n, dtype=out_dtype)
    if np.ndim(raw_times) == 0 or isinstance(raw_times, (str, datetime)):
        return offsets_from_zones(zidx, raw_times, units=units, asset=asset, backend=backend)

    # Group by unique timestamp so Mojo gather runs once per unique timestamp.
    time_arr = np.asarray(raw_times)
    uniq_vals, inv = np.unique(time_arr, return_inverse=True)
    for u_i, tval in enumerate(uniq_vals):
        mask = inv == u_i
        out[mask] = offsets_from_zones(zidx[mask], tval, units=units, asset=asset, backend=backend)
    return out


def attach_tzo_dataframe(
    df: Any,
    *,
    valid_time: Any = None,
    lat_col: str | None = None,
    lon_col: str | None = None,
    time_col: str | None = None,
    col_name: str = "TimeZoneOffset",
    tzid_col: str | None = None,
    units: UnitsName = "hours",
    asset: TzAsset | str | Path | None = None,
    backend: BackendName = "auto",
) -> Any:
    """Attach ``TimeZoneOffset`` to a Pandas or Polars DataFrame (FST record-table or point table)."""
    tz_asset = _resolve_asset(asset)
    is_polars = _is_polars_df(df)
    cols = set(df.columns)

    # Mode A: boreal-io FST record-table DataFrame
    if {"nomvar", "grtyp", "ni", "nj"}.issubset(cols) and lat_col is None and lon_col is None:
        pdf = df.to_pandas() if is_polars else df
        return _attach_tzo_fst_records_df(
            pdf,
            is_polars=is_polars,
            valid_time=valid_time,
            units=units,
            asset=tz_asset,
            backend=backend,
        )

    # Mode B: Tabular point DataFrame
    if lat_col is None:
        for cand in ("lat", "latitude", "LAT"):
            if cand in cols:
                lat_col = cand
                break
    if lon_col is None:
        for cand in ("lon", "longitude", "LON"):
            if cand in cols:
                lon_col = cand
                break
    if lat_col is None or lon_col is None:
        raise ValueError("Could not find lat/lon columns in DataFrame; pass lat_col=... and lon_col=...")

    if is_polars:
        lat_arr = df[lat_col].to_numpy()
        lon_arr = df[lon_col].to_numpy()
        raw_times = df[time_col].to_numpy() if time_col is not None else valid_time
    else:
        lat_arr = df[lat_col].to_numpy()
        lon_arr = df[lon_col].to_numpy()
        raw_times = df[time_col].to_numpy() if time_col is not None else valid_time

    zidx = lookup_zones(lat_arr, lon_arr, asset=tz_asset, backend=backend)
    offs = _offsets_for_points_with_times(zidx, raw_times, units=units, asset=tz_asset, backend=backend)

    if is_polars:
        pl = importlib.import_module("polars")
        out_df = df.with_columns(pl.Series(name=col_name, values=offs))
        if tzid_col is not None:
            names = tz_asset.zone_names
            tzids = [names[int(z)] if 0 <= int(z) < len(names) else None for z in zidx]
            out_df = out_df.with_columns(pl.Series(name=tzid_col, values=tzids))
        return out_df

    out_pdf = df.copy()
    out_pdf[col_name] = offs
    if tzid_col is not None:
        names = tz_asset.zone_names
        out_pdf[tzid_col] = [names[int(z)] if 0 <= int(z) < len(names) else None for z in zidx]
    return out_pdf
