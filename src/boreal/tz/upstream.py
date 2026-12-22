"""Upstream boundary metadata fetcher & drift checker (TBB + NRCan)."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path
from typing import Any

TBB_LATEST_API = "https://api.github.com/repos/evansiroky/timezone-boundary-builder/releases/latest"
TBB_DEFAULT_ASSET = "timezones-with-oceans.geojson.zip"

NRCAN_MAPSERVER_BASE = (
    "https://maps-cartes.services.geo.ca/server_serveur/rest/services/NRCan/Time_Zones_Canada_en/MapServer"
)


def _urlopen_json(url: str, *, timeout: float = 30.0) -> Any:
    headers = {"User-Agent": "boreal-tz/1.0"}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_tbb_latest(asset_name: str = TBB_DEFAULT_ASSET, *, timeout: float = 30.0) -> dict[str, Any]:
    """Query GitHub Releases API for the latest timezone-boundary-builder release."""
    data = _urlopen_json(TBB_LATEST_API, timeout=timeout)
    tag = str(data.get("tag_name", ""))
    published_at = str(data.get("published_at", ""))
    download_url = ""
    asset_size = 0
    for asset in data.get("assets", []):
        if asset.get("name") == asset_name:
            download_url = str(asset.get("browser_download_url", ""))
            asset_size = int(asset.get("size", 0))
            break
    if not download_url:
        raise RuntimeError(f"TBB asset {asset_name!r} not found in release {tag!r}")
    return {
        "tbb_release": tag,
        "tbb_published_at": published_at,
        "tbb_asset": asset_name,
        "tbb_asset_size": asset_size,
        "tbb_download_url": download_url,
    }


def fetch_nrcan_meta(*, timeout: float = 30.0) -> dict[str, Any]:
    """Query NRCan Time_Zones_Canada_en MapServer metadata & layer attribute hashes."""
    root = _urlopen_json(f"{NRCAN_MAPSERVER_BASE}?f=json", timeout=timeout)
    layer0 = _urlopen_json(
        f"{NRCAN_MAPSERVER_BASE}/0/query?where=1%3D1&outFields=*&returnGeometry=false&f=json",
        timeout=timeout,
    )
    layer1 = _urlopen_json(
        f"{NRCAN_MAPSERVER_BASE}/1/query?where=1%3D1&outFields=*&returnGeometry=false&f=json",
        timeout=timeout,
    )

    doc_info = root.get("documentInfo") or {}
    comments = str(doc_info.get("Comments", ""))
    comments_sha256 = hashlib.sha256(comments.encode("utf-8")).hexdigest()

    l0_attrs = sorted(
        (f.get("attributes") or {} for f in layer0.get("features", [])),
        key=lambda a: str(a.get("OBJECTID", "")),
    )
    l1_attrs = sorted(
        (f.get("attributes") or {} for f in layer1.get("features", [])),
        key=lambda a: str(a.get("OBJECTID", "")),
    )
    sig_payload = json.dumps(
        {
            "doc_info": doc_info,
            "full_extent": root.get("fullExtent"),
            "layer0": l0_attrs,
            "layer1": l1_attrs,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    feature_hash = hashlib.sha256(sig_payload).hexdigest()

    return {
        "nrcan_title": str(doc_info.get("Title", "Time zones in Canada")),
        "nrcan_author": str(doc_info.get("Author", "")),
        "nrcan_comments_sha256": comments_sha256,
        "nrcan_feature_hash": feature_hash,
        "nrcan_layer0_count": len(l0_attrs),
        "nrcan_layer1_count": len(l1_attrs),
    }


def check_upstream(
    manifest_path: str | Path | None = None,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Compare live TBB + NRCan upstream metadata against local ``tz_asset_manifest.json``."""
    if manifest_path is None:
        manifest_path = Path(__file__).resolve().parent / "data" / "tz_asset_manifest.json"
    mpath = Path(manifest_path)
    local: dict[str, Any] = {}
    if mpath.is_file():
        local = json.loads(mpath.read_text(encoding="utf-8"))

    tbb = fetch_tbb_latest(timeout=timeout)
    nrcan = fetch_nrcan_meta(timeout=timeout)
    live = {**tbb, **nrcan}

    changes: list[str] = []
    for key in (
        "tbb_release",
        "tbb_published_at",
        "nrcan_author",
        "nrcan_comments_sha256",
        "nrcan_feature_hash",
    ):
        lv = local.get(key)
        rv = live.get(key)
        if lv != rv:
            changes.append(f"{key}: local={lv!r} -> upstream={rv!r}")

    return {
        "up_to_date": len(changes) == 0,
        "changes": changes,
        "local": local,
        "live": live,
        "proxy": os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or "",
    }
