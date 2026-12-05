"""Flood recession after 5 May (context layer, not an official number).

Reads the rule masks saved by scripts/fetch_flood_timeline.py (Earth Engine, Sentinel-1 GRD sigma0
converted to gamma0, same directional rule, pre image from the same orbit) and applies the same
offline masks as the official map: pilot boundary, valid SAR, permanent water, 0.5 ha MMU.

The 5 May pass doubles as a calibration: the same rule on a different processing chain should
reproduce the pack-based official mask.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio

from .config import HA_PER_PIXEL, PARAMS
from .flood import eligible_area, remove_small_patches
from .io import Pack


def load(pack: Pack, official: np.ndarray, folder: Path) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    meta = json.loads((folder / "timeline.json").read_text())
    el = eligible_area(pack)
    rows, masks = [], {}
    for m in meta["passes"]:
        with rasterio.open(folder / m["file"]) as src:
            if src.shape != pack.shape or src.transform != pack.transform:
                raise ValueError(f"{m['file']} is not on the pack grid")
            a = src.read(1)
        nodata_pct = 100 * float(((a == 255) & pack.aoi_mask).sum()) / float(pack.aoi_mask.sum())
        mask = remove_small_patches((a == 1) & el, PARAMS.mmu_px, PARAMS.connectivity)
        inter = float((mask & official).sum())
        rows.append({
            "date": m["date"], "relative_orbit": m["relative_orbit"], "pre_date": m["pre_date"],
            "flood_ha": round(float(mask.sum()) * HA_PER_PIXEL, 1),
            "official_still_flooded_pct": round(100 * inter / max(float(official.sum()), 1), 1),
            "iou_with_official": round(inter / max(float((mask | official).sum()), 1), 2),
            "nodata_in_aoi_pct": round(nodata_pct, 1),
        })
        masks[m["date"]] = mask
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df["note"] = np.where(df["date"] == "2020-05-05", "calibration: same date as the official map",
                          np.where(df["relative_orbit"] == 151, "same orbit as the official pair",
                                   "different orbit/geometry (ascending)"))
    return df, masks
