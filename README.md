# boreal-tz

Mojo-accelerated UTC timezone offset (`TZO`) library for Boreal, `xarray`, `boreal-io` (FST), NetCDF, Zarr, and GeoParquet workflows.

## Features

- **On-the-fly Mojo spatial + temporal engine:** Evaluates 2D `zone_idx` from a memory-mapped compiled spatial asset (`boreal_tz.tzbin`) and gathers time-varying UTC offsets via Python stdlib `zoneinfo.ZoneInfo` + parallel Mojo kernels.
- **Mixed boundary precedence:** Official **NRCan** Canadian timezone boundaries (Priority 1, partitioned with IANA sub-zones) layered over global **`timezone-boundary-builder`** (`combined-with-oceans`, Priority 2).
- **Xarray & FST (`boreal-io`) native:** `attach_tzo(ds)` attaches `TZO` (`(time, y, x)` by default when `ds` has a time axis) with CF + FST attributes (`nomvar="TZO"`, `units="h"`, `opendata_name="TimeZoneOffset"`).
- **Upstream drift detection:** `boreal-tz check-upstream` compares live GitHub TBB & NRCan MapServer metadata against `tz_asset_manifest.json` (plus optional offline staleness check via `BOREAL_TZ_MAX_AGE_DAYS`).

## Quickstart

```python
import boreal.tz as btz

# 1. Xarray / Dask / Zarr / NetCDF (including multi-stage grid transforms & aether.Grid)
ds = btz.attach_tzo(ds, units="hours")                  # eager or lazy Dask-chunked
ds = btz.attach_tzo(ds, name="TimeZoneOffset", chunks="auto")
da = btz.timezone_offset(aether_grid, valid_time="2026-07-15T12:00Z")

# 2. Direct FST (XDF & RSF) via boreal-io
btz.attach_tzo_fst("input.fst", "output_xdf.fst", storage="xdf")
btz.attach_tzo_fst("input.fst", "output_rsf.fst", storage="rsf", pack="ieee")

# 3. Pandas & Polars DataFrames (boreal.io.scan record tables or point tables)
df_out = btz.attach_tzo_dataframe(df, time_col="valid_time", tzid_col="tzid")

# 4. GeoParquet / PyArrow (WKB Points, Polygons, MultiPolygons)
btz.attach_tzo_geoparquet("cells.parquet", "cells_tzo.parquet", time_col="valid_time")

# 5. Raw lat/lon arrays
zidx = btz.lookup_zones(lat, lon)
offsets_h = btz.offsets_from_zones(zidx, ["2026-01-15T12:00Z", "2026-07-15T12:00Z"])
```

## Performance (HPC, `float32`, 32 workers)

| Grid / Workload | Shape / Size | Lookup | Gather | Total |
| --- | --- | ---: | ---: | ---: |
| `raqdps` (24 steps) | `638×768` (489,984 pts) | 13.2 ms | 51.7 ms | 64.9 ms |
| `geps_e1` (24 steps) | `721×1440` (1,038,240 pts) | 28.6 ms | 40.2 ms | 68.8 ms |
| `gdps_g0` (24 steps) | `1045×1140` (1,191,300 pts) | 33.3 ms | 42.5 ms | 75.8 ms |
| `hrdps_west` (24 steps) | `1180×1330` (1,569,400 pts) | 41.3 ms | 50.8 ms | 92.1 ms |
| `gdps_g1` (24 steps) | `1251×1801` (2,253,051 pts) | 60.1 ms | 64.2 ms | 124.3 ms |
| `hrdps_national` (24 steps) | `1290×2540` (3,276,600 pts) | 87.0 ms | 86.3 ms | 173.3 ms |
| `caps` (24 steps) | `1830×2230` (4,080,900 pts) | 110.6 ms | 103.1 ms | 213.8 ms |
| **145-step VOF** (1.90 GB) | `145×1290×2540` | 93.1 ms | 429.9 ms | **523.0 ms** |
| **GeoParquet/Arrow** | 100,000 WKB Points | — | — | **68.9 ms** |

Thread scaling (`hrdps_national` `1290×2540` `float32` lookup): `1w=1131.0 ms`, `4w=549.4 ms`, `8w=312.0 ms`, `16w=183.5 ms`, `32w=93.0 ms`.

## CLI

```bash
boreal-tz info
boreal-tz lookup --lat 47.5615 --lon -52.7126 --time 2026-01-15T12:00Z
boreal-tz fst input.fst output.fst --storage rsf --pack ieee
boreal-tz geoparquet cells.parquet cells_tzo.parquet --time-col valid_time
boreal-tz check-upstream
boreal-tz rebuild-asset
```
