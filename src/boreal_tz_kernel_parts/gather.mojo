"""Cache-blocked parallel LUT gather kernels for zone_idx -> UTC offsets in Mojo."""

from std.python import Python, PythonObject
from std.python.numpy import from_numpy_array
from max.algorithm import parallelize

comptime TILE_SIZE: Int = 4096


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


def gather_offsets_f32(
    zone_idx_buf: PythonObject,
    lut_buf: PythonObject,
    out_buf: PythonObject,
    n_times_obj: PythonObject,
    n_zones_obj: PythonObject,
    fill_val_obj: PythonObject,
) raises -> PythonObject:
    """Gather float32 offsets with L1 cache blocking: out[t, i] = lut[t, zone_idx[i]]."""
    var z_span = from_numpy_array[DType.int16](zone_idx_buf)
    var lut_span = from_numpy_array[DType.float32](lut_buf)
    var out_span = from_numpy_array[DType.float32](out_buf)

    var n_pts = len(z_span)
    var n_times = Int(py=n_times_obj)
    var n_zones = Int(py=n_zones_obj)
    var fill_val = Float32(Float64(py=fill_val_obj))
    if n_pts < 1 or n_times < 1:
        return Python.none()

    var workers = _workers(n_pts)
    var out_ptr = out_span.unsafe_ptr().unsafe_mut_cast[True]()

    def work(tid: Int) {
        imm out_ptr,
        imm z_span,
        imm lut_span,
        imm n_pts,
        imm workers,
        imm n_times,
        imm n_zones,
        imm fill_val,
    }:
        var start = (n_pts * tid) // workers
        var stop = (n_pts * (tid + 1)) // workers
        var b = start
        while b < stop:
            var b_end = b + TILE_SIZE
            if b_end > stop:
                b_end = stop
            for t in range(n_times):
                var lut_base = t * n_zones
                var out_base = t * n_pts
                for i in range(b, b_end):
                    var z = Int(z_span[i])
                    if z >= 0 and z < n_zones:
                        out_ptr.unsafe_store(out_base + i, lut_span[lut_base + z])
                    else:
                        out_ptr.unsafe_store(out_base + i, fill_val)
            b = b_end

    parallelize(work, workers, workers)
    _ = len(out_span)
    return Python.none()


def gather_offsets_i16(
    zone_idx_buf: PythonObject,
    lut_buf: PythonObject,
    out_buf: PythonObject,
    n_times_obj: PythonObject,
    n_zones_obj: PythonObject,
    fill_val_obj: PythonObject,
) raises -> PythonObject:
    """Gather int16 offsets with L1 cache blocking: out[t, i] = lut[t, zone_idx[i]]."""
    var z_span = from_numpy_array[DType.int16](zone_idx_buf)
    var lut_span = from_numpy_array[DType.int16](lut_buf)
    var out_span = from_numpy_array[DType.int16](out_buf)

    var n_pts = len(z_span)
    var n_times = Int(py=n_times_obj)
    var n_zones = Int(py=n_zones_obj)
    var fill_val = Int16(Int(py=fill_val_obj))
    if n_pts < 1 or n_times < 1:
        return Python.none()

    var workers = _workers(n_pts)
    var out_ptr = out_span.unsafe_ptr().unsafe_mut_cast[True]()

    def work(tid: Int) {
        imm out_ptr,
        imm z_span,
        imm lut_span,
        imm n_pts,
        imm workers,
        imm n_times,
        imm n_zones,
        imm fill_val,
    }:
        var start = (n_pts * tid) // workers
        var stop = (n_pts * (tid + 1)) // workers
        var b = start
        while b < stop:
            var b_end = b + TILE_SIZE
            if b_end > stop:
                b_end = stop
            for t in range(n_times):
                var lut_base = t * n_zones
                var out_base = t * n_pts
                for i in range(b, b_end):
                    var z = Int(z_span[i])
                    if z >= 0 and z < n_zones:
                        out_ptr.unsafe_store(out_base + i, lut_span[lut_base + z])
                    else:
                        out_ptr.unsafe_store(out_base + i, fill_val)
            b = b_end

    parallelize(work, workers, workers)
    _ = len(out_span)
    return Python.none()
