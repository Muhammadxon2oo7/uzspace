"""Water between buildings from Sentinel-1 coherence loss (context, never counted).

Backscatter alone cannot see water between buildings: wall and water form a corner reflector and the
image stays bright. Interferometric coherence can (Chini et al. 2019). Buildings keep their phase
from one pass to the next (coherence ~0.8), and water standing between them destroys it.

  reference pair  11 Apr -> 23 Apr 2020  (both before the breach)
  co-event pair   23 Apr -> 5 May 2020   (spans the breach and the 2 May peak)

  candidate = WorldCover built-up (50) AND eligible (pilot boundary, not permanent water)
              AND NOT already in the flood map
              AND reference coherence >= 0.5 (a stable surface to begin with)
              AND co-event coherence < 0.3 (lost)
              AND patch >= 0.1 ha

Because the co-event pair spans 1-5 May, the loss also records water that had drained by 5 May.
Coherence is computed on 40 m pixels (10x2 looks), so built-up pixels right at the flood edge share
pixels with flooded fields; the distance profile in `stats` shows the signal well beyond that scale.

Cropland is NOT mapped this way: crop growth, irrigation and 37 mm of rain decorrelate fields
anyway (background rate reported as `cropland_far_rate_pct`).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import Resampling, reproject
from scipy.ndimage import distance_transform_edt

from .config import HA_PER_PIXEL
from .flood import FloodResult, eligible_area, remove_small_patches
from .io import Pack

STABLE = 0.5
LOST = 0.3
MIN_PX = 10
FAR_M = 3000.0
BANDS_M = ((0, 100), (100, 300), (300, 1000), (1000, 3000), (3000, None))


def _onto_pack(pack: Pack, path: Path) -> np.ndarray:
    out = np.full(pack.shape, np.nan, np.float32)
    with rasterio.open(path) as src:
        a = src.read(1).astype(np.float32)
        a[a == 255] = np.nan
        reproject(a / 100, out, src_transform=src.transform, src_crs=src.crs, src_nodata=np.nan,
                  dst_transform=pack.transform, dst_crs=pack.profile["crs"], dst_nodata=np.nan,
                  resampling=Resampling.bilinear)
    return out


def load(pack: Pack, flood: FloodResult, folder: Path) -> tuple[np.ndarray, dict]:
    meta = json.loads((folder / "coherence.json").read_text())
    by_role = {m["role"]: _onto_pack(pack, folder / m["file"]) for m in meta["pairs"]}
    ref, co = by_role["reference"], by_role["co_event"]
    valid = np.isfinite(ref) & np.isfinite(co)
    el = eligible_area(pack) & valid
    with np.errstate(invalid="ignore"):
        loss = (ref >= STABLE) & (co < LOST)
    dist_m = distance_transform_edt(~flood.mask) * abs(pack.transform.a)
    built = pack.worldcover == 50
    dry_built = el & built & ~flood.mask
    cand = remove_small_patches(loss & dry_built, MIN_PX)

    profile = []
    for lo, hi in BANDS_M:
        band = dry_built & (dist_m > lo) & ((dist_m <= hi) if hi is not None else True)
        profile.append({"from_m": lo, "to_m": hi,
                        "built_up_ha": round(float(band.sum()) * HA_PER_PIXEL, 1),
                        "median_reference": round(float(np.nanmedian(ref[band])), 2) if band.any() else None,
                        "median_co_event": round(float(np.nanmedian(co[band])), 2) if band.any() else None,
                        "loss_pct": round(100 * float(loss[band].mean()), 1) if band.any() else None})
    in_flood = el & built & flood.mask
    far_built = dry_built & (dist_m > FAR_M)
    far_crop = el & pack.cropland & ~flood.mask & (dist_m > FAR_M)
    far_rate = float(loss[far_built].mean()) if far_built.any() else 0.0
    stats = {
        "stable_min": STABLE, "lost_max": LOST, "min_patch_ha": MIN_PX * HA_PER_PIXEL, "pixel_m": 40,
        "pairs": [m["pair"] for m in meta["pairs"]],
        "candidate_ha": round(float(cand.sum()) * HA_PER_PIXEL, 1),
        "candidate_within_500m_ha": round(float((cand & (dist_m <= 500)).sum()) * HA_PER_PIXEL, 1),
        "built_up_dry_ha": round(float(dry_built.sum()) * HA_PER_PIXEL, 1),
        "built_up_in_flood_loss_pct": round(100 * float(loss[in_flood].mean()), 1) if in_flood.any() else None,
        "built_up_far_rate_pct": round(100 * far_rate, 2),
        "background_ha": round(far_rate * float(dry_built.sum()) * HA_PER_PIXEL, 1),
        "cropland_far_rate_pct": round(100 * float(loss[far_crop].mean()), 1) if far_crop.any() else None,
        "flood_map_loss_pct": round(100 * float(loss[el & flood.mask].mean()), 1),
        "profile": profile,
        "valid_pct_of_aoi": round(100 * float(valid[pack.aoi_mask].mean()), 1),
    }
    return cand, stats
