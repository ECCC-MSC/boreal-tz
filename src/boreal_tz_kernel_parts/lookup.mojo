"""Parallel 2-level spatial tile + ray-cast point-in-polygon lookup in Mojo."""

from std.math import floor
from std.python import Python, PythonObject
from std.python.numpy import from_numpy_array
from max.algorithm import parallelize


def _workers(n: Int) raises -> Int:
    var workers: Int = 0
    try:
        var os = Python.import_module("os")
        var py_int = Python.import_module("builtins").int
        var r1 = String(py=os.environ.get("BOREAL_TZ_WORKERS", "")).strip()
        var r2 = String(py=os.environ.get("ORD_SOUMET_CPUS", "")).strip()
        var r3 = String(py=os.environ.get("OMP_NUM_THREADS", "")).strip()
        if r1.byte_length() > 0:
            workers = Int(py=py_int(r1))
        elif r2.byte_length() > 0:
            workers = Int(py=py_int(r2))
        elif r3.byte_length() > 0:
            workers = Int(py=py_int(r3))
        if workers <= 0:
            workers = Int(py=os.cpu_count())
            if workers > 32:
                workers = 32
    except:
        workers = 8
    if workers < 1:
        workers = 1
    if workers > n:
        workers = n
    return workers


@always_inline
def _point_in_poly_f32(
    lon: Float32,
    lat: Float32,
    p: Int,
    poly_ring_offsets: Span[Int32, _],
    ring_pt_offsets: Span[Int32, _],
    ring_lons: Span[Float32, _],
    ring_lats: Span[Float32, _],
) -> Bool:
    var r_start = Int(poly_ring_offsets[p])
    var r_end = Int(poly_ring_offsets[p + 1])
    var inside = False

    for r in range(r_start, r_end):
        var p_start = Int(ring_pt_offsets[r])
        var p_end = Int(ring_pt_offsets[r + 1])
        var n_pts = p_end - p_start
        if n_pts < 3:
            continue
        var j = p_end - 1
        for k in range(p_start, p_end):
            var y1 = ring_lats[k]
            var y2 = ring_lats[j]
            if (y1 > lat) != (y2 > lat):
                var x1 = ring_lons[k]
                var x2 = ring_lons[j]
                var x_int = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                if lon < x_int:
                    inside = not inside
            j = k
    return inside


@always_inline
def _eval_candidates(
    lon: Float32,
    lat: Float32,
    c_start: Int,
    c_end: Int,
    cand_polys: Span[Int32, _],
    poly_zones: Span[Int16, _],
    poly_bboxes: Span[Float32, _],
    poly_ring_offsets: Span[Int32, _],
    ring_pt_offsets: Span[Int32, _],
    ring_lons: Span[Float32, _],
    ring_lats: Span[Float32, _],
) -> Int16:
    for c in range(c_start, c_end):
        var p = Int(cand_polys[c])
        var base = p * 4
        var min_lon = poly_bboxes[base]
        var min_lat = poly_bboxes[base + 1]
        var max_lon = poly_bboxes[base + 2]
        var max_lat = poly_bboxes[base + 3]
        if lon < min_lon or lon > max_lon or lat < min_lat or lat > max_lat:
            continue
        if _point_in_poly_f32(
            lon,
            lat,
            p,
            poly_ring_offsets,
            ring_pt_offsets,
            ring_lons,
            ring_lats,
        ):
            return poly_zones[p]
    return Int16(-1)


