"""Xarray, NetCDF, Arrow/Parquet, and boreal-io FST round-trip tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import xarray as xr

from boreal.tz import attach_tzo, lookup_zones, offsets_from_zones, timezone_offset

pytestmark = pytest.mark.asset


def _make_curvilinear_ds() -> xr.Dataset:
    ny, nx = 4, 5
    lats_1d = np.array([43.6532, 45.5017, 47.5615, 50.4452])  # Toronto, Montreal, St John's, Regina
    lons_1d = np.array([-79.3832, -73.5673, -52.7126, -104.6189, -123.1207])
    lon2d, lat2d = np.meshgrid(lons_1d, lats_1d, indexing="xy")
    # Put exact city coords along diagonal for easy verification
    for i in range(ny):
        lat2d[i, i] = lats_1d[i]
        lon2d[i, i] = lons_1d[i]

    times = pd.date_range("2026-01-15T00:00Z", periods=2, freq="6h").tz_localize(None)
    tt = np.full((2, ny, nx), 268.15, dtype=np.float32)

    return xr.Dataset(
        data_vars={"TT": (("time", "y", "x"), tt, {"units": "K", "fst_nomvar": "TT"})},
        coords={
            "time": times,
            "lat": (("y", "x"), lat2d, {"units": "degrees_north"}),
            "lon": (("y", "x"), lon2d, {"units": "degrees_east"}),
        },
    )


def test_attach_tzo_time_varying_and_netcdf_roundtrip(tmp_path: Path) -> None:
    ds = _make_curvilinear_ds()
    out = attach_tzo(ds, units="hours")
    assert "TZO" in out.data_vars
    assert out["TZO"].dims == ("time", "y", "x")
    assert out["TZO"].attrs["units"] == "h"
    assert out["TZO"].attrs["opendata_name"] == "TimeZoneOffset"
    # St. John's at [2, 2] -> -3.5
    assert float(out["TZO"].isel(time=0, y=2, x=2)) == pytest.approx(-3.5)

    nc_path = tmp_path / "tzo.nc"
    out.to_netcdf(nc_path)
    with xr.open_dataset(nc_path) as reopened:
        np.testing.assert_allclose(reopened["TZO"].values, out["TZO"].values)


def test_scalar_and_collapse_time() -> None:
    ds = _make_curvilinear_ds()
    da_scalar = timezone_offset(ds, valid_time="2026-07-15T12:00Z")
    assert da_scalar.dims == ("y", "x")
    assert float(da_scalar.isel(y=2, x=2)) == pytest.approx(-2.5)

    da_collapsed = timezone_offset(ds, collapse_time=True)
    assert da_collapsed.dims == ("y", "x")


def test_point_table_parquet_workflow(tmp_path: Path) -> None:
    lats = np.array([45.5017, 47.5615, 50.4452])
    lons = np.array([-73.5673, -52.7126, -104.6189])
    zidx = lookup_zones(lats, lons)
    offs = offsets_from_zones(zidx, "2026-01-15T12:00Z", units="minutes")

    tbl = pa.table({"lat": lats, "lon": lons, "tzo_minutes": offs})
    pq_path = tmp_path / "points.parquet"
    pq.write_table(tbl, pq_path)
    back = pq.read_table(pq_path)
    assert back["tzo_minutes"].to_pylist() == [-300, -210, -360]


@pytest.mark.io
def test_boreal_io_fst_roundtrip(tmp_path: Path) -> None:
    boreal_io = pytest.importorskip("boreal.io")

    # Rectilinear lat-lon grid covering eastern/central Canada
    lats = np.linspace(43.0, 52.0, 6)
    lons = np.linspace(-80.0, -52.0, 8)
    times = pd.date_range("2026-01-15T00:00Z", periods=2, freq="6h").tz_localize(None)
    tt = np.full((2, lats.size, lons.size), 270.0, dtype=np.float32)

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
    out_ds = attach_tzo(ds, units="hours")
    fst_path = tmp_path / "test_tzo.fst"
    boreal_io.write_fst(out_ds, fst_path)

    raw_reopened = boreal_io.open_fst(fst_path, chunks=False)
    reopened = xr.merge(raw_reopened) if isinstance(raw_reopened, list) else raw_reopened
    assert "TZO" in reopened.data_vars
    np.testing.assert_allclose(
        reopened["TZO"].squeeze(drop=True).values,
        out_ds["TZO"].values,
        atol=1e-3,
        rtol=0.0,
    )
