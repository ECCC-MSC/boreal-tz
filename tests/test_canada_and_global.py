"""Accuracy tests on the compiled global + NRCan spatial asset."""

from __future__ import annotations

import numpy as np
import pytest

from boreal.tz import lookup_zones, offsets_from_zones, zone_names

pytestmark = pytest.mark.asset

# (name, lat, lon, winter_2025_h, summer_2025_h, winter_2027_h)
CITY_CASES = [
    ("Vancouver", 49.2827, -123.1207, -8.0, -7.0, -7.0),
    ("Victoria", 48.4284, -123.3656, -8.0, -7.0, -7.0),
    ("Dawson Creek", 55.7596, -120.2377, -7.0, -7.0, -7.0),
    ("Fort Nelson", 58.8050, -122.6972, -7.0, -7.0, -7.0),
    ("Whitehorse", 60.7212, -135.0568, -7.0, -7.0, -7.0),
    ("Calgary", 51.0447, -114.0719, -7.0, -6.0, -6.0),
    ("Edmonton", 53.5461, -113.4938, -7.0, -6.0, -6.0),
    ("Yellowknife", 62.4540, -114.3718, -7.0, -6.0, -6.0),
    ("Inuvik", 68.3607, -133.7230, -7.0, -6.0, -6.0),
    ("Cambridge Bay", 69.1169, -105.0597, -7.0, -6.0, -7.0),
    ("Regina", 50.4452, -104.6189, -6.0, -6.0, -6.0),
    ("Saskatoon", 52.1579, -106.6702, -6.0, -6.0, -6.0),
    ("Winnipeg", 49.8951, -97.1384, -6.0, -5.0, -5.0),
    ("Rankin Inlet", 62.8084, -92.0853, -6.0, -5.0, -6.0),
    ("Thunder Bay", 48.3809, -89.2477, -5.0, -4.0, -5.0),
    ("Toronto", 43.6532, -79.3832, -5.0, -4.0, -5.0),
    ("Montreal", 45.5017, -73.5673, -5.0, -4.0, -5.0),
    ("Blanc-Sablon", 51.4250, -57.1310, -4.0, -4.0, -4.0),
    ("Halifax", 44.6488, -63.5752, -4.0, -3.0, -4.0),
    ("St. John's", 47.5615, -52.7126, -3.5, -2.5, -3.5),
    ("New York", 40.7128, -74.0060, -5.0, -4.0, -5.0),
    ("London", 51.5074, -0.1278, 0.0, 1.0, 0.0),
    ("Tokyo", 35.6762, 139.6503, 9.0, 9.0, 9.0),
    ("Kathmandu", 27.7172, 85.3240, 5.75, 5.75, 5.75),
    ("Mid-Atlantic", 35.0, -40.0, -3.0, -3.0, -3.0),
    ("Mid-Pacific", 10.0, -150.0, -10.0, -10.0, -10.0),
]


def test_canadian_and_global_city_offsets() -> None:
    lats = np.array([c[1] for c in CITY_CASES])
    lons = np.array([c[2] for c in CITY_CASES])
    zidx = lookup_zones(lats, lons)
    names = zone_names()

    assert np.all(zidx >= 0), [CITY_CASES[i][0] for i in range(len(CITY_CASES)) if zidx[i] < 0]

    times = ["2025-01-15T12:00Z", "2025-07-15T12:00Z", "2027-01-15T12:00Z"]
    offs = offsets_from_zones(zidx, times, units="hours")

    for i, (city, _la, _lo, w25, s25, w27) in enumerate(CITY_CASES):
        tzid = names[int(zidx[i])]
        assert offs[0, i] == pytest.approx(w25), f"{city} ({tzid}) winter 2025"
        assert offs[1, i] == pytest.approx(s25), f"{city} ({tzid}) summer 2025"
        assert offs[2, i] == pytest.approx(w27), f"{city} ({tzid}) winter 2027"


def test_dst_transition_mid_forecast() -> None:
    # 2026-11-01 06:00Z is 02:00 EDT -> 01:00 EST in Toronto (America/Toronto)
    zidx = lookup_zones([43.6532, 50.4452], [-79.3832, -104.6189])
    offs = offsets_from_zones(zidx, ["2026-11-01T05:00Z", "2026-11-01T07:00Z"], units="hours")
    # Toronto switches -4.0 -> -5.0; Regina stays -6.0
    assert offs[0, 0] == pytest.approx(-4.0)
    assert offs[1, 0] == pytest.approx(-5.0)
    assert offs[0, 1] == pytest.approx(-6.0)
    assert offs[1, 1] == pytest.approx(-6.0)