@always_inline
def _lookup_one(
    la_in: Float64,
    lo_in: Float64,
    coarse_grid: Span[Int32, _],
    fine_grid: Span[Int32, _],
    cand_offsets: Span[Int32, _],
    cand_polys: Span[Int32, _],
    poly_zones: Span[Int16, _],
    poly_bboxes: Span[Float32, _],
    poly_ring_offsets: Span[Int32, _],
    ring_pt_offsets: Span[Int32, _],
    ring_lons: Span[Float32, _],
    ring_lats: Span[Float32, _],
    coarse_nx: Int,
    coarse_ny: Int,
    sub_div: Int,
    inv_dlon_c: Float64,
    inv_dlat_c: Float64,
    fine_stride: Int,
) -> Int16:
    if la_in != la_in or lo_in != lo_in:
        return Int16(-1)

    var lo = lo_in - 360.0 * floor((lo_in + 180.0) / 360.0)
    var la = la_in
    if la < -90.0:
        la = -90.0
    elif la > 90.0:
        la = 90.0

    var fx_c = (lo + 180.0) * inv_dlon_c
    var fy_c = (la + 90.0) * inv_dlat_c
    var cx = Int(floor(fx_c))
    var cy = Int(floor(fy_c))
    if cx < 0:
        cx = 0
    elif cx >= coarse_nx:
        cx = coarse_nx - 1
    if cy < 0:
        cy = 0
    elif cy >= coarse_ny:
        cy = coarse_ny - 1

    var c_val = coarse_grid[cy * coarse_nx + cx]
    if c_val >= 0:
        return Int16(c_val)

    var sub_idx = -(Int(c_val) + 1)
    var fx_f = Int(floor((fx_c - Float64(cx)) * Float64(sub_div)))
    var fy_f = Int(floor((fy_c - Float64(cy)) * Float64(sub_div)))
    if fx_f < 0:
        fx_f = 0
    elif fx_f >= sub_div:
        fx_f = sub_div - 1
    if fy_f < 0:
        fy_f = 0
    elif fy_f >= sub_div:
        fy_f = sub_div - 1

    var f_val = fine_grid[sub_idx * fine_stride + fy_f * sub_div + fx_f]
    if f_val >= 0:
        return Int16(f_val)

    var cand_idx = -(Int(f_val) + 1)
    var c_start = Int(cand_offsets[cand_idx])
    var c_end = Int(cand_offsets[cand_idx + 1])

    var lon32 = Float32(lo)
    var lat32 = Float32(la)
    var hit = _eval_candidates(
        lon32,
        lat32,
        c_start,
        c_end,
        cand_polys,
        poly_zones,
        poly_bboxes,
        poly_ring_offsets,
        ring_pt_offsets,
        ring_lons,
        ring_lats,
    )
    if hit < 0:
        hit = _eval_candidates(
            lon32 + Float32(1e-5),
            lat32 + Float32(1e-5),
            c_start,
            c_end,
            cand_polys,
            poly_zones,
            poly_bboxes,
            poly_ring_offsets,
            ring_pt_offsets,
            ring_lons,
            ring_lats,
        )
    if hit < 0:
        hit = _eval_candidates(
            lon32 - Float32(1e-5),
            lat32 - Float32(1e-5),
            c_start,
            c_end,
            cand_polys,
            poly_zones,
            poly_bboxes,
            poly_ring_offsets,
            ring_pt_offsets,
            ring_lons,
            ring_lats,
        )
    if hit < 0:
        hit = _eval_candidates(
            lon32 + Float32(6e-4),
            lat32 + Float32(6e-4),
            c_start,
            c_end,
            cand_polys,
            poly_zones,
            poly_bboxes,
            poly_ring_offsets,
            ring_pt_offsets,
            ring_lons,
            ring_lats,
        )
    if hit < 0:
        hit = _eval_candidates(
            lon32 - Float32(6e-4),
            lat32 - Float32(6e-4),
            c_start,
            c_end,
            cand_polys,
            poly_zones,
            poly_bboxes,
            poly_ring_offsets,
            ring_pt_offsets,
            ring_lons,
            ring_lats,
        )
    return hit


def lookup_zones_f64(
    lat_buf: PythonObject,
    lon_buf: PythonObject,
    out_buf: PythonObject,
    coarse_grid_buf: PythonObject,
    fine_grid_buf: PythonObject,
    cand_offsets_buf: PythonObject,
    cand_polys_buf: PythonObject,
    poly_zones_buf: PythonObject,
    poly_bboxes_buf: PythonObject,
    poly_ring_offsets_buf: PythonObject,
    ring_pt_offsets_buf: PythonObject,
    ring_lons_buf: PythonObject,
    ring_lats_buf: PythonObject,
    coarse_nx_obj: PythonObject,
    coarse_ny_obj: PythonObject,
    sub_div_obj: PythonObject,
) raises -> PythonObject:
    """Resolve contiguous float64 (lat, lon) arrays into int16 zone indices."""
    var lat_span = from_numpy_array[DType.float64](lat_buf)
    var lon_span = from_numpy_array[DType.float64](lon_buf)
    var out_span = from_numpy_array[DType.int16](out_buf)

    var coarse_grid = from_numpy_array[DType.int32](coarse_grid_buf)
    var fine_grid = from_numpy_array[DType.int32](fine_grid_buf)
    var cand_offsets = from_numpy_array[DType.int32](cand_offsets_buf)
    var cand_polys = from_numpy_array[DType.int32](cand_polys_buf)
    var poly_zones = from_numpy_array[DType.int16](poly_zones_buf)
    var poly_bboxes = from_numpy_array[DType.float32](poly_bboxes_buf)
    var poly_ring_offsets = from_numpy_array[DType.int32](poly_ring_offsets_buf)
    var ring_pt_offsets = from_numpy_array[DType.int32](ring_pt_offsets_buf)
    var ring_lons = from_numpy_array[DType.float32](ring_lons_buf)
    var ring_lats = from_numpy_array[DType.float32](ring_lats_buf)

    var n = len(out_span)
    if n < 1:
        return Python.none()

    var coarse_nx = Int(py=coarse_nx_obj)
    var coarse_ny = Int(py=coarse_ny_obj)
    var sub_div = Int(py=sub_div_obj)
    var inv_dlon_c = Float64(coarse_nx) / 360.0
    var inv_dlat_c = Float64(coarse_ny) / 180.0
    var fine_stride = sub_div * sub_div

    var workers = _workers(n)
    var out_ptr = out_span.unsafe_ptr().unsafe_mut_cast[True]()

    def work(tid: Int) {
        imm out_ptr,
        imm lat_span,
        imm lon_span,
        imm coarse_grid,
        imm fine_grid,
        imm cand_offsets,
        imm cand_polys,
        imm poly_zones,
        imm poly_bboxes,
        imm poly_ring_offsets,
        imm ring_pt_offsets,
        imm ring_lons,
        imm ring_lats,
        imm n,
        imm workers,
        imm coarse_nx,
        imm coarse_ny,
        imm sub_div,
        imm inv_dlon_c,
        imm inv_dlat_c,
        imm fine_stride,
    }:
        var start = (n * tid) // workers
        var stop = (n * (tid + 1)) // workers
        for i in range(start, stop):
            var hit = _lookup_one(
                lat_span[i],
                lon_span[i],
                coarse_grid,
                fine_grid,
                cand_offsets,
                cand_polys,
                poly_zones,
                poly_bboxes,
                poly_ring_offsets,
                ring_pt_offsets,
                ring_lons,
                ring_lats,
                coarse_nx,
                coarse_ny,
                sub_div,
                inv_dlon_c,
                inv_dlat_c,
                fine_stride,
            )
            out_ptr.unsafe_store(i, hit)

    parallelize(work, workers, workers)
    _ = len(out_span)
    return Python.none()


