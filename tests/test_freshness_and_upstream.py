"""Tests for offline freshness warnings and upstream drift detection."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from shapely.geometry import Polygon

from boreal.tz import upstream
from boreal.tz.compiler import build_asset_from_polygons
from boreal.tz.format import load_tzbin

pytestmark = pytest.mark.unit


def test_freshness_warns_when_asset_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tzbin = tmp_path / "old.tzbin"
    build_asset_from_polygons(
        [("America/Toronto", 0, Polygon([(-80, 40), (-70, 40), (-70, 50), (-80, 50)]))],
        tzbin,
        meta={"built_at": "2020-01-01T00:00:00Z"},
        coarse_nx=18,
        coarse_ny=9,
        sub_div=2,
        simplify_tol=0.0,
    )
    monkeypatch.setenv("BOREAL_TZ_MAX_AGE_DAYS", "30")
    asset = load_tzbin(tzbin)
    try:
        with caplog.at_level(logging.WARNING):
            warns = asset.check_freshness(force=True)
        assert len(warns) == 1
        assert "days old" in warns[0]
    finally:
        asset.close()


def test_check_upstream_detects_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = tmp_path / "tz_asset_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "tbb_release": "2026f",
                "tbb_published_at": "2026-11-01T03:58:16Z",
                "nrcan_author": "NRCan 2025",
                "nrcan_comments_sha256": "abc",
                "nrcan_feature_hash": "def",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        upstream,
        "fetch_tbb_latest",
        lambda **_: {
            "tbb_release": "2027a",
            "tbb_published_at": "2027-01-10T00:00:00Z",
            "tbb_asset": "timezones-with-oceans.geojson.zip",
            "tbb_asset_size": 123,
            "tbb_download_url": "https://example.invalid/tbb.zip",
        },
    )
    monkeypatch.setattr(
        upstream,
        "fetch_nrcan_meta",
        lambda **_: {
            "nrcan_title": "Time zones in Canada",
            "nrcan_author": "NRCan 2025",
            "nrcan_comments_sha256": "abc",
            "nrcan_feature_hash": "def",
            "nrcan_layer0_count": 6,
            "nrcan_layer1_count": 6,
        },
    )

    rep = upstream.check_upstream(manifest)
    assert rep["up_to_date"] is False
    assert any("tbb_release" in c for c in rep["changes"])
