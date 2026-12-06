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

import geopandas as gpd

from hydro import __version__, baselines, exposure, priority, report, sensitivity, validate
from hydro.flood import confidence_breakdown, detect_flood, filter_pack, reservoir_diagnostics
from hydro.io import describe, load_pack
from hydro.vectorize import check_area, mask_to_polygons


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", required=True, type=Path, help="unzipped uzspace_ch1_sardoba_flood_pack directory")
    ap.add_argument("--out", default=Path("outputs"), type=Path, help="output directory (default: outputs/)")
    ap.add_argument("--roads-snapshot", type=Path, default=Path(__file__).resolve().parent / "data/osm_roads_20200501.gpkg",
                    help="OSM roads as of the breach date (scripts/fetch_osm_snapshot.py); used for a date-matched check")
    ap.add_argument("--places", type=Path, default=Path(__file__).resolve().parent / "data/osm_places_sardoba.geojson",
                    help="OSM settlement points (scripts/fetch_osm_places.py); enables the settlement access check")
    ap.add_argument("--skip-sensitivity", action="store_true", help="skip the sensitivity grid (faster)")
    ap.add_argument("--web", action="store_true", help="also export web-ready layers to <out>/web/")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    timings: dict[str, float] = {}

    def lap(name: str, start: float) -> float:
        timings[name] = round(time.perf_counter() - start, 2)
        print(f"  {name:<22} {timings[name]:6.2f} s", flush=True)
        return time.perf_counter()

    print(f"Toshqin {__version__} — Sardoba flood impact pipeline")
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
    if args.roads_snapshot and args.roads_snapshot.exists():
        # Date-matched check: the same footprint over OSM as it was on the breach date.
        # Official totals stay on the pack roads (cross-team comparability).
        snap_roads = gpd.read_file(args.roads_snapshot)
        snap_by = exposure.roads_by_class(snap_roads, exposure.clip_roads(snap_roads, polys))
        snap_tot = exposure.road_totals(snap_by)
        cmp = by_class[["highway", "is_drivable", "exposed_km"]].merge(
            snap_by[["highway", "exposed_km"]].rename(columns={"exposed_km": "exposed_km_osm_20200501"}),
            on="highway", how="outer").fillna({"exposed_km": 0.0, "exposed_km_osm_20200501": 0.0})
        args.out.mkdir(parents=True, exist_ok=True)
        cmp.to_csv(args.out / "road_exposure_osm_20200501.csv", index=False)
        diagnostics.update({
            "osm_20200501_drivable_km": snap_tot["drivable_km"],
            "osm_20200501_all_km": snap_tot["all_km"],
            "osm_20200501_network_km": round(float(snap_roads.length.sum()) / 1000, 2),
            "osm_pack_network_km": round(float(pack.roads.length.sum()) / 1000, 2),
        })
        print(f"  roads on OSM 2020-05-01: drivable {snap_tot['drivable_km']} km, all {snap_tot['all_km']} km")
    t = lap("exposure", t)

    val_table = validate.validation_table(pack, f, flood)
    dev_table = validate.dev_table(pack, f, flood)
    t = lap("validation", t)

    sens = {} if args.skip_sensitivity else sensitivity.run_all(pack, f)
    otsu = sensitivity.otsu_crosscheck(pack, f)
    print("  Otsu cross-check: " + "; ".join(f"{r.rule}: dVV<{r.dvv_drop_db}, post<{r.post_vv_water_db} -> {r.flood_ha:,.0f} ha"
                                            for r in otsu.itertuples()))
    base = baselines.run_baselines(pack, f)
    t = lap("sensitivity_baselines", t)

    timeline = None
    tl_dir = Path(__file__).resolve().parent / "data" / "timeline"
    if (tl_dir / "timeline.json").exists():
        # Context only: later Sentinel-1 passes from Earth Engine (scripts/fetch_flood_timeline.py).
        from hydro import timeline as tl
        timeline = tl.load(pack, flood.mask, tl_dir)
        print("  timeline: " + ", ".join(f"{r.date} {r.flood_ha:,.0f} ha" for r in timeline[0].itertuples()))

    optical = None
    op_dir = Path(__file__).resolve().parent / "data" / "optical"
    if (op_dir / "optical.json").exists():
        # Context only: MODIS (2-4 May) and Landsat (7-8 May) water maps (scripts/fetch_optical_context.py).
        from hydro import optical as op
        optical = op.load(pack, flood.mask, op_dir)
        print("  optical: " + ", ".join(f"{r.date} {r.sensor} x{r.water_vs_radar} ({r.clear_pct_of_aoi:.0f}% clear)"
                                        for r in optical[0].itertuples()))

    # Context only: where the drop rule is blind (strong backscatter rise next to the flood).
    from hydro import rise as rise_mod
    rise_masks, rise_stats = rise_mod.candidates(pack, f, flood)
    print(f"  rise candidates: vegetation {rise_stats['vegetation']['candidate_ha']:,.0f} ha, "
          f"built-up {rise_stats['built_up']['candidate_ha']:,.0f} ha "
          f"(x{rise_stats['vegetation']['enrichment']} vs background)")

    coherence_ctx = None
    coh_dir = Path(__file__).resolve().parent / "data" / "coherence"
    if (coh_dir / "coherence.json").exists():
        # Context only: Sentinel-1 SLC coherence from NASA ASF HyP3 (scripts/fetch_coherence.py).
        from hydro import coherence as coh
        coherence_ctx = coh.load(pack, flood, coh_dir)
        print(f"  coherence: built-up candidates {coherence_ctx[1]['candidate_ha']:,.0f} ha "
              f"(background {coherence_ctx[1]['built_up_far_rate_pct']} %)")

    settlements = crossings = None
    if args.places and args.places.exists():
        # Optional, offline: OSM settlement points saved in data/ (scripts/fetch_osm_places.py).
        from hydro import network
        settlements, crossings, net_summary = network.assess(gpd.read_file(args.places), pack.roads, pack.aoi, polys)
        crossings = crossings.merge(settlements[["osm_id", "isolation_confidence"]].rename(
            columns={"osm_id": "place_osm_id"}), on="place_osm_id", how="left")
        diagnostics.update({f"network_{k}": v for k, v in net_summary.items()})
        iso = settlements[settlements["status"] == "potentially_isolated"]
        print(f"  settlements: {net_summary['places_assessed']} assessed, {len(iso)} potentially isolated "
              f"({', '.join(iso['name'])})")
    t = lap("settlement_access", t)

    district_table = district_ctx = None
    root = Path(__file__).resolve().parent
    if (root / "data/districts_uzb_adm2.geojson").exists():
        # District split of the official figures (scripts/fetch_districts.py) and modelled population
        # context (scripts/fetch_population.py). The district rows add up to the official totals.
        from hydro import districts as dist
        district_table, district_ctx = dist.by_district(pack, flood, roads, root / "data/districts_uzb_adm2.geojson",
                                                        root / "data/population")
        if settlements is not None and district_ctx["_pop"] is not None:
            settlements["residents_within_1km"] = dist.settlement_residents(settlements, district_ctx["_pop"])
        print("  districts: " + ", ".join(f"{r.district} {r.flood_ha:,.0f} ha" for r in district_table.itertuples()))
        if district_ctx["population"]:
            pc = district_ctx["population"]
            print(f"  population (GHS-POP 2020, context): {pc['residents_weighted']:,}-{pc['residents_touching']:,} "
                  f"modelled residents in flooded cells")
    t = lap("districts", t)

    prio = priority.priority_locations(pack, flood, roads, crop_mask, isolating=crossings)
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
    otsu.to_csv(args.out / "otsu_crosscheck.csv", index=False)
    if timeline is not None:
        timeline[0].to_csv(args.out / "flood_timeline.csv", index=False)
    if optical is not None:
        optical[0].to_csv(args.out / "optical_context.csv", index=False)
    import pandas as pd
    pd.DataFrame([{"class": k, **v} for k, v in rise_stats.items() if isinstance(v, dict)]).assign(
        rise_db=rise_stats["rise_db"], near_m=rise_stats["near_m"], far_m=rise_stats["far_m"],
        cropland_rise_3db_pct=rise_stats["cropland_rise_3db_pct"]).to_csv(args.out / "rise_candidates.csv", index=False)
    if coherence_ctx is not None:
        cs = coherence_ctx[1]
        pd.DataFrame(cs["profile"]).to_csv(args.out / "coherence_built_up.csv", index=False)
        report.write_binary_tif(args.out / "coherence_candidates.tif", coherence_ctx[0].astype("uint8"),
                                pack.profile, ~pack.aoi_mask)
    report.write_binary_tif(args.out / "rise_candidates.tif",
                            rise_masks["vegetation"].astype("uint8") + 2 * rise_masks["built_up"].astype("uint8"),
                            pack.profile, ~pack.aoi_mask)
    if settlements is not None:
        cols = ["name", "place", "status", "isolation_confidence", "robust_to_assumptions", "isolated_r250m",
                "isolated_r1000m", "isolated_all_road_classes", "reason", "road_nodes_within_500m", "osm_id"]
        cols += ["residents_within_1km"] if "residents_within_1km" in settlements else []
        sa = settlements[cols].assign(lat=settlements.geometry.y.round(6), lon=settlements.geometry.x.round(6))
        sa.to_csv(args.out / "settlement_access.csv", index=False)
        (args.out / "settlement_access_crossings.geojson").unlink(missing_ok=True)
        crossings.to_crs(4326).to_file(args.out / "settlement_access_crossings.geojson", driver="GeoJSON")
    if district_table is not None:
        district_table.to_csv(args.out / "district_exposure.csv", index=False)
    t = lap("write_outputs", t)

    if args.web:
        from hydro import webexport
        webexport.export(args.out / "web", pack, f, flood, polys, roads, by_class, val_table, prio, info,
                         settlements=settlements, crossings=crossings, timeline=timeline,
                         optical=optical, rise_ctx=(rise_masks, rise_stats), coherence_ctx=coherence_ctx,
                         districts=(district_table, district_ctx) if district_table is not None else None)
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
