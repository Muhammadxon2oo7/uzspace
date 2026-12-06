#!/usr/bin/env python3
"""Terrain plausibility of the flood map (Earth Engine, run once, online; context only).

    GEE_PROJECT=<your-cloud-project> python scripts/fetch_terrain_check.py --pack <PACK_DIR> --outputs outputs

The brief suggests a Height Above Nearest Drainage (HAND) filter to discard elevated false positives.
This script measures whether such a filter would do anything here, and whether the mapped water
sits in the low ground:

  HAND       MERIT Hydro v1.0.1 `hnd` (90 m)
  elevation  Copernicus DEM GLO-30

Both are resampled (bilinear) to the pack grid and summarised for flood pixels and for the other
eligible pixels (pilot boundary, not permanent water). Writes data/terrain_check.json. Nothing here
changes the flood mask.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import ee
import numpy as np
import rasterio
from rasterio.warp import Resampling, reproject, transform_bounds

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hydro.io import load_pack  # noqa: E402


def fetch(img: ee.Image, region, scale: int, ref) -> np.ndarray:
    url = img.clip(region).getDownloadURL({"format": "GEO_TIFF", "crs": str(ref.crs), "scale": scale, "region": region})
    data = urllib.request.urlopen(url, timeout=300).read()
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        data = z.read(z.namelist()[0])
    out = np.full(ref.shape, np.nan, np.float32)
    with rasterio.MemoryFile(data) as mem, mem.open() as s:
        reproject(s.read(1).astype(np.float32), out, src_transform=s.transform, src_crs=s.crs,
                  dst_transform=ref.transform, dst_crs=ref.crs, resampling=Resampling.bilinear, dst_nodata=np.nan)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--outputs", type=Path, default=Path("outputs"))
    ap.add_argument("--out", type=Path, default=Path("data/terrain_check.json"))
    a = ap.parse_args()
    ee.Initialize(project=os.environ.get("GEE_PROJECT") or sys.exit("set GEE_PROJECT"))

    pack = load_pack(a.pack)
    with rasterio.open(a.outputs / "new_flood_mask.tif") as src:
        flood = src.read(1) == 1
        region = ee.Geometry.Rectangle(list(transform_bounds(src.crs, "EPSG:4326", *src.bounds)))
        hand = fetch(ee.Image("MERIT/Hydro/v1_0_1").select("hnd"), region, 90, src)
        dem = fetch(ee.ImageCollection("COPERNICUS/DEM/GLO30").select("DEM").mosaic()
                    .setDefaultProjection("EPSG:4326", None, 30), region, 30, src)
    el = pack.aoi_mask & ~pack.permanent_water
    wet, dry = flood & el, el & ~flood

    def q(arr, m):
        return [round(float(x), 1) for x in np.nanpercentile(arr[m], [5, 25, 50, 75, 95])]

    res = {
        "sources": {"hand": "MERIT Hydro v1.0.1 hnd (90 m)", "elevation": "Copernicus DEM GLO-30"},
        "percentiles": [5, 25, 50, 75, 95],
        "hand_m": {"flood": q(hand, wet), "not_flooded": q(hand, dry)},
        "elevation_m": {"flood": q(dem, wet), "not_flooded": q(dem, dry)},
        "hand_above_5m_pct": {"flood": round(100 * float(np.nanmean(hand[wet] > 5)), 2),
                              "not_flooded": round(100 * float(np.nanmean(hand[dry] > 5)), 2)},
        "flood_ha_checked": round(float(wet.sum()) / 100, 1),
    }
    a.out.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
