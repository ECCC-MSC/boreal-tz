"""Command-line interface for ``boreal-tz``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from boreal.tz.core import asset_info, default_asset, lookup_zones, offsets_from_zones, zone_names
from boreal.tz.fst_api import attach_tzo_fst
from boreal.tz.geoparquet import attach_tzo_geoparquet
from boreal.tz.upstream import check_upstream


def _cmd_info(args: argparse.Namespace) -> int:
    info = asset_info(asset=args.asset)
    print(json.dumps(info, indent=2, sort_keys=True))
    return 0


def _cmd_check_upstream(args: argparse.Namespace) -> int:
    report = check_upstream(manifest_path=args.manifest)
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report["up_to_date"]:
        print("Upstream timezone boundaries changed:", file=sys.stderr)
        for chg in report["changes"]:
            print(f"  - {chg}", file=sys.stderr)
        return 2
    return 0


def _cmd_rebuild_asset(args: argparse.Namespace) -> int:
    from boreal.tz.compiler import build_asset

    out = build_asset(
        out_path=args.output,
        manifest_path=args.manifest,
        cache_dir=args.cache_dir,
        simplify_tol=args.simplify,
    )
    size_mb = Path(out).stat().st_size / (1024 * 1024)
    print(f"Built {out} ({size_mb:.2f} MB)")
    return 0


def _cmd_lookup(args: argparse.Namespace) -> int:
    asset = default_asset() if args.asset is None else None
    zidx = lookup_zones([args.lat], [args.lon], asset=args.asset)
    zid = int(zidx[0])
    names = zone_names(asset=args.asset)
    tzid = names[zid] if 0 <= zid < len(names) else None
    payload: dict[str, object] = {
        "lat": args.lat,
        "lon": args.lon,
        "zone_idx": zid,
        "tzid": tzid,
    }
    if args.time:
        off_h = offsets_from_zones(zidx, args.time, units="hours", asset=args.asset)
        off_m = offsets_from_zones(zidx, args.time, units="minutes", asset=args.asset)
        payload["valid_time"] = args.time
        payload["offset_hours"] = float(off_h[0])
        payload["offset_minutes"] = int(off_m[0])
    _ = asset
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_fst(args: argparse.Namespace) -> int:
    n_recs = attach_tzo_fst(
        args.input,
        args.output,
        storage=args.storage,
        units=args.units,
        name=args.name,
        overwrite=args.overwrite,
        valid_time=args.time,
        asset=args.asset,
    )
    print(f"Wrote {n_recs} FST records -> {args.output}")
    return 0


def _cmd_geoparquet(args: argparse.Namespace) -> int:
    out = attach_tzo_geoparquet(
        args.input,
        args.output,
        valid_time=args.time,
        time_col=args.time_col,
        geometry_col=args.geometry_col,
        col_name=args.col_name,
        tzid_col=args.tzid_col,
        units=args.units,
        asset=args.asset,
    )
    print(f"Wrote GeoParquet -> {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="boreal-tz", description="Boreal UTC timezone offset tools")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_info = sub.add_parser("info", help="Show compiled spatial asset metadata")
    p_info.add_argument("--asset", default=None, help="Path to .tzbin file")
    p_info.set_defaults(func=_cmd_info)

    p_chk = sub.add_parser("check-upstream", help="Check GitHub TBB & NRCan MapServer for updates")
    p_chk.add_argument("--manifest", default=None, help="Path to tz_asset_manifest.json")
    p_chk.set_defaults(func=_cmd_check_upstream)

    p_reb = sub.add_parser("rebuild-asset", help="Download NRCan + TBB and rebuild boreal_tz.tzbin")
    p_reb.add_argument("--output", default=None, help="Output .tzbin path")
    p_reb.add_argument("--manifest", default=None, help="Output manifest JSON path")
    p_reb.add_argument("--cache-dir", default=None, help="Download cache directory")
    p_reb.add_argument("--simplify", type=float, default=0.0005, help="Simplification tolerance in degrees")
    p_reb.set_defaults(func=_cmd_rebuild_asset)

    p_lk = sub.add_parser("lookup", help="Look up timezone ID and optional UTC offset for a point")
    p_lk.add_argument("--lat", type=float, required=True)
    p_lk.add_argument("--lon", type=float, required=True)
    p_lk.add_argument("--time", default=None, help="ISO-8601 UTC timestamp (e.g. 2026-07-15T12:00Z)")
    p_lk.add_argument("--asset", default=None, help="Path to .tzbin file")
    p_lk.set_defaults(func=_cmd_lookup)

    p_fst = sub.add_parser("fst", help="Attach TZO to an FST file (XDF or RSF)")
    p_fst.add_argument("input", help="Input FST file path")
    p_fst.add_argument("output", help="Output FST file path")
    p_fst.add_argument("--storage", choices=["auto", "xdf", "rsf"], default="auto")
    p_fst.add_argument("--units", choices=["hours", "minutes"], default="hours")
    p_fst.add_argument("--name", default="TZO")
    p_fst.add_argument("--time", default=None, help="Optional UTC timestamp override")
    p_fst.add_argument("--overwrite", action="store_true")
    p_fst.add_argument("--asset", default=None)
    p_fst.set_defaults(func=_cmd_fst)

    p_gp = sub.add_parser("geoparquet", help="Attach TimeZoneOffset column to a GeoParquet file")
    p_gp.add_argument("input", help="Input GeoParquet path")
    p_gp.add_argument("output", help="Output GeoParquet path")
    p_gp.add_argument("--time", default=None, help="Scalar UTC timestamp (ISO-8601)")
    p_gp.add_argument("--time-col", default=None, help="Per-row UTC timestamp column")
    p_gp.add_argument("--geometry-col", default=None, help="WKB geometry column name")
    p_gp.add_argument("--col-name", default="TimeZoneOffset")
    p_gp.add_argument("--tzid-col", default=None, help="Optional IANA tzid output column")
    p_gp.add_argument("--units", choices=["hours", "minutes"], default="hours")
    p_gp.add_argument("--asset", default=None)
    p_gp.set_defaults(func=_cmd_geoparquet)

    ns = parser.parse_args(argv)
    return int(ns.func(ns))


if __name__ == "__main__":
    raise SystemExit(main())
