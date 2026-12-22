"""Pure-NumPy/Python fallback kernels for ``boreal.tz`` (reference & parity oracle)."""

from __future__ import annotations

import math

import numpy as np

from boreal.tz.format import TzAsset


def _point_in_poly_f32(lon: float, lat: float, p: int, asset: TzAsset) -> bool:
    r_start = int(asset.poly_ring_offsets[p])
    r_end = int(asset.poly_ring_offsets[p + 1])
    ring_pt_offsets = asset.ring_pt_offsets
    ring_lons = asset.ring_lons
    ring_lats = asset.ring_lats
    inside = False
    for r in range(r_start, r_end):
        p_start = int(ring_pt_offsets[r])
        p_end = int(ring_pt_offsets[r + 1])
        if p_end - p_start < 3:
            continue
        j = p_end - 1
        for k in range(p_start, p_end):
            y1 = float(ring_lats[k])
            y2 = float(ring_lats[j])
            if (y1 > lat) != (y2 > lat):
                x1 = float(ring_lons[k])
                x2 = float(ring_lons[j])
                x_int = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                if lon < x_int:
                    inside = not inside
            j = k
    return inside


def _eval_candidates(lon: float, lat: float, c_start: int, c_end: int, asset: TzAsset) -> int:
    cand_polys = asset.cand_polys
    poly_bboxes = asset.poly_bboxes
    poly_zones = asset.poly_zones
    for c in range(c_start, c_end):
        p = int(cand_polys[c])
        base = p * 4
        if (
            lon < float(poly_bboxes[base])
            or lon > float(poly_bboxes[base + 2])
            or lat < float(poly_bboxes[base + 1])
            or lat > float(poly_bboxes[base + 3])
        ):
            continue
        if _point_in_poly_f32(lon, lat, p, asset):
            return int(poly_zones[p])
    return -1


def lookup_zones_py(lat_1d: np.ndarray, lon_1d: np.ndarray, asset: TzAsset) -> np.ndarray:
    """Pure-Python reference implementation of 2-level tile + ray-cast lookup."""
    n = int(lat_1d.size)
    out = np.empty(n, dtype=np.int16)
    coarse_nx = asset.coarse_nx
    coarse_ny = asset.coarse_ny
    sub_div = asset.sub_div
    inv_dlon_c = coarse_nx / 360.0
    inv_dlat_c = coarse_ny / 180.0
    fine_stride = sub_div * sub_div
    coarse_grid = asset.coarse_grid
    fine_grid = asset.fine_grid
    cand_offsets = asset.cand_offsets

    for i in range(n):
        la = float(lat_1d[i])
        lo = float(lon_1d[i])
        if math.isnan(la) or math.isnan(lo):
            out[i] = -1
            continue
        lo = lo - 360.0 * math.floor((lo + 180.0) / 360.0)
        if la < -90.0:
            la = -90.0
        elif la > 90.0:
            la = 90.0

        fx_c = (lo + 180.0) * inv_dlon_c
        fy_c = (la + 90.0) * inv_dlat_c
        cx = min(max(math.floor(fx_c), 0), coarse_nx - 1)
        cy = min(max(math.floor(fy_c), 0), coarse_ny - 1)

        c_val = int(coarse_grid[cy * coarse_nx + cx])
        if c_val >= 0:
            out[i] = c_val
            continue

        sub_idx = -(c_val + 1)
        fx_f = min(max(math.floor((fx_c - cx) * sub_div), 0), sub_div - 1)
        fy_f = min(max(math.floor((fy_c - cy) * sub_div), 0), sub_div - 1)
        f_val = int(fine_grid[sub_idx * fine_stride + fy_f * sub_div + fx_f])
        if f_val >= 0:
            out[i] = f_val
            continue

        cand_idx = -(f_val + 1)
        c_start = int(cand_offsets[cand_idx])
        c_end = int(cand_offsets[cand_idx + 1])

        lon32 = float(np.float32(lo))
        lat32 = float(np.float32(la))
        hit = _eval_candidates(lon32, lat32, c_start, c_end, asset)
        if hit < 0:
            hit = _eval_candidates(
                float(np.float32(lon32) + np.float32(1e-5)),
                float(np.float32(lat32) + np.float32(1e-5)),
                c_start,
                c_end,
                asset,
            )
        if hit < 0:
            hit = _eval_candidates(
                float(np.float32(lon32) - np.float32(1e-5)),
                float(np.float32(lat32) - np.float32(1e-5)),
                c_start,
                c_end,
                asset,
            )
        if hit < 0:
            hit = _eval_candidates(
                float(np.float32(lon32) + np.float32(6e-4)),
                float(np.float32(lat32) + np.float32(6e-4)),
                c_start,
                c_end,
                asset,
            )
        if hit < 0:
            hit = _eval_candidates(
                float(np.float32(lon32) - np.float32(6e-4)),
                float(np.float32(lat32) - np.float32(6e-4)),
                c_start,
                c_end,
                asset,
            )
        out[i] = hit
    return out


def gather_offsets_py(
    zone_idx_1d: np.ndarray,
    lut_2d: np.ndarray,
    fill_value: float | int,
) -> np.ndarray:
    """Pure-NumPy LUT gather: ``out[t, i] = lut[t, zone_idx[i]]``."""
    _n_times, n_zones = lut_2d.shape
    valid = (zone_idx_1d >= 0) & (zone_idx_1d < n_zones)
    safe_z = np.where(valid, zone_idx_1d, 0).astype(np.intp, copy=False)
    gathered = lut_2d[:, safe_z]
    if np.all(valid):
        return np.ascontiguousarray(gathered)
    fill_arr = np.asarray(fill_value, dtype=lut_2d.dtype)
    return np.ascontiguousarray(np.where(valid[None, :], gathered, fill_arr))
