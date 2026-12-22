"""Tests for GeoParquet (Points + Polygons), Pandas/Polars DataFrames, XDF/RSF FST, and Dask/Zarr stages."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import shapely
import xarray as xr
from shapely.geometry import Point, box

from boreal.tz import (
    attach_tzo,
    attach_tzo_dataframe,
    attach_tzo_fst,
    attach_tzo_geoparquet,
)

pytestmark = pytest.mark.asset


def test_geoparquet_points_and_polygons_roundtrip(tmp_path: Path) -> None:
    # Mix Points, Polygons (grid cells), and a None geometry across DST boundary
    geoms = [
        Point(-73.5673, 45.5017),  # Montreal -> -5 / -4
        Point(-52.7126, 47.5615),  # St. John's -> -3.5 / -2.5
        box(-105.0, 50.0, -104.0, 51.0),  # Regina cell -> -6 / -6
        None,
    ]
    wkbs = [shapely.to_wkb(g) if g is not None else None for g in geoms]
    geo_meta = b'{"version":"1.1.0","primary_column":"geometry","columns":{"geometry":{"encoding":"WKB"}}}'
    tbl = pa.table(
        {
            "id": pa.array([1, 2, 3, 4], type=pa.int32()),
            "valid_time": pa.array(
                ["2026-01-15T12:00Z", "2026-07-15T12:00Z", "2026-07-15T12:00Z", "2026-01-15T12:00Z"],
                type=pa.string(),
            ),
            "geometry": pa.array(wkbs, type=pa.binary()),
        },
        metadata={"geo": geo_meta},
    )
    in_pq = tmp_path / "in.parquet"
    out_pq = tmp_path / "out.parquet"
    pq.write_table(tbl, in_pq)

    attach_tzo_geoparquet(in_pq, out_pq, time_col="valid_time", tzid_col="tzid")
    res = pq.read_table(out_pq)
    assert res.schema.metadata[b"geo"] == geo_meta
    vals = res["TimeZoneOffset"].to_pylist()
    assert vals[0] == pytest.approx(-5.0)
    assert vals[1] == pytest.approx(-2.5)
    assert vals[2] == pytest.approx(-6.0)
    assert np.isnan(vals[3])
    assert res["tzid"].to_pylist() == ["America/Toronto", "America/St_Johns", "America/Regina", None]


def test_pandas_and_polars_point_dataframes() -> None:
    pdf = pd.DataFrame(
        {
            "lat": [45.5017, 47.5615, 50.4452],
            "lon": [-73.5673, -52.7126, -104.6189],
            "valid_time": ["2026-01-15T12:00Z", "2026-01-15T12:00Z", "2026-07-15T12:00Z"],
        }
    )
    out_pdf = attach_tzo_dataframe(pdf, time_col="valid_time", tzid_col="tzid")
    assert isinstance(out_pdf, pd.DataFrame)
    assert out_pdf["TimeZoneOffset"].tolist() == pytest.approx([-5.0, -3.5, -6.0])
    assert out_pdf["tzid"].tolist() == ["America/Toronto", "America/St_Johns", "America/Regina"]

    pl = pytest.importorskip("polars")
    pldf = pl.from_pandas(pdf)
    out_pl = attach_tzo_dataframe(pldf, time_col="valid_time", tzid_col="tzid")
    assert isinstance(out_pl, pl.DataFrame)
    assert out_pl["TimeZoneOffset"].to_list() == pytest.approx([-5.0, -3.5, -6.0])


@pytest.mark.io
def test_fst_xdf_and_rsf_roundtrips_and_scan_df(tmp_path: Path) -> None:
    boreal_io = pytest.importorskip("boreal.io")

    lats = np.linspace(43.0, 52.0, 6, dtype=np.float32)
    lons = np.linspace(-80.0, -52.0, 8, dtype=np.float32)
    times = pd.date_range("2026-01-15T00:00Z", periods=2, freq="6h").tz_localize(None)
    tt = np.linspace(265.0, 275.0, 2 * lats.size * lons.size, dtype=np.float32).reshape(2, lats.size, lons.size)

    ds = xr.Dataset(
        data_vars={
            "TT": (
                ("time", "lat", "lon"),
                tt,
                {
                    "units": "K",
                    "fst_nomvar": "TT",
                    "fst_typvar": "P",
                    "fst_grtyp": "L",
                    "fst_ig1": 0,
                    "fst_ig2": 0,
                    "fst_ig3": 0,
                    "fst_ig4": 0,
                    "fst_datyp": 1,
                    "fst_nbits": 16,
                    "fst_ip1": 0,
                    "fst_etiket": "TEST",
                },
            )
        },
        coords={
            "time": times,
            "lat": ("lat", lats, {"units": "degrees_north"}),
            "lon": ("lon", lons, {"units": "degrees_east"}),
        },
        attrs={"grtyp": "L"},
    )

    xdf_in = tmp_path / "in_xdf.fst"
    boreal_io.write_fst(ds, xdf_in, storage="xdf")

    xdf_out = tmp_path / "out_xdf.fst"
    rsf_out = tmp_path / "out_rsf.fst"
    attach_tzo_fst(xdf_in, xdf_out, storage="xdf")
    attach_tzo_fst(xdf_in, rsf_out, storage="rsf", pack="ieee")

    reopened = boreal_io.open_fst(xdf_out, chunks=False)
    merged = xr.merge(reopened) if isinstance(reopened, list) else reopened
    assert "TZO" in merged.data_vars
    assert merged["TZO"].squeeze(drop=True).shape == (2, 6, 8)

    rsf_idx = boreal_io.scan(rsf_out)
    assert "TZO" in {str(r["nomvar"]).strip() for r in rsf_idx.rows}

    # Test boreal.io.scan -> Pandas & Polars DataFrame -> attach_tzo_dataframe
    scan_pdf = boreal_io.scan(xdf_in, decode="full").to_pandas()
    scan_pdf["path"] = str(xdf_in)
    tzo_pdf = attach_tzo_dataframe(scan_pdf)
    assert "TZO" in set(tzo_pdf["nomvar"].astype(str).str.strip())

    pl = pytest.importorskip("polars")
    scan_pl = pl.from_pandas(scan_pdf)
    tzo_pl = attach_tzo_dataframe(scan_pl)
    assert "TZO" in set(tzo_pl["nomvar"].to_list())


def test_dask_chunked_zarr_and_multistage_grid_transforms(tmp_path: Path) -> None:
    pytest.importorskip("dask")
    pytest.importorskip("zarr")
    # Stage 1: Raw [0, 360) global grid (Dask-chunked)
    lats = np.linspace(-60.0, 70.0, 14, dtype=np.float32)
    lons_360 = np.linspace(0.0, 350.0, 18, dtype=np.float32)
    times = pd.date_range("2026-07-15T00:00Z", periods=4, freq="6h").tz_localize(None)
    ds_raw = xr.Dataset(
        data_vars={
            "AirTemp": (
                ("time", "lat", "lon"),
                np.full((4, 14, 18), 285.0, dtype=np.float32),
                {"units": "K", "grid_mapping": "latitude_longitude_grid"},
            )
        },
        coords={
            "time": times,
            "lat": ("lat", lats),
            "lon": ("lon", lons_360),
            "latitude_longitude_grid": xr.DataArray(np.int8(0)),
        },
    ).chunk({"time": 2, "lat": 7, "lon": 9})

    ds_s1 = attach_tzo(ds_raw, name="TimeZoneOffset")
    assert ds_s1["TimeZoneOffset"].chunks is not None
    assert ds_s1["TimeZoneOffset"].attrs["opendata_name"] == "TimeZoneOffset"
    assert ds_s1["TimeZoneOffset"].attrs["grid_mapping"] == "latitude_longitude_grid"

    # Stage 2: Recenter to [-180, 180) and crop to Canada, recompute TimeZoneOffset
    lon_180 = ((ds_s1["lon"].values + 180.0) % 360.0) - 180.0
    ds_recentered = ds_s1.assign_coords(lon=("lon", lon_180)).sortby("lon")
    ds_cropped = ds_recentered.sel(lat=slice(42.0, 70.0), lon=slice(-140.0, -50.0))
    ds_s2 = attach_tzo(ds_cropped, name="TimeZoneOffset")

    # Stage 3: Write Zarr and reopen cleanly
    zarr_path = tmp_path / "stage2.zarr"
    ds_s2.to_zarr(zarr_path)
    reopened = xr.open_zarr(zarr_path)
    assert "TimeZoneOffset" in reopened.data_vars
    vals = reopened["TimeZoneOffset"].values
    assert not np.any(np.isnan(vals))
