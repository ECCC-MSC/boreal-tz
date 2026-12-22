"""Test boreal-tz across all aether.Grid types (L, G, A, B, N, S, E, Z, U, Y)."""

from __future__ import annotations

import numpy as np
import pytest

from boreal.tz import attach_tzo, lookup_zones, offsets_from_zones, timezone_offset

pytestmark = pytest.mark.asset


def _build_aether_grids():
    aether_grid = pytest.importorskip("aether.grid")
    Grid = aether_grid.Grid

    grids: dict[str, object] = {}

    # 1. L (regular lat-lon via from_lonlat)
    grids["L"] = Grid.from_lonlat(
        lon=np.linspace(-130.0, -52.0, 16),
        lat=np.linspace(42.0, 55.0, 12),
        grtyp="L",
    )

    # 2. G, A, B (global lat-lon variants)
    grids["G"] = Grid.from_lonlat(
        lon=np.linspace(0.0, 355.0, 24),
        lat=np.linspace(-88.0, 88.0, 18),
        grtyp="G",
    )
    grids["A"] = Grid.from_lonlat(
        lon=np.linspace(-180.0, 170.0, 18),
        lat=np.linspace(-85.0, 85.0, 12),
        grtyp="A",
    )
    grids["B"] = Grid.from_lonlat(
        lon=np.linspace(0.0, 360.0, 19),
        lat=np.linspace(-90.0, 90.0, 13),
        grtyp="B",
    )

    # 3. N & S (Northern / Southern polar stereographic via from_rpn)
    grids["N"] = Grid.from_rpn("N", 20, 20, ig1=1000, ig2=1000, ig3=500, ig4=2100)
    grids["S"] = Grid.from_rpn("S", 20, 20, ig1=1000, ig2=1000, ig3=500, ig4=2100)

    # 4. E (rotated lat-lon) and Z (curvilinear with >>/^^ axes)
    rlon = np.linspace(-20.0, 20.0, 16)
    rlat = np.linspace(-15.0, 15.0, 12)
    grids["E"] = Grid.from_rpn("E", rlon.size, rlat.size, ax=rlon, ay=rlat, ig1=900, ig2=1800, ig3=43200, ig4=43200)
    grids["Z"] = Grid.from_lonlat(
        lon=grids["E"].lon,
        lat=grids["E"].lat,
        grtyp="Z",
        grref="E",
        xlat1=0.0,
        xlon1=180.0,
        xlat2=45.0,
        xlon2=260.0,
    )

    # 5. U (Yin-Yang supergrid)
    yin = grids["E"]
    yang = Grid.from_rpn("E", rlon.size, rlat.size, ax=rlon, ay=rlat, ig1=900, ig2=1800, ig3=0, ig4=43200)
    grids["U"] = Grid(
        np.vstack([yin.lon, yang.lon]),
        np.vstack([yin.lat, yang.lat]),
        grtyp="U",
        attrs={"yin_ny": yin.shape[0]},
    )

    # 6. Y (arbitrary curvilinear)
    lon_y, lat_y = np.meshgrid(np.linspace(-120.0, -60.0, 10), np.linspace(43.0, 62.0, 8))
    grids["Y"] = Grid.from_lonlat(lon=lon_y, lat=lat_y, grtyp="Y")

    return grids


def test_all_aether_grid_types_zero_unassigned() -> None:
    grids = _build_aether_grids()
    for grtyp, grid in grids.items():
        zidx_64 = lookup_zones(grid.lat, grid.lon)
        assert zidx_64.shape == grid.lat.shape, grtyp
        assert np.all(zidx_64 >= 0), f"Unassigned cells on aether grid {grtyp}"

        zidx_32 = lookup_zones(grid.lat.astype(np.float32), grid.lon.astype(np.float32))
        np.testing.assert_array_equal(zidx_32, zidx_64)

        da = timezone_offset(grid, valid_time="2026-07-15T12:00Z")
        assert da.shape == grid.lat.shape
        assert not np.any(np.isnan(da.values))

        ds = grid.to_dataset()
        ds["TT"] = (("y", "x"), np.full(grid.shape, 275.0, dtype=np.float32))
        out = attach_tzo(ds, valid_time=["2026-01-15T12:00Z", "2026-07-15T12:00Z"])
        assert out["TZO"].dims == ("time", "y", "x")
        assert out["TZO"].attrs["fst_nomvar"] == "TZO"
        assert not np.any(np.isnan(out["TZO"].values))


def test_float32_vs_float64_offsets_consistency() -> None:
    lat = np.array([45.5017, 47.5615, 50.4452, 49.2827], dtype=np.float32)
    lon = np.array([-73.5673, -52.7126, -104.6189, -123.1207], dtype=np.float32)
    z32 = lookup_zones(lat, lon, backend="mojo")
    z64 = lookup_zones(lat.astype(np.float64), lon.astype(np.float64), backend="mojo")
    np.testing.assert_array_equal(z32, z64)
    offs = offsets_from_zones(z32, "2026-01-15T12:00Z")
    assert offs.tolist() == [-5.0, -3.5, -6.0, -8.0]


def test_3d_yin_yang_panel_dataset() -> None:
    import xarray as xr

    rlon = np.linspace(-20.0, 20.0, 16)
    rlat = np.linspace(-15.0, 15.0, 12)
    lon2d, lat2d = np.meshgrid(rlon, rlat)
    lat3d = np.stack([lat2d + 45.0, lat2d - 45.0], axis=0).astype(np.float32)
    lon3d = np.stack([lon2d - 75.0, lon2d + 105.0], axis=0).astype(np.float32)
    ds = xr.Dataset(
        data_vars={"TT": (("panel", "y", "x"), np.full((2, 12, 16), 275.0, dtype=np.float32))},
        coords={
            "lat": (("panel", "y", "x"), lat3d),
            "lon": (("panel", "y", "x"), lon3d),
        },
    )
    out = attach_tzo(ds, valid_time="2026-07-15T12:00Z")
    assert out["TZO"].dims == ("panel", "y", "x")
    assert out["TZO"].shape == (2, 12, 16)
    assert not np.any(np.isnan(out["TZO"].values))
