"""Boreal-tz Mojo kernels — Python extension ``boreal_tz_kernels``.

NumPy buffers go through ``std.python.numpy.from_numpy_array``.
"""

from std.os import abort
from std.python import PythonObject
from std.python.bindings import PythonModuleBuilder

from boreal_tz_kernel_parts.gather import gather_offsets_f32, gather_offsets_i16
from boreal_tz_kernel_parts.lookup import lookup_zones_f32, lookup_zones_f64


@export
def PyInit_boreal_tz_kernels() abi("C") -> PythonObject:
    try:
        var m = PythonModuleBuilder("boreal_tz_kernels")
        m.def_function[lookup_zones_f32]("lookup_zones_f32")
        m.def_function[lookup_zones_f64]("lookup_zones_f64")
        m.def_function[gather_offsets_f32]("gather_offsets_f32")
        m.def_function[gather_offsets_i16]("gather_offsets_i16")
        return m.finalize()
    except e:
        abort(String("boreal_tz_kernels init failed: ", e))
