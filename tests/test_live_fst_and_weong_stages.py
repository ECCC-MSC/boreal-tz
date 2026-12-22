"""Live HPC tests against real FST suites, all 19 weong2zarr-lib grid caches, and VOF Zarr."""

from __future__ import annotations

import glob
import os
from pathlib import Path

import numpy as np
import pytest
import xarray as xr

from boreal.tz import attach_tzo, attach_tzo_fst, lookup_zones

pytestmark = [pytest.mark.live, pytest.mark.asset]

WEONG_GRID_CACHE_DIR = Path(os.environ.get("WEONG_GRID_CACHE_DIR", ".no-weong-grid-cache"))
VOF_ZARR_PATH = Path(os.environ.get("VOF_ZARR_PATH", ".no-vof-zarr"))
_OPS_ROOT = Path(os.environ.get("CMC_OPS_SUITES_ROOT", ".no-ops-root"))

LIVE_FST_DIRS = {
    "hrdps": _OPS_ROOT / "hrdps_national/n1/gridpt.usr/prog/diag",
    "gdps_g0": _OPS_ROOT / "gdps/g0/gridpt.usr/prog/diag",
    "gdps_g1": _OPS_ROOT / "gdps/g1/gridpt.usr/prog/diag",
    "geps_e1": _OPS_ROOT / "geps/e1/gridpt.usr/prog/sampling",
    "raqdps": _OPS_ROOT / "raqdps/aq/gridpt/prog/machdiag",
}


def test_all_19_weong2zarr_grid_caches() -> None:
    if not WEONG_GRID_CACHE_DIR.is_dir():
        pytest.skip("weong2zarr-lib grid_cache directory not present")

    zips = sorted(glob.glob(str(WEONG_GRID_CACHE_DIR / "*.zarr.zip")))
    assert len(zips) >= 15

    for zp in zips:
        with xr.open_zarr(zp) as ds:
            zidx = lookup_zones(
                ds["lat"].values if ds["lat"].ndim == 2 else np.meshgrid(ds["lon"].values, ds["lat"].values)[1],
                ds["lon"].values if ds["lon"].ndim == 2 else np.meshgrid(ds["lon"].values, ds["lat"].values)[0],
            )
            assert np.all(zidx >= 0), f"Unassigned points in {Path(zp).name}"

            out = attach_tzo(ds, valid_time="2026-07-15T12:00Z", name="TimeZoneOffset")
            assert "TimeZoneOffset" in out.data_vars
            assert not np.any(np.isnan(out["TimeZoneOffset"].values)), Path(zp).name


def test_live_vof_zarr_lazy_dask_attach() -> None:
    if not VOF_ZARR_PATH.is_dir():
        pytest.skip("Sample VOF Zarr cube not present")

    ds = xr.open_zarr(VOF_ZARR_PATH)
    out = attach_tzo(ds, name="TimeZoneOffset")
    da = out["TimeZoneOffset"]
    assert da.dims == ("time", "rlat", "rlon")
    assert da.shape[0] == 145
    assert da.chunks is not None
    assert da.attrs["grid_mapping"] == "rotated_pole_grid"
    assert da.attrs["coordinates"] == "lat lon"
    # Materialize a single timestep slice lazily to verify values without 1.9 GB alloc
    sl = da.isel(time=0).compute()
    assert not np.any(np.isnan(sl.values))


@pytest.mark.io
def test_live_operational_fst_files_and_roundtrips(tmp_path: Path) -> None:
    boreal_io = pytest.importorskip("boreal.io")

    found_any = False
    for name, fdir in LIVE_FST_DIRS.items():
        if not fdir.is_dir():
            continue
        files = sorted(p for p in fdir.iterdir() if p.is_file() and not p.name.startswith("."))
        if not files:
            continue
        found_any = True
        fst_file = files[0]
        opened = boreal_io.open_fst(fst_file, chunks=False)
        cubes = opened if isinstance(opened, list) else [opened]
        attached_any = False
        for cube in cubes[:1]:
            if not any(v in cube.coords or v in cube.data_vars for v in ("lat", "latitude")):
                continue
            out = attach_tzo(cube, name="TZO")
            assert "TZO" in out.data_vars
            assert not np.any(np.isnan(out["TZO"].values)), f"NaN TZO on live {name}: {fst_file}"
            attached_any = True
        assert attached_any, f"No grid cube attached on {fst_file}"

        # Test direct RSF write on raqdps (compact 638x768 grid)
        if name == "raqdps":
            out_rsf = tmp_path / f"{name}_tzo_rsf.fst"
            attach_tzo_fst(fst_file, out_rsf, storage="rsf", pack="ieee", overwrite=True)
            assert out_rsf.is_file() and out_rsf.stat().st_size > 0

    if not found_any:
        pytest.skip("No live CMC_OPS_SUITES_ROOT FST files accessible")
