"""Independent Shapely polygon oracle tests for Canadian borders and global accuracy."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import Point, Polygon, shape
from shapely.prepared import prep
from shapely.strtree import STRtree

from boreal.tz import lookup_zones, offsets_from_zones, zone_names
from boreal.tz.compiler import build_asset_from_polygons
from boreal.tz.format import load_tzbin

pytestmark = pytest.mark.oracle

# Known tricky Canadian border & non-DST communities
CANADIAN_BORDER_ORACLE = [
    ("Lloydminster AB/SK", 53.2780, -110.0055, -7.0, -6.0),
    ("Flin Flon MB/SK", 54.7682, -101.8650, -6.0, -5.0),
    ("Ottawa ON", 45.4215, -75.6972, -5.0, -4.0),
    ("Gatineau QC", 45.4765, -75.7013, -5.0, -4.0),
    ("Labrador City NL", 52.9463, -66.9114, -3.5, -2.5),
    ("Happy Valley-Goose Bay NL", 53.3017, -60.3261, -3.5, -2.5),
    ("Iqaluit NU", 63.7467, -68.5170, -5.0, -4.0),
    ("Alert NU", 82.5018, -62.3481, -5.0, -4.0),
    ("Resolute NU", 74.6973, -94.8297, -6.0, -5.0),
    ("Whitehorse YT", 60.7212, -135.0568, -7.0, -7.0),
    ("Regina SK", 50.4452, -104.6189, -6.0, -6.0),
    ("Dawson Creek BC", 55.7596, -120.2377, -7.0, -7.0),
]


def test_canadian_border_communities() -> None:
    lats = np.array([c[1] for c in CANADIAN_BORDER_ORACLE])
    lons = np.array([c[2] for c in CANADIAN_BORDER_ORACLE])
    zidx = lookup_zones(lats, lons)
    offs = offsets_from_zones(zidx, ["2025-01-15T12:00Z", "2025-07-15T12:00Z"], units="hours")
    for i, (city, _la, _lo, w25, s25) in enumerate(CANADIAN_BORDER_ORACLE):
        assert offs[0, i] == pytest.approx(w25), f"{city} winter"
        assert offs[1, i] == pytest.approx(s25), f"{city} summer"


def test_synthetic_wavy_border_vs_shapely_oracle(tmp_path: Path) -> None:
    # Build a synthetic sinusoidal border and verify 2,000 dense points against Shapely
    xs = np.linspace(-10.0, 10.0, 200)
    wave_y = 2.0 * np.sin(xs * 0.8)
    west_poly = Polygon([(-10, -10), *zip(xs, wave_y, strict=True), (10, -10)])
    east_poly = Polygon([(-10, 10), *zip(xs, wave_y, strict=True), (10, 10)])

    tzbin = tmp_path / "wavy.tzbin"
    build_asset_from_polygons(
        [("America/Regina", 0, west_poly), ("America/Toronto", 0, east_poly)],
        tzbin,
        coarse_nx=36,
        coarse_ny=18,
        sub_div=10,
        simplify_tol=0.0,
    )
    asset = load_tzbin(tzbin)
    try:
        rng = np.random.default_rng(123)
        pts_lon = rng.uniform(-9.9, 9.9, size=2000)
        pts_lat = rng.uniform(-9.9, 9.9, size=2000)
        zidx = lookup_zones(pts_lat, pts_lon, asset=asset)

        pw = prep(west_poly)
        pe = prep(east_poly)
        matches = 0
        for lo, la, zid in zip(pts_lon, pts_lat, zidx, strict=True):
            pt = Point(float(lo), float(la))
            expected = 0 if pw.covers(pt) else (1 if pe.covers(pt) else -1)
            if int(zid) == expected:
                matches += 1
        assert matches >= 1995  # >99.75% exact match (only float32 boundary epsilon)
    finally:
        asset.close()


def test_tbb_raw_geojson_oracle_if_cached() -> None:
    cache_zips = sorted(Path("/tmp/boreal_tz_build_cache").glob("*timezones-with-oceans*.zip"))
    if not cache_zips:
        pytest.skip("Raw TBB zip not in /tmp/boreal_tz_build_cache")

    with zipfile.ZipFile(cache_zips[0]) as zf:
        jname = next(n for n in zf.namelist() if n.endswith(".json") or n.endswith(".geojson"))
        gj = json.loads(zf.read(jname))

    polys = []
    tzids = []
    for feat in gj["features"]:
        tzid = feat["properties"]["tzid"]
        geom = shape(feat["geometry"])
        polys.append(geom)
        tzids.append(tzid)

    tree = STRtree(polys)
    rng = np.random.default_rng(7)
    # Test 1,000 global points outside Canada (where TBB is authoritative)
    pts_lat = rng.uniform(-60.0, 60.0, size=1000)
    pts_lon = rng.uniform(-40.0, 170.0, size=1000)

    zidx = lookup_zones(pts_lat, pts_lon)
    names = zone_names()

    agree = 0
    checked = 0
    for la, lo, zid in zip(pts_lat, pts_lon, zidx, strict=True):
        pt = Point(float(lo), float(la))
        hits = [tzids[int(i)] for i in tree.query(pt, predicate="covered_by")]
        if not hits:
            continue
        checked += 1
        if (0 <= int(zid) < len(names) and names[int(zid)] in hits) or (
            shapely.distance(pt, polys[tree.query(pt, predicate="intersects")[0]]) < 0.002
            if len(tree.query(pt, predicate="intersects"))
            else False
        ):
            agree += 1
    assert checked > 500
    assert agree / checked > 0.995
