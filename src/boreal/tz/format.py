"""Binary ``BTZBIN01`` spatial timezone asset format (mmap-backed NumPy views)."""

from __future__ import annotations

import contextlib
import json
import logging
import mmap
import os
import struct
import zoneinfo
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

MAGIC = b"BTZBIN01"
FORMAT_VERSION = 1

SECTION_SPECS: tuple[tuple[str, np.dtype[Any]], ...] = (
    ("coarse_grid", np.dtype("<i4")),
    ("fine_grid", np.dtype("<i4")),
    ("cand_offsets", np.dtype("<i4")),
    ("cand_polys", np.dtype("<i4")),
    ("poly_zones", np.dtype("<i2")),
    ("poly_bboxes", np.dtype("<f4")),
    ("poly_ring_offsets", np.dtype("<i4")),
    ("ring_pt_offsets", np.dtype("<i4")),
    ("ring_lons", np.dtype("<f4")),
    ("ring_lats", np.dtype("<f4")),
)

_FRESHNESS_WARNED: set[str] = set()


def _align8(n: int) -> int:
    return (n + 7) & ~7


@dataclass
class TzAsset:
    """Memory-mapped compiled timezone spatial asset."""

    path: Path
    meta: dict[str, Any]
    zone_names: tuple[str, ...]
    coarse_nx: int
    coarse_ny: int
    sub_div: int
    coarse_grid: np.ndarray
    fine_grid: np.ndarray
    cand_offsets: np.ndarray
    cand_polys: np.ndarray
    poly_zones: np.ndarray
    poly_bboxes: np.ndarray
    poly_ring_offsets: np.ndarray
    ring_pt_offsets: np.ndarray
    ring_lons: np.ndarray
    ring_lats: np.ndarray
    _mmap: mmap.mmap | None = None
    _file: Any = None

    def close(self) -> None:
        empty_i4 = np.empty(0, dtype=np.int32)
        empty_i2 = np.empty(0, dtype=np.int16)
        empty_f4 = np.empty(0, dtype=np.float32)
        self.coarse_grid = empty_i4
        self.fine_grid = empty_i4
        self.cand_offsets = empty_i4
        self.cand_polys = empty_i4
        self.poly_zones = empty_i2
        self.poly_bboxes = empty_f4
        self.poly_ring_offsets = empty_i4
        self.ring_pt_offsets = empty_i4
        self.ring_lons = empty_f4
        self.ring_lats = empty_f4
        if self._mmap is not None:
            self._mmap.close()
            self._mmap = None
        if self._file is not None:
            self._file.close()
            self._file = None

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()

    def check_freshness(self, *, force: bool = False) -> list[str]:
        """Run offline integrity & staleness checks; log warnings once per process."""
        key = str(self.path)
        if not force and key in _FRESHNESS_WARNED:
            return []
        _FRESHNESS_WARNED.add(key)

        warnings_out: list[str] = []

        # 1. Verify all zone names resolve in Python's tzdata/zoneinfo.
        avail = zoneinfo.available_timezones()
        missing = [z for z in self.zone_names if z not in avail]
        if missing:
            msg = (
                f"boreal-tz asset {self.path.name} references {len(missing)} zone(s) "
                f"missing from system tzdata (e.g. {missing[:3]}). Update tzdata or rebuild asset."
            )
            logger.warning(msg)
            warnings_out.append(msg)

        # 2. Optional age threshold check (BOREAL_TZ_MAX_AGE_DAYS, default 365; 0 disables).
        raw_days = os.environ.get("BOREAL_TZ_MAX_AGE_DAYS", "365").strip()
        try:
            max_age_days = int(raw_days)
        except ValueError:
            max_age_days = 365

        built_at_str = self.meta.get("built_at")
        if max_age_days > 0 and isinstance(built_at_str, str):
            try:
                built_dt = datetime.fromisoformat(built_at_str.replace("Z", "+00:00"))
                if built_dt.tzinfo is None:
                    built_dt = built_dt.replace(tzinfo=UTC)
                age_days = (datetime.now(UTC) - built_dt).total_seconds() / 86400.0
                if age_days > max_age_days:
                    msg = (
                        f"boreal-tz spatial asset {self.path.name} is {int(age_days)} days old "
                        f"(built {built_at_str}, threshold {max_age_days}d). "
                        "Run `boreal-tz check-upstream` to check for NRCan / TBB boundary updates."
                    )
                    logger.warning(msg)
                    warnings_out.append(msg)
            except ValueError:
                pass

        return warnings_out


