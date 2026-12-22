"""Mojo vs pure-Python parity tests across edge cases."""

from __future__ import annotations

import numpy as np
import pytest

from boreal.tz import available_mojo, lookup_zones, offsets_from_zones

pytestmark = pytest.mark.asset


def test_mojo_available() -> None:
    assert available_mojo(), "boreal_tz_kernels Mojo extension must be loadable in dev env"


def test_mojo_python_parity_random_and_edge_points() -> None:
    rng = np.random.default_rng(42)
    n = 2000
    lats = rng.uniform(-89.9, 89.9, size=n)
    lons = rng.uniform(-360.0, 540.0, size=n)

    # Inject edge cases: NaNs, poles, antimeridian, exact 0/360
    edge_lats = np.array([np.nan, 90.0, -90.0, 0.0, 45.5017, 47.5615, -33.8688, 27.7172])
    edge_lons = np.array([-73.5, 0.0, 180.0, -180.0, 286.4327, -52.7126, 151.2093, 85.3240])
    all_lats = np.concatenate([lats, edge_lats]).reshape(4, -1)
    all_lons = np.concatenate([lons, edge_lons]).reshape(4, -1)

    z_mojo = lookup_zones(all_lats, all_lons, backend="mojo")
    z_py = lookup_zones(all_lats, all_lons, backend="python")
    np.testing.assert_array_equal(z_mojo, z_py)

    times = ["2026-01-15T12:00Z", "2026-07-15T12:00Z"]
    h_mojo = offsets_from_zones(z_mojo, times, units="hours", backend="mojo")
    h_py = offsets_from_zones(z_py, times, units="hours", backend="python")
    np.testing.assert_array_equal(h_mojo, h_py)

    m_mojo = offsets_from_zones(z_mojo, times, units="minutes", backend="mojo")
    m_py = offsets_from_zones(z_py, times, units="minutes", backend="python")
    np.testing.assert_array_equal(m_mojo, m_py)
