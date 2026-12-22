"""Offline compiler for ``boreal_tz.tzbin`` (NRCan priority + global TBB)."""

from __future__ import annotations

import json
import urllib.request
import zipfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from boreal.tz.format import write_tzbin
from boreal.tz.upstream import (
    NRCAN_MAPSERVER_BASE,
    TBB_DEFAULT_ASSET,
    fetch_nrcan_meta,
    fetch_tbb_latest,
)

# Explicit Canadian IANA zones so US border overlaps (e.g. America/Denver) never
# leak into NRCan priority polygons.
_CANADIAN_TZIDS: frozenset[str] = frozenset(
    {
        "America/Vancouver",
        "America/Dawson_Creek",
        "America/Fort_Nelson",
        "America/Creston",
        "America/Whitehorse",
        "America/Dawson",
        "America/Edmonton",
        "America/Yellowknife",
        "America/Inuvik",
        "America/Cambridge_Bay",
        "America/Regina",
        "America/Swift_Current",
        "America/Winnipeg",
        "America/Rankin_Inlet",
        "America/Resolute",
        "America/Rainy_River",
        "America/Atikokan",
        "America/Coral_Harbour",
        "America/Toronto",
        "America/Nipigon",
        "America/Thunder_Bay",
        "America/Iqaluit",
        "America/Pangnirtung",
        "America/Blanc-Sablon",
        "America/Halifax",
        "America/Moncton",
        "America/Glace_Bay",
        "America/Goose_Bay",
        "America/St_Johns",
    }
)

# Canonical fallback for NRCan (std_offset_h, dst_offset_h) slivers outside TBB polygons.
_NRCAN_FALLBACK_TZID: dict[tuple[float, float], str] = {
    (-8.0, -7.0): "America/Vancouver",
    (-7.0, -7.0): "America/Whitehorse",
    (-7.0, -6.0): "America/Edmonton",
    (-6.0, -6.0): "America/Regina",
    (-6.0, -5.0): "America/Winnipeg",
    (-5.0, -5.0): "America/Atikokan",
    (-5.0, -4.0): "America/Toronto",
    (-4.0, -4.0): "America/Blanc-Sablon",
    (-4.0, -3.0): "America/Halifax",
    (-3.5, -2.5): "America/St_Johns",
}

_REF_WINTER_2025 = datetime(2025, 1, 15, 12, 0, tzinfo=UTC)
_REF_SUMMER_2025 = datetime(2025, 7, 15, 12, 0, tzinfo=UTC)


def _offset_pair_2025(tzid: str) -> tuple[float, float] | None:
    try:
        zi = ZoneInfo(tzid)
    except Exception:
        return None
    w = _REF_WINTER_2025.astimezone(zi).utcoffset()
    s = _REF_SUMMER_2025.astimezone(zi).utcoffset()
    if w is None or s is None:
        return None
    return (round(w.total_seconds() / 3600.0, 2), round(s.total_seconds() / 3600.0, 2))


