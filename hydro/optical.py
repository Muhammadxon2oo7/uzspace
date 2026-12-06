"""Optical context: MODIS near the peak (2-4 May) and Landsat after the radar pass (7-8 May).

Reads the water maps saved by scripts/fetch_optical_context.py (0 dry, 1 water, 255 cloud/no data,
on the pack grid) and compares them with the official 5 May radar mask, ONLY where the optical
image is clear:

  new water      = optical water AND NOT water on the pre-event day (30 April, same sensor family)
                   AND eligible area (pilot boundary, valid SAR, not permanent water)
  clear_pct      = share of the pilot boundary that is cloud-free on that date
  water_vs_radar = new water / radar flood, both counted inside the same clear area
                   (> 1 before 5 May: more water than the radar saw on 5 May)
  radar_seen_pct = share of radar flood pixels (in the clear area) that the optical map calls water

MODIS pixels are 250 m, so its numbers are coarse; Landsat 7 has scan-line gaps (no data).
Context only — official numbers come from the pack.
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

FAMILY = {"modis_terra": "modis", "modis_aqua": "modis", "landsat7": "landsat", "landsat8": "landsat"}
SENSOR_NAME = {"modis_terra": "MODIS Terra", "modis_aqua": "MODIS Aqua", "landsat7": "Landsat 7", "landsat8": "Landsat 8"}


def _read(pack: Pack, path: Path) -> np.ndarray:
    with rasterio.open(path) as src:
        if src.shape != pack.shape or src.transform != pack.transform:
            raise ValueError(f"{path.name} is not on the pack grid")
        return src.read(1)


def load(pack: Pack, official: np.ndarray, folder: Path) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    meta = json.loads((folder / "optical.json").read_text())
    el = eligible_area(pack)
    aoi_px = float(pack.aoi_mask.sum())
    pre = {}
    for m in meta["dates"]:
        if m["role"] == "pre":
            a = _read(pack, folder / m["file"])
            pre[FAMILY[m["sensor"]]] = a == 1
    rows, masks = [], {}
    for m in meta["dates"]:
        if m["role"] != "post":
            continue
        a = _read(pack, folder / m["file"])
        clear = (a != 255) & el
        new = (a == 1) & clear & ~pre.get(FAMILY[m["sensor"]], np.zeros_like(clear))
        if FAMILY[m["sensor"]] == "landsat":  # same 0.5 ha minimum patch as the radar map
            new = remove_small_patches(new, PARAMS.mmu_px, PARAMS.connectivity)
        radar_clear = official & clear
        rows.append({
            "date": m["date"], "sensor": SENSOR_NAME[m["sensor"]], "resolution_m": m["resolution_m"],
            "clear_pct_of_aoi": round(100 * float((clear & pack.aoi_mask).sum()) / aoi_px, 1),
            "new_water_ha_clear": round(float(new.sum()) * HA_PER_PIXEL, 1),
            "radar_flood_ha_clear": round(float(radar_clear.sum()) * HA_PER_PIXEL, 1),
            "water_vs_radar": round(float(new.sum()) / max(float(radar_clear.sum()), 1), 2),
            "radar_seen_pct": round(100 * float((new & radar_clear).sum()) / max(float(radar_clear.sum()), 1), 1),
            "source": m["source"],
        })
        masks[f"{m['sensor']}_{m['date'].replace('-', '')}"] = np.where(a == 255, 255, new.astype(np.uint8)).astype(np.uint8)
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df["note"] = np.where(df["clear_pct_of_aoi"] < 15, "too cloudy to interpret (< 15 % of the pilot area clear)",
                          np.where(df["date"] < "2020-05-05", "before the radar pass (closer to the peak)",
                                   "after the radar pass (independent optical check)"))
    return df, masks
