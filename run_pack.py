#!/usr/bin/env python3
"""Run the full Hydrolitics pipeline on the official data pack.

    python run_pack.py --pack /path/to/uzspace_ch1_sardoba_flood_pack --out outputs/

Offline, CPU only. Writes the seven required files plus diagnostics to --out.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from hydro import __version__
from hydro import baselines, exposure, priority, report, sensitivity, validate
from hydro.flood import confidence_breakdown, detect_flood, filter_pack, reservoir_diagnostics
from hydro.io import describe, load_pack
from hydro.vectorize import check_area, mask_to_polygons


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", required=True, type=Path, help="unzipped uzspace_ch1_sardoba_flood_pack directory")
    ap.add_argument("--out", default=Path("outputs"), type=Path, help="output directory (default: outputs/)")
    ap.add_argument("--skip-sensitivity", action="store_true", help="skip the sensitivity grid (faster)")
    ap.add_argument("--web", action="store_true", help="also export web-ready layers to <out>/web/")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    timings: dict[str, float] = {}

    def lap(name: str, start: float) -> float:
        timings[name] = round(time.perf_counter() - start, 2)
        print(f"  {name:<22} {timings[name]:6.2f} s", flush=True)
        return time.perf_counter()

    print(f"Hydrolitics {__version__} — Sardoba flood impact pipeline")
    t = time.perf_counter()
    pack = load_pack(args.pack)
    for k, v in describe(pack).items():
        print(f"    {k}: {v}")
    t = lap("load", t)

    f = filter_pack(pack)
    t = lap("lee_filter", t)

    flood = detect_flood(pack, f)
    diagnostics = {**reservoir_diagnostics(pack, f, flood), **confidence_breakdown(flood)}
    t = lap("flood_mask", t)

    polys = mask_to_polygons(pack, flood.mask)
    area_check = check_area(polys, flood.mask)
    if area_check["diff_pct"] > 0.5:
        raise RuntimeError(f"vector/raster area mismatch: {area_check}")
    t = lap("vectorize", t)

    crop_mask, _ = exposure.cropland_exposure(pack, flood.mask)
    roads = exposure.clip_roads(pack.roads, polys)
    by_class = exposure.roads_by_class(pack.roads, roads)
    t = lap("exposure", t)

    val_table = validate.validation_table(pack, f, flood)
    dev_table = validate.dev_table(pack, f, flood)
    t = lap("validation", t)

    sens = {} if args.skip_sensitivity else sensitivity.run_all(pack, f)
    base = baselines.run_baselines(pack, f)
    t = lap("sensitivity_baselines", t)

    prio = priority.priority_locations(pack, flood, roads, crop_mask)
    t = lap("priority", t)

    if args.skip_sensitivity:
        # Reuse the tables from the last full run so ranges in the reports stay honest.
        import pandas as pd
        saved = {n: args.out / f"sensitivity_{n}.csv" for n in ("thresholds", "filter", "mmu")}
        if all(p.exists() for p in saved.values()):
            sens = {n: pd.read_csv(p) for n, p in saved.items()}
            print("  sensitivity: reusing tables from the previous full run")
        else:
            sens = {"thresholds": pd.DataFrame({"dvv_drop_db": [-3.0], "flood_ha": [round(flood.area_ha, 1)]})}
            print("  sensitivity: skipped — ranges collapse to the frozen value (run without --skip-sensitivity)")
    info = report.write_all(args.out, pack, f, flood, polys, roads, by_class, crop_mask, val_table,
                            dev_table, prio, sens, base, diagnostics, timings)
    t = lap("write_outputs", t)

    if args.web:
        from hydro import webexport
        webexport.export(args.out / "web", pack, f, flood, polys, roads, by_class, val_table, prio, info)
        t = lap("web_export", t)

    timings["total"] = round(time.perf_counter() - t0, 2)
    s = info["summary"]
    print("\nResults (inside the pilot boundary, EPSG:32642)")
    print(f"  Likely newly flooded area           {s['likely_newly_flooded_area']:>10,.1f} ha")
    print(f"  Potentially exposed cropland        {s['potentially_exposed_cropland']:>10,.1f} ha")
    print(f"  Potentially exposed drivable roads  {s['potentially_exposed_drivable_roads']:>10,.2f} km  (indicative)")
    print(f"  Potentially exposed all roads       {s['potentially_exposed_all_roads']:>10,.2f} km  (indicative)")
    print("  Sample check (36 points): " + ", ".join(
        f"{k.replace('diag_', '').replace('_', ' ')}={v}" for k, v in s.items() if k.startswith("diag_")))
    print(f"\nDone in {timings['total']:.1f} s -> {args.out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
