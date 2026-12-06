#!/usr/bin/env python3
"""Validate outputs/ against the brief before submission.

    python scripts/check_outputs.py outputs/ [--pack <PACK_DIR>] [--web web/ README.md]

Exit code 0 only if every check passes.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio

REQUIRED = [
    "summary_metrics.csv", "exposed_roads_by_class.csv", "validation_results.csv",
    "priority_locations.csv", "new_flood_extent.gpkg", "exposed_roads.gpkg", "exposed_cropland.tif",
]
TEMPLATE_METRICS = [
    "likely_newly_flooded_area", "potentially_exposed_cropland", "potentially_exposed_drivable_roads",
    "potentially_exposed_all_roads", "diag_correctly_detected_flooding", "diag_false_positives",
    "diag_missed_flooding", "diag_correctly_non_flooded", "diag_uncertain_cases",
]
CATEGORIES = {
    "Correctly detected flooding": "diag_correctly_detected_flooding",
    "False positives": "diag_false_positives",
    "Missed flooding": "diag_missed_flooding",
    "Correctly non-flooded": "diag_correctly_non_flooded",
    "Uncertain cases": "diag_uncertain_cases",
}
FORBIDDEN = re.compile(r"\b(damaged|destroyed|losses|closed|blocked|cannot reach|evacuat\w*|affected famil\w*)\b", re.I)

results: list[tuple[bool, str]] = []


def check(ok: bool, msg: str) -> bool:
    results.append((bool(ok), msg))
    return bool(ok)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outputs", type=Path)
    ap.add_argument("--pack", type=Path, help="optional: compare template order against the pack")
    ap.add_argument("--text", nargs="*", type=Path, default=[], help="files/dirs scanned for forbidden wording")
    a = ap.parse_args()
    o = a.outputs

    for f in REQUIRED:
        check((o / f).exists(), f"file present: {f}")
    if not all(ok for ok, _ in results):
        return report()

    # summary_metrics
    sm = pd.read_csv(o / "summary_metrics.csv")
    check(list(sm.columns) == ["metric", "value", "unit", "notes"], "summary: columns metric,value,unit,notes")
    check(sm["metric"].tolist() == TEMPLATE_METRICS, "summary: 9 template rows in template order")
    if a.pack:
        tpl = pd.read_csv(a.pack / "06_templates/summary_metrics_template.csv")
        check(sm["metric"].tolist() == tpl["metric"].tolist(), "summary: identical to pack template")
    val = dict(zip(sm["metric"], sm["value"]))
    check(all(pd.notna(sm["value"])), "summary: every value filled")
    for m in ("potentially_exposed_drivable_roads", "potentially_exposed_all_roads"):
        note = str(sm.loc[sm.metric == m, "notes"].iloc[0])
        check("indicative" in note.lower(), f"summary: {m} labelled indicative")

    # validation_results
    vr = pd.read_csv(o / "validation_results.csv")
    check(list(vr.columns[:4]) == ["point_id", "suggested_label", "model_output", "category"],
          "validation: first columns point_id,suggested_label,model_output,category")
    check(len(vr) == 36 and vr["point_id"].is_unique, "validation: 36 unique points")
    check(set(vr["category"]) <= set(CATEGORIES), "validation: only the 5 brief categories")
    check(set(vr["model_output"]) <= {"flooded", "non_flooded"}, "validation: model_output flooded/non_flooded")
    unc = vr["category"] == "Uncertain cases"
    check((unc == (vr["suggested_label"] == "uncertain")).all(), "validation: Uncertain <=> suggested_label uncertain")
    counts = vr["category"].value_counts()
    check(sum(counts.get(c, 0) for c in CATEGORIES) == 36, "validation: categories sum to 36")
    check(all(int(float(val[k])) == int(counts.get(c, 0)) for c, k in CATEGORIES.items()),
          "validation: counts match summary diag_* values")

    # roads
    rc = pd.read_csv(o / "exposed_roads_by_class.csv")
    check(list(rc.columns) == ["highway", "is_drivable", "exposed_km"], "roads: columns highway,is_drivable,exposed_km")
    check(rc["highway"].is_unique, "roads: one row per class")
    drv = rc.loc[rc["is_drivable"].astype(str).str.lower() == "true", "exposed_km"].sum()
    check(abs(rc["exposed_km"].sum() - float(val["potentially_exposed_all_roads"])) < 0.02, "roads: class sum == all-roads total")
    check(abs(drv - float(val["potentially_exposed_drivable_roads"])) < 0.02, "roads: drivable sum == drivable total")
    nd = {"service", "track", "path", "footway", "construction"}
    flagged = rc[rc["highway"].isin(nd) & (rc["is_drivable"].astype(str).str.lower() == "true")]
    check(flagged.empty, "roads: service/track/path/footway/construction not drivable")

    # vectors / rasters CRS
    fe = gpd.read_file(o / "new_flood_extent.gpkg")
    er = gpd.read_file(o / "exposed_roads.gpkg")
    check(fe.crs is not None and fe.crs.to_epsg() == 32642, "new_flood_extent.gpkg in EPSG:32642")
    check(er.crs is not None and er.crs.to_epsg() == 32642, "exposed_roads.gpkg in EPSG:32642")
    vec_ha = fe.area.sum() / 10_000
    check(abs(vec_ha - float(val["likely_newly_flooded_area"])) / max(vec_ha, 1) < 0.005,
          f"flood polygons area ({vec_ha:,.1f} ha) == summary area (< 0.5 %)")
    check(abs(er.length.sum() / 1000 - float(val["potentially_exposed_all_roads"])) < 0.05,
          "exposed_roads.gpkg length == all-roads total")
    with rasterio.open(o / "exposed_cropland.tif") as src:
        arr = src.read(1)
        check(src.crs.to_epsg() == 32642, "exposed_cropland.tif in EPSG:32642")
        ha = float((arr == 1).sum()) * abs(src.transform.a * src.transform.e) / 10_000
        check(set(np.unique(arr)) <= {0, 1, 255}, "exposed_cropland.tif is binary (+255 outside AOI)")
        check(abs(ha - float(val["potentially_exposed_cropland"])) < 0.2, "exposed_cropland.tif area == summary cropland")

    # priority
    fe = gpd.read_file(o / "new_flood_extent.gpkg")
    check(bool(fe.is_valid.all()), "flood extent: every polygon is a valid geometry")
    pl = pd.read_csv(o / "priority_locations.csv")
    cols = ["location_id", "lat", "lon", "asset_type", "priority_rank", "priority_reason", "confidence", "notes"]
    check(list(pl.columns) == cols, "priority: template columns in order")
    check(len(pl) >= 10, f"priority: >= 10 locations ({len(pl)})")
    check(pl["asset_type"].isin(["road", "cropland", "settlement_edge", "mixed"]).all(), "priority: asset_type allowed values")
    check(pl["confidence"].isin(["high", "medium", "uncertain"]).all(), "priority: confidence allowed values")
    check(pl["priority_rank"].tolist() == list(range(1, len(pl) + 1)), "priority: ranks 1..N")
    check(pl["lat"].between(40.30, 40.70).all() and pl["lon"].between(68.15, 68.65).all(), "priority: lat/lon in WGS84 near AOI")
    pts = gpd.GeoDataFrame(pl, geometry=gpd.points_from_xy(pl.lon, pl.lat), crs=4326).to_crs(32642)
    d = pts.geometry.apply(lambda g: pts.geometry.distance(g).replace(0, np.inf).min())
    check(d.min() >= 499, f"priority: locations >= 500 m apart (min {d.min():.0f} m)")
    check(pl["priority_reason"].str.len().gt(10).all(), "priority: every row has a reason")

    # Optional context table: the district rows must add up to the official totals.
    if (o / "district_exposure.csv").exists():
        de = pd.read_csv(o / "district_exposure.csv")
        check(abs(de["flood_ha"].sum() - float(val["likely_newly_flooded_area"])) < 0.5
              and abs(de["cropland_ha"].sum() - float(val["potentially_exposed_cropland"])) < 0.5
              and abs(de["roads_drivable_km"].sum() - float(val["potentially_exposed_drivable_roads"])) < 0.05
              and abs(de["roads_all_km"].sum() - float(val["potentially_exposed_all_roads"])) < 0.05,
              "districts: rows add up to the official flood, cropland and road totals")

    # wording
    files = []
    for p in a.text:
        files += [p] if p.is_file() else [q for q in p.rglob("*") if q.suffix in {".md", ".html", ".js", ".json", ".csv", ".txt"}]
    files += [o / "summary_metrics.csv", o / "priority_locations.csv"]
    hits = []
    for fp in files:
        for i, line in enumerate(fp.read_text(errors="ignore").splitlines(), 1):
            if FORBIDDEN.search(line) and "not establish" not in line.lower() and not any(x in line.lower() for x in ("never", "do not write")):
                hits.append(f"{fp}:{i}: {line.strip()[:100]}")
    check(not hits, "wording: no damage/closure/evacuation claims" + ("".join("\n      " + h for h in hits[:10])))

    return report()


def report() -> int:
    for ok, msg in results:
        print(("  OK    " if ok else "  FAIL  ") + msg)
    n_fail = sum(not ok for ok, _ in results)
    print(f"\n{len(results) - n_fail}/{len(results)} checks passed" + ("" if n_fail else " — ready to submit"))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