def write_tzbin(
    path: str | Path,
    *,
    meta: dict[str, Any],
    arrays: dict[str, np.ndarray],
) -> Path:
    """Write a ``BTZBIN01`` binary asset file with 8-byte aligned sections."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    header = dict(meta)
    header["format_version"] = FORMAT_VERSION
    sections_meta: dict[str, dict[str, Any]] = {}

    prepared: list[tuple[str, np.ndarray]] = []
    for name, dtype in SECTION_SPECS:
        arr = np.ascontiguousarray(arrays[name], dtype=dtype)
        prepared.append((name, arr))

    # First pass to compute header length with placeholder offsets, then stabilize.
    for _ in range(3):
        header["sections"] = sections_meta
        hdr_bytes = json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
        cursor = _align8(len(MAGIC) + 4 + len(hdr_bytes))
        new_sections: dict[str, dict[str, Any]] = {}
        for name, arr in prepared:
            nbytes = int(arr.nbytes)
            new_sections[name] = {
                "offset": cursor,
                "count": int(arr.size),
                "dtype": arr.dtype.str,
                "nbytes": nbytes,
            }
            cursor = _align8(cursor + nbytes)
        if new_sections == sections_meta:
            break
        sections_meta = new_sections

    header["sections"] = sections_meta
    hdr_bytes = json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    data_start = _align8(len(MAGIC) + 4 + len(hdr_bytes))

    with out_path.open("wb") as fh:
        fh.write(MAGIC)
        fh.write(struct.pack("<I", len(hdr_bytes)))
        fh.write(hdr_bytes)
        pad = data_start - (len(MAGIC) + 4 + len(hdr_bytes))
        if pad > 0:
            fh.write(b"\x00" * pad)

        for name, arr in prepared:
            sec = sections_meta[name]
            pos = fh.tell()
            if pos < sec["offset"]:
                fh.write(b"\x00" * (sec["offset"] - pos))
            fh.write(arr.tobytes(order="C"))
            end_pos = fh.tell()
            aligned_end = _align8(end_pos)
            if aligned_end > end_pos:
                fh.write(b"\x00" * (aligned_end - end_pos))

    return out_path


def load_tzbin(path: str | Path) -> TzAsset:
    """Memory-map a ``BTZBIN01`` asset file into zero-copy NumPy views."""
    in_path = Path(path)
    if not in_path.is_file():
        raise FileNotFoundError(f"boreal-tz asset not found: {in_path}")

    fh = in_path.open("rb")
    try:
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    except Exception:
        fh.close()
        raise

    try:
        if mm[: len(MAGIC)] != MAGIC:
            raise ValueError(f"Invalid boreal-tz asset magic in {in_path}")
        (hdr_len,) = struct.unpack_from("<I", mm, len(MAGIC))
        hdr_start = len(MAGIC) + 4
        hdr_end = hdr_start + hdr_len
        meta = json.loads(mm[hdr_start:hdr_end].decode("utf-8"))
        if int(meta.get("format_version", 0)) != FORMAT_VERSION:
            raise ValueError(f"Unsupported BTZBIN format_version: {meta.get('format_version')}")

        sections = meta["sections"]
        views: dict[str, np.ndarray] = {}
        for name, dtype in SECTION_SPECS:
            sec = sections[name]
            arr = np.frombuffer(
                mm,
                dtype=dtype,
                count=int(sec["count"]),
                offset=int(sec["offset"]),
            )
            views[name] = arr

        return TzAsset(
            path=in_path,
            meta=meta,
            zone_names=tuple(str(z) for z in meta["zone_names"]),
            coarse_nx=int(meta["coarse_nx"]),
            coarse_ny=int(meta["coarse_ny"]),
            sub_div=int(meta["sub_div"]),
            coarse_grid=views["coarse_grid"],
            fine_grid=views["fine_grid"],
            cand_offsets=views["cand_offsets"],
            cand_polys=views["cand_polys"],
            poly_zones=views["poly_zones"],
            poly_bboxes=views["poly_bboxes"],
            poly_ring_offsets=views["poly_ring_offsets"],
            ring_pt_offsets=views["ring_pt_offsets"],
            ring_lons=views["ring_lons"],
            ring_lats=views["ring_lats"],
            _mmap=mm,
            _file=fh,
        )
    except Exception:
        mm.close()
        fh.close()
        raise
