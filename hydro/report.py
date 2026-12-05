"""Write every artefact under outputs/ in the exact formats the brief asks for."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio

from . import __version__
from .config import CRS_ANALYSIS, EVENT, HA_PER_PIXEL, PARAMS
from .validate import CATEGORIES, category_counts

PRIORITY_COLUMNS = ["location_id", "lat", "lon", "asset_type", "priority_rank",
                    "priority_reason", "confidence", "notes"]

SUMMARY_NOTES = {
    "likely_newly_flooded_area": "Sentinel-1 dVV < -3 dB AND post VV < -15 dB (Lee 5x5), permanent_water_mask == 1 excluded, patches >= 0.5 ha; 5 May 2020 = 4 days after breach, not peak extent",
    "potentially_exposed_cropland": "Flood mask x cropland_mask_2020.tif == 1 (ESA WorldCover 2020 class 40, matches event year)",
    "potentially_exposed_drivable_roads": "INDICATIVE: osm_roads.gpkg is_drivable == True, geometry clipped to flood polygons; OSM post-dates May 2020",
    "potentially_exposed_all_roads": "INDICATIVE: all OSM highway classes, clipped length; see exposed_roads_by_class.csv",
    "diag_correctly_detected_flooding": "36-point sample check: describes the sample only, not area-wide accuracy",
    "diag_false_positives": "Reference non_flooded / map flooded",
    "diag_missed_flooding": "Reference flooded / map non_flooded",
    "diag_correctly_non_flooded": "Reference non_flooded / map non_flooded",
    "diag_uncertain_cases": "Only points with suggested_label == uncertain",
}


def write_summary(template: Path, out: Path, values: dict) -> pd.DataFrame:
    """Fill the official template: same rows, same order, same columns."""
    tpl = pd.read_csv(template, dtype=str, keep_default_na=False)
    # Store as text so counts stay integers ("10", not "10.0") next to float metrics.
    tpl["value"] = tpl["metric"].map(lambda m: str(values[m]))
    tpl["notes"] = tpl["metric"].map(lambda m: SUMMARY_NOTES.get(m, "")).where(
        tpl["metric"].map(lambda m: m in SUMMARY_NOTES), tpl["notes"])
    tpl.to_csv(out, index=False)
    return tpl


def write_binary_tif(path: Path, arr: np.ndarray, profile: dict, nodata_mask: np.ndarray | None = None) -> None:
    prof = {k: profile[k] for k in ("crs", "transform", "width", "height")}
    prof.update(driver="GTiff", dtype="uint8", count=1, nodata=255, compress="deflate", tiled=True)
    data = arr.astype("uint8")
    if nodata_mask is not None:
        data = np.where(nodata_mask, 255, data).astype("uint8")
    with rasterio.open(path, "w", **prof) as dst:
        dst.write(data, 1)


def _git_commit() -> str | None:
    """Commit of the code that produced these outputs (+ "-dirty" if the tree had local edits)."""
    import subprocess
    root = Path(__file__).resolve().parent.parent
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no", "--", "hydro", "run_pack.py"],
                               cwd=root, capture_output=True, text=True).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return None


def write_all(out_dir: Path, pack, f, flood, flood_polys, exposed_roads, by_class, crop_mask,
              val_table, dev_table, priority, sens: dict, baselines: dict, diagnostics: dict,
              timings: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    outside = ~pack.aoi_mask

    # --- rasters -----------------------------------------------------------------
    write_binary_tif(out_dir / "exposed_cropland.tif", crop_mask, pack.profile, outside)
    write_binary_tif(out_dir / "new_flood_mask.tif", flood.mask, pack.profile, outside)
    write_binary_tif(out_dir / "flood_confidence.tif", flood.confidence, pack.profile, outside)

    # --- vectors -----------------------------------------------------------------
    for p in ("new_flood_extent.gpkg", "exposed_roads.gpkg"):
        (out_dir / p).unlink(missing_ok=True)
    flood_polys.to_file(out_dir / "new_flood_extent.gpkg", layer="new_flood_extent", driver="GPKG")
    exposed_roads.to_crs(CRS_ANALYSIS).to_file(out_dir / "exposed_roads.gpkg", layer="exposed_roads", driver="GPKG")

    # --- tables --------------------------------------------------------------------
    by_class[["highway", "is_drivable", "exposed_km"]].to_csv(out_dir / "exposed_roads_by_class.csv", index=False)

    val_table.to_csv(out_dir / "validation_results.csv", index=False)
    dev_table.to_csv(out_dir / "dev_results.csv", index=False)

    priority[PRIORITY_COLUMNS].to_csv(out_dir / "priority_locations.csv", index=False)
    (out_dir / "priority_locations.geojson").unlink(missing_ok=True)
    priority.to_file(out_dir / "priority_locations.geojson", driver="GeoJSON")

    counts = category_counts(val_table)
    drivable = round(float(by_class.loc[by_class["is_drivable"], "exposed_km"].sum()), 2)
    all_roads = round(float(by_class["exposed_km"].sum()), 2)
    flood_ha = round(flood.area_ha, 1)
    crop_ha = round(float(crop_mask.sum()) * HA_PER_PIXEL, 1)
    values = {
        "likely_newly_flooded_area": flood_ha,
        "potentially_exposed_cropland": crop_ha,
        "potentially_exposed_drivable_roads": drivable,
        "potentially_exposed_all_roads": all_roads,
        "diag_correctly_detected_flooding": counts["Correctly detected flooding"],
        "diag_false_positives": counts["False positives"],
        "diag_missed_flooding": counts["Missed flooding"],
        "diag_correctly_non_flooded": counts["Correctly non-flooded"],
        "diag_uncertain_cases": counts["Uncertain cases"],
    }
    write_summary(pack.paths.tpl_summary, out_dir / "summary_metrics.csv", values)

    # --- sensitivity & baselines ---------------------------------------------------
    for name, table in sens.items():
        table.to_csv(out_dir / f"sensitivity_{name}.csv", index=False)
    thr = sens["thresholds"]
    pm1 = thr[thr["dvv_drop_db"] == PARAMS.dvv_drop_db]["flood_ha"]

    from .validate import sample_mask, score_dev  # local import keeps module graph simple

    rows = [{"method": "toshqin (frozen)", "description": "dVV < -3 dB AND post VV < -15 dB, permanent water masked",
             "area_ha": flood_ha, "inside_permanent_water_ha": 0.0, "dev": "%d/%d" % score_dev(pack, flood.mask),
             **{c: counts[c] for c in CATEGORIES}}]
    for name, b in baselines.items():
        pred = sample_mask(pack, b["mask"], pack.val_points)
        bc = {c: 0 for c in CATEGORIES}
        from .validate import category as _cat
        for ref, pr in zip(pack.val_points["suggested_label"], pred):
            bc[_cat(ref, "flooded" if pr else "non_flooded")] += 1
        rows.append({"method": name, "description": b["description"], "area_ha": b["area_ha"],
                     "inside_permanent_water_ha": b["inside_permanent_water_ha"],
                     "dev": "%d/%d" % score_dev(pack, b["mask"]), **bc})
    baseline_df = pd.DataFrame(rows)
    baseline_df.to_csv(out_dir / "baseline_comparison.csv", index=False)

    # --- extra metrics (kept out of the official template on purpose) -------------
    extra = {
        "flood_area_range_post_vv_pm1db_ha": f"{pm1.min():.1f}-{pm1.max():.1f}",
        "flood_area_range_full_grid_ha": f"{thr['flood_ha'].min():.1f}-{thr['flood_ha'].max():.1f}",
        "builtup_in_flood_ha": round(float((flood.mask & (pack.worldcover == 50)).sum()) * HA_PER_PIXEL, 1),
        "flood_patches": len(flood_polys),
        "removed_by_mmu_ha": round(flood.removed_by_mmu_px * HA_PER_PIXEL, 1),
        "aoi_ha": round(float(pack.aoi.area.sum()) / 10_000, 1),
        "flood_share_of_aoi_pct": round(100 * flood_ha / (float(pack.aoi.area.sum()) / 10_000), 2),
        **diagnostics,
    }
    pd.DataFrame([{"metric": k, "value": v} for k, v in extra.items()]).to_csv(out_dir / "extra_metrics.csv", index=False)

    run_info = {
        "pipeline_version": __version__,
        "git_commit": _git_commit(),
        "event": EVENT,
        "params": PARAMS.to_dict(),
        "crs": CRS_ANALYSIS,
        "summary": values,
        "extra": extra,
        "timings_s": timings,
        "independence": "Detection uses Sentinel-1 only. Sentinel-2 (2020-04-19, 2020-05-04) is not used, "
                        "so the 36-point sample check is independent of the method.",
    }
    (out_dir / "run_info.json").write_text(json.dumps(run_info, indent=2, default=str))
    return run_info