def lookup_zones_f32(
    lat_buf: PythonObject,
    lon_buf: PythonObject,
    out_buf: PythonObject,
    coarse_grid_buf: PythonObject,
    fine_grid_buf: PythonObject,
    cand_offsets_buf: PythonObject,
    cand_polys_buf: PythonObject,
    poly_zones_buf: PythonObject,
    poly_bboxes_buf: PythonObject,
    poly_ring_offsets_buf: PythonObject,
    ring_pt_offsets_buf: PythonObject,
    ring_lons_buf: PythonObject,
    ring_lats_buf: PythonObject,
    coarse_nx_obj: PythonObject,
    coarse_ny_obj: PythonObject,
    sub_div_obj: PythonObject,
) raises -> PythonObject:
    """Resolve contiguous float32 (lat, lon) arrays directly (zero f64 copy)."""
    var lat_span = from_numpy_array[DType.float32](lat_buf)
    var lon_span = from_numpy_array[DType.float32](lon_buf)
    var out_span = from_numpy_array[DType.int16](out_buf)

    var coarse_grid = from_numpy_array[DType.int32](coarse_grid_buf)
    var fine_grid = from_numpy_array[DType.int32](fine_grid_buf)
    var cand_offsets = from_numpy_array[DType.int32](cand_offsets_buf)
    var cand_polys = from_numpy_array[DType.int32](cand_polys_buf)
    var poly_zones = from_numpy_array[DType.int16](poly_zones_buf)
    var poly_bboxes = from_numpy_array[DType.float32](poly_bboxes_buf)
    var poly_ring_offsets = from_numpy_array[DType.int32](poly_ring_offsets_buf)
    var ring_pt_offsets = from_numpy_array[DType.int32](ring_pt_offsets_buf)
    var ring_lons = from_numpy_array[DType.float32](ring_lons_buf)
    var ring_lats = from_numpy_array[DType.float32](ring_lats_buf)

    var n = len(out_span)
    if n < 1:
        return Python.none()

    var coarse_nx = Int(py=coarse_nx_obj)
    var coarse_ny = Int(py=coarse_ny_obj)
    var sub_div = Int(py=sub_div_obj)
    var inv_dlon_c = Float64(coarse_nx) / 360.0
    var inv_dlat_c = Float64(coarse_ny) / 180.0
    var fine_stride = sub_div * sub_div

    var workers = _workers(n)
    var out_ptr = out_span.unsafe_ptr().unsafe_mut_cast[True]()

    def work(tid: Int) {
        imm out_ptr,
        imm lat_span,
        imm lon_span,
        imm coarse_grid,
        imm fine_grid,
        imm cand_offsets,
        imm cand_polys,
        imm poly_zones,
        imm poly_bboxes,
        imm poly_ring_offsets,
        imm ring_pt_offsets,
        imm ring_lons,
        imm ring_lats,
        imm n,
        imm workers,
        imm coarse_nx,
        imm coarse_ny,
        imm sub_div,
        imm inv_dlon_c,
        imm inv_dlat_c,
        imm fine_stride,
    }:
        var start = (n * tid) // workers
        var stop = (n * (tid + 1)) // workers
        for i in range(start, stop):
            var hit = _lookup_one(
                Float64(lat_span[i]),
                Float64(lon_span[i]),
                coarse_grid,
                fine_grid,
                cand_offsets,
                cand_polys,
                poly_zones,
                poly_bboxes,
                poly_ring_offsets,
                ring_pt_offsets,
                ring_lons,
                ring_lats,
                coarse_nx,
                coarse_ny,
                sub_div,
                inv_dlon_c,
                inv_dlat_c,
                fine_stride,
            )
            out_ptr.unsafe_store(i, hit)

    parallelize(work, workers, workers)
    _ = len(out_span)
    return Python.none()
