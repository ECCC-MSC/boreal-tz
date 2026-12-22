"""Tests for BTZBIN01 format, mmap loading, holes, and NRCan priority."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Polygon

from boreal.tz.compiler import build_asset_from_polygons
from boreal.tz.core import lookup_zones, offsets_from_zones
from boreal.tz.format import load_tzbin

pytestmark = pytest.mark.unit


def test_synthetic_priority_and_hole_roundtrip(tmp_path: Path) -> None:
    # Outer TBB-like polygon (tier=1): [-10, 10] x [-10, 10] -> Etc/UTC
    tbb_outer = Polygon([(-10, -10), (10, -10), (10, 10), (-10, 10)])
    # Priority-0 NRCan-like polygon (tier=0) with a hole:
    # Outer [-4, 4] x [-4, 4] -> America/Toronto, hole [-1, 1] x [-1, 1]
    nrcan_with_hole = Polygon(
        [(-4, -4), (4, -4), (4, 4), (-4, 4)],
        holes=[[(-1, -1), (1, -1), (1, 1), (-1, 1)]],
    )

    tzbin = tmp_path / "synthetic.tzbin"
    build_asset_from_polygons(
        [
            ("America/Toronto", 0, nrcan_with_hole),
            ("Etc/UTC", 1, tbb_outer),
        ],
        tzbin,
        coarse_nx=36,
        coarse_ny=18,
        sub_div=10,
        simplify_tol=0.0,
    )

    asset = load_tzbin(tzbin)
    try:
        assert asset.zone_names == ("America/Toronto", "Etc/UTC")
        # (lat, lon):
        # 1) (2.0, 2.0) -> inside NRCan ring (tier 0 wins over TBB) -> America/Toronto (0)
        # 2) (0.0, 0.0) -> inside NRCan hole -> falls through to TBB -> Etc/UTC (1)
        # 3) (8.0, 8.0) -> outside NRCan, inside TBB -> Etc/UTC (1)
        # 4) (30.0, 30.0) -> outside all -> -1
        lats = np.array([2.0, 0.0, 8.0, 30.0])
        lons = np.array([2.0, 0.0, 8.0, 30.0])

        for backend in ("python", "mojo"):
            z = lookup_zones(lats, lons, asset=asset, backend=backend)
            assert z.tolist() == [0, 1, 1, -1]

            off_winter = offsets_from_zones(z, "2026-01-15T12:00Z", units="hours", asset=asset, backend=backend)
            assert off_winter[0] == pytest.approx(-5.0)
            assert off_winter[1] == pytest.approx(0.0)
            assert off_winter[2] == pytest.approx(0.0)
            assert np.isnan(off_winter[3])

            off_summer = offsets_from_zones(z, "2026-07-15T12:00Z", units="minutes", asset=asset, backend=backend)
            assert off_summer.tolist() == [-240, 0, 0, -32768]
    finally:
        asset.close()