def _download_file(url: str, dest: Path, *, timeout: float = 120.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "boreal-tz-compiler/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    return dest


def _fetch_nrcan_layer_geojson(layer_id: int, *, timeout: float = 60.0) -> dict[str, Any]:
    url = (
        f"{NRCAN_MAPSERVER_BASE}/{layer_id}/query"
        "?where=1%3D1&outFields=OBJECTID,Legislated,ZONE_ABBR,UTC_Calc&outSR=4326&f=geojson"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "boreal-tz-compiler/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _iter_polygons(geom: Any) -> list[Any]:
    from shapely.geometry import Polygon

    if geom is None or geom.is_empty:
        return []
    gtype = geom.geom_type
    if gtype == "Polygon":
        return [geom] if not geom.is_empty and geom.area > 0 else []
    if gtype in {"MultiPolygon", "GeometryCollection"}:
        out: list[Polygon] = []
        for part in geom.geoms:
            out.extend(_iter_polygons(part))
        return out
    return []


def _extract_poly_rings(poly: Any) -> list[tuple[np.ndarray, np.ndarray]]:
    """Return list of (lons_f32, lats_f32) closed rings (exterior + holes)."""
    rings: list[tuple[np.ndarray, np.ndarray]] = []
    for ring in (poly.exterior, *poly.interiors):
        coords = np.asarray(ring.coords, dtype=np.float32)
        if coords.shape[0] < 4:
            continue
        rings.append((np.ascontiguousarray(coords[:, 0]), np.ascontiguousarray(coords[:, 1])))
    return rings


def _build_nrcan_priority_polygons(
    l0_geojson: dict[str, Any],
    l1_geojson: dict[str, Any],
    tbb_by_tzid: dict[str, list[Any]],
) -> list[tuple[str, Any]]:
    """Intersect NRCan std/dst layers and partition with matching Canadian IANA zones."""
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from shapely.validation import make_valid

    std_geoms: list[tuple[float, Any]] = []
    for feat in l0_geojson.get("features", []):
        off = round(float(feat["properties"]["UTC_Calc"]), 2)
        g = make_valid(shape(feat["geometry"]))
        if not g.is_empty:
            std_geoms.append((off, g))

    dst_geoms: list[tuple[float, Any]] = []
    for feat in l1_geojson.get("features", []):
        off = round(float(feat["properties"]["UTC_Calc"]), 2)
        g = make_valid(shape(feat["geometry"]))
        if not g.is_empty:
            dst_geoms.append((off, g))

    # Map 2025 (std, dst) -> matching Canadian IANA zones present in TBB.
    sig_to_tzids: dict[tuple[float, float], list[str]] = defaultdict(list)
    for tzid in tbb_by_tzid:
        if tzid not in _CANADIAN_TZIDS:
            continue
        sig = _offset_pair_2025(tzid)
        if sig is not None:
            sig_to_tzids[sig].append(tzid)

    dst_union = unary_union([g for _, g in dst_geoms]) if dst_geoms else None

    regions: list[tuple[tuple[float, float], Any]] = []
    for std_off, g_std in std_geoms:
        for dst_off, g_dst in dst_geoms:
            inter = g_std.intersection(g_dst)
            if not inter.is_empty and inter.area > 1e-10:
                regions.append(((std_off, dst_off), make_valid(inter)))
        # Handle any non-DST areas omitted from Layer 1 as (std_off, std_off).
        if dst_union is not None:
            non_dst = g_std.difference(dst_union)
            if not non_dst.is_empty and non_dst.area > 1e-8:
                regions.append(((std_off, std_off), make_valid(non_dst)))

    out_polys: list[tuple[str, Any]] = []
    for sig, region_geom in regions:
        cand_tzids = sig_to_tzids.get(sig, [])
        matched_parts: list[tuple[str, Any]] = []
        covered_geoms: list[Any] = []

        for tzid in cand_tzids:
            tbb_geom = unary_union(tbb_by_tzid[tzid])
            part = region_geom.intersection(tbb_geom)
            if not part.is_empty and part.area > 1e-10:
                matched_parts.append((tzid, part))
                covered_geoms.append(part)
                for p in _iter_polygons(part):
                    out_polys.append((tzid, p))

        # Residual NRCan slivers outside TBB's coastline/border: assign to nearest matching TBB part.
        if covered_geoms:
            residual = region_geom.difference(unary_union(covered_geoms))
        else:
            residual = region_geom

        if not residual.is_empty and residual.area > 1e-10:
            fallback_tzid = _NRCAN_FALLBACK_TZID.get(sig)
            for res_poly in _iter_polygons(residual):
                chosen = fallback_tzid
                if matched_parts:
                    best_dist = float("inf")
                    for tzid, mgeom in matched_parts:
                        d = res_poly.distance(mgeom)
                        if d < best_dist:
                            best_dist = d
                            chosen = tzid
                if chosen is not None:
                    out_polys.append((chosen, res_poly))

    return out_polys


def build_asset_from_polygons(
    items: list[tuple[str, int, Any]],
    out_path: str | Path,
    *,
    meta: dict[str, Any] | None = None,
    coarse_nx: int = 360,
    coarse_ny: int = 180,
    sub_div: int = 20,
    simplify_tol: float = 0.0005,
) -> Path:
    """Compile ``(tzid, priority_tier, shapely_polygon)`` items into ``BTZBIN01``.

    Lower ``priority_tier`` wins (e.g., ``0`` = NRCan, ``1`` = global TBB).
    """
    from shapely.geometry import box
    from shapely.prepared import prep
    from shapely.strtree import STRtree

    zone_to_id: dict[str, int] = {}
    zone_names: list[str] = []

    poly_list: list[Any] = []
    poly_zones_list: list[int] = []
    poly_tiers_list: list[int] = []
    poly_areas_list: list[float] = []
    poly_bboxes_list: list[tuple[float, float, float, float]] = []
    poly_rings_data: list[list[tuple[np.ndarray, np.ndarray]]] = []

    for tzid, tier, raw_geom in items:
        geom = raw_geom
        if simplify_tol > 0:
            geom = geom.simplify(simplify_tol, preserve_topology=True)
        for poly in _iter_polygons(geom):
            rings = _extract_poly_rings(poly)
            if not rings:
                continue
            zid = zone_to_id.get(tzid)
            if zid is None:
                zid = len(zone_names)
                zone_names.append(tzid)
                zone_to_id[tzid] = zid
            minx, miny, maxx, maxy = poly.bounds
            poly_list.append(poly)
            poly_zones_list.append(zid)
            poly_tiers_list.append(int(tier))
            poly_areas_list.append(float((maxx - minx) * (maxy - miny)))
            poly_bboxes_list.append((float(minx), float(miny), float(maxx), float(maxy)))
            poly_rings_data.append(rings)

    n_polys = len(poly_list)
    if n_polys == 0:
        raise ValueError("No valid polygons provided to build_asset_from_polygons")

    tree = STRtree(poly_list)
    prepared_cache: dict[int, Any] = {}

    def _prep(idx: int) -> Any:
        p = prepared_cache.get(idx)
        if p is None:
            p = prep(poly_list[idx])
            prepared_cache[idx] = p
        return p

    dlon_c = 360.0 / coarse_nx
    dlat_c = 180.0 / coarse_ny
    dlon_f = dlon_c / sub_div
    dlat_f = dlat_c / sub_div

    coarse_grid = np.empty(coarse_ny * coarse_nx, dtype=np.int32)
    fine_blocks: list[np.ndarray] = []
    cand_offsets: list[int] = [0]
    cand_polys: list[int] = []

    for cy in range(coarse_ny):
        lat0 = -90.0 + cy * dlat_c
        lat1 = lat0 + dlat_c
        for cx in range(coarse_nx):
            lon0 = -180.0 + cx * dlon_c
            lon1 = lon0 + dlon_c
            cell_box = box(lon0, lat0, lon1, lat1)
            hits = [int(i) for i in tree.query(cell_box, predicate="intersects")]

            cidx = cy * coarse_nx + cx
            if not hits:
                coarse_grid[cidx] = -1
                # No fine block needed if we mark empty? Wait: negative means fine block!
                # Empty cell with no candidates: allocate an empty fine block or handle -1?
                # Wait: coarse_grid < 0 -> sub_idx = -(val + 1). So -1 means sub_idx=0!
                # Thus we only use negative values for mixed cells and build a fine block.
            has_p0 = any(poly_tiers_list[i] == 0 for i in hits)

            pure_zone: int | None = None
            if len(hits) == 1 and _prep(hits[0]).covers(cell_box):
                pure_zone = poly_zones_list[hits[0]]
            elif has_p0:
                for p_idx in hits:
                    if poly_tiers_list[p_idx] == 0 and _prep(p_idx).covers(cell_box):
                        pure_zone = poly_zones_list[p_idx]
                        break

            if pure_zone is not None:
                coarse_grid[cidx] = pure_zone
                continue

            sub_idx = len(fine_blocks)
            coarse_grid[cidx] = -(sub_idx + 1)
            fblock = np.empty(sub_div * sub_div, dtype=np.int32)

            # Sort coarse candidates by (tier, area) once: NRCan first, smaller polygons first.
            hits_sorted = sorted(hits, key=lambda i: (poly_tiers_list[i], poly_areas_list[i]))
            for fy in range(sub_div):
                flat0 = lat0 + fy * dlat_f
                flat1 = flat0 + dlat_f
                for fx in range(sub_div):
                    flon0 = lon0 + fx * dlon_f
                    flon1 = flon0 + dlon_f
                    fbox = box(flon0, flat0, flon1, flat1)
                    fidx = fy * sub_div + fx

                    fhits = [i for i in hits_sorted if _prep(i).intersects(fbox)]
                    f_has_p0 = any(poly_tiers_list[i] == 0 for i in fhits)
                    fpure: int | None = None
                    if len(fhits) == 1 and _prep(fhits[0]).covers(fbox):
                        fpure = poly_zones_list[fhits[0]]
                    elif f_has_p0:
                        for p_idx in fhits:
                            if poly_tiers_list[p_idx] == 0 and _prep(p_idx).covers(fbox):
                                fpure = poly_zones_list[p_idx]
                                break

                    if fpure is not None:
                        fblock[fidx] = fpure
                    else:
                        cand_idx = len(cand_offsets) - 1
                        fblock[fidx] = -(cand_idx + 1)
                        cand_polys.extend(fhits)
                        cand_offsets.append(len(cand_polys))

            fine_blocks.append(fblock)

    fine_grid = np.concatenate(fine_blocks).astype(np.int32, copy=False) if fine_blocks else np.zeros(0, dtype=np.int32)

    poly_ring_offsets = [0]
    ring_pt_offsets = [0]
    ring_lons_parts: list[np.ndarray] = []
    ring_lats_parts: list[np.ndarray] = []
    for rings in poly_rings_data:
        for rlons, rlats in rings:
            ring_lons_parts.append(rlons)
            ring_lats_parts.append(rlats)
            ring_pt_offsets.append(ring_pt_offsets[-1] + int(rlons.size))
        poly_ring_offsets.append(len(ring_pt_offsets) - 1)

    ring_lons = np.concatenate(ring_lons_parts).astype(np.float32, copy=False)
    ring_lats = np.concatenate(ring_lats_parts).astype(np.float32, copy=False)

    full_meta = dict(meta or {})
    full_meta.update(
        {
            "built_at": full_meta.get("built_at") or datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "zone_names": zone_names,
            "coarse_nx": coarse_nx,
            "coarse_ny": coarse_ny,
            "sub_div": sub_div,
            "n_polys": n_polys,
            "n_mixed_coarse": len(fine_blocks),
            "n_mixed_fine": len(cand_offsets) - 1,
        }
    )

    arrays = {
        "coarse_grid": coarse_grid,
        "fine_grid": fine_grid,
        "cand_offsets": np.asarray(cand_offsets, dtype=np.int32),
        "cand_polys": np.asarray(cand_polys, dtype=np.int32),
        "poly_zones": np.asarray(poly_zones_list, dtype=np.int16),
        "poly_bboxes": np.asarray(poly_bboxes_list, dtype=np.float32).reshape(-1),
        "poly_ring_offsets": np.asarray(poly_ring_offsets, dtype=np.int32),
        "ring_pt_offsets": np.asarray(ring_pt_offsets, dtype=np.int32),
        "ring_lons": ring_lons,
        "ring_lats": ring_lats,
    }
    return write_tzbin(out_path, meta=full_meta, arrays=arrays)


def build_asset(
    out_path: str | Path | None = None,
    *,
    manifest_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
    simplify_tol: float = 0.0005,
) -> Path:
    """Download NRCan + TBB boundaries and compile ``boreal_tz.tzbin`` + manifest."""
    from shapely.geometry import shape
    from shapely.validation import make_valid

    data_dir = Path(__file__).resolve().parent / "data"
    if out_path is None:
        out_path = data_dir / "boreal_tz.tzbin"
    if manifest_path is None:
        manifest_path = data_dir / "tz_asset_manifest.json"
    if cache_dir is None:
        cache_dir = Path("/tmp/boreal_tz_build_cache")
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    tbb_meta = fetch_tbb_latest(TBB_DEFAULT_ASSET)
    nrcan_meta = fetch_nrcan_meta()

    tbb_zip = cache_dir / f"{tbb_meta['tbb_release']}_{TBB_DEFAULT_ASSET}"
    if not tbb_zip.is_file():
        _download_file(tbb_meta["tbb_download_url"], tbb_zip)

    with zipfile.ZipFile(tbb_zip) as zf:
        json_names = [n for n in zf.namelist() if n.endswith(".json") or n.endswith(".geojson")]
        if not json_names:
            raise RuntimeError(f"No GeoJSON found inside {tbb_zip}")
        with zf.open(json_names[0]) as jf:
            tbb_geojson = json.load(jf)

    l0_geojson = _fetch_nrcan_layer_geojson(0)
    l1_geojson = _fetch_nrcan_layer_geojson(1)

    tbb_by_tzid: dict[str, list[Any]] = defaultdict(list)
    tbb_items: list[tuple[str, int, Any]] = []
    for feat in tbb_geojson.get("features", []):
        tzid = str((feat.get("properties") or {}).get("tzid", "")).strip()
        if not tzid:
            continue
        geom = make_valid(shape(feat["geometry"]))
        if geom.is_empty:
            continue
        tbb_by_tzid[tzid].append(geom)
        tbb_items.append((tzid, 1, geom))

    nrcan_polys = _build_nrcan_priority_polygons(l0_geojson, l1_geojson, tbb_by_tzid)
    nrcan_items: list[tuple[str, int, Any]] = [(tzid, 0, poly) for tzid, poly in nrcan_polys]

    built_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    manifest = {
        **tbb_meta,
        **nrcan_meta,
        "built_at": built_at,
        "simplify_tol": simplify_tol,
        "nrcan_polygon_count": len(nrcan_items),
        "tbb_feature_count": len(tbb_items),
    }

    all_items = nrcan_items + tbb_items
    out_file = build_asset_from_polygons(
        all_items,
        out_path,
        meta=manifest,
        simplify_tol=simplify_tol,
    )

    mpath = Path(manifest_path)
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out_file
