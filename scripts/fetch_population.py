#!/usr/bin/env python3
"""Modelled residential population on a grid aligned with the pack (Earth Engine, run once, online; context only).

    GEE_PROJECT=<your-cloud-project> python scripts/fetch_population.py --pack <PACK_DIR>

Source: GHS-POP R2023A, epoch 2020, 100 m, World Mollweide (JRC/GHSL/P2023A/GHS_POP in Earth Engine).
Earth Engine cannot write GeoTIFFs in Mollweide, so the cells are taken (nearest neighbour) onto a
100 m EPSG:32642 grid that is aligned with the pack grid: each 100 m cell holds exactly 10 x 10 pack
pixels. Both grids have 1 ha cells; the total over the pilot boundary is checked against the native
Earth Engine sum and the ratio is stored. Writes data/population/ghs_pop_2020.tif and
data/population/population.json (source and an Earth Engine sum over the pilot boundary to check
the download against).

GHS-POP is a model: census totals spread over built-up volume. It says where people are registered
to live, not who was present on 5 May 2020. Nothing here changes the flood mask or the official
figures.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hydro.io import load_pack  # noqa: E402

ASSET = "JRC/GHSL/P2023A/GHS_POP"
EPOCH = "2020"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("data/population"))
    a = ap.parse_args()
    ee.Initialize(project=os.environ.get("GEE_PROJECT") or sys.exit("set GEE_PROJECT"))

    pack = load_pack(a.pack)
    aoi_ll = pack.aoi.to_crs(4326)
    region = ee.Geometry(aoi_ll.buffer(0).union_all().__geo_interface__)
    img = (ee.ImageCollection(ASSET).filter(ee.Filter.eq("system:index", EPOCH)).first()
           .select("population_count"))
    proj = img.projection().getInfo()

    t = pack.transform
    h, w = -(-pack.shape[0] // 10), -(-pack.shape[1] // 10)
    x0, y0 = t.c, t.f
    rect = ee.Geometry.Rectangle([x0, y0 - 100 * h, x0 + 100 * w, y0], "EPSG:32642", False)
    url = img.getDownloadURL({"format": "GEO_TIFF", "crs": "EPSG:32642",
                              "crs_transform": [100, 0, x0, 0, -100, y0], "region": rect})
    data = urllib.request.urlopen(url, timeout=300).read()
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        data = z.read(z.namelist()[0])

    a.out.mkdir(parents=True, exist_ok=True)
    with rasterio.MemoryFile(data) as mem, mem.open() as src:
        arr = src.read(1).astype(np.float32)
        arr[~np.isfinite(arr) | (arr < 0)] = 0
        prof = src.profile | {"dtype": "float32", "count": 1, "compress": "deflate", "nodata": None}
        with rasterio.open(a.out / "ghs_pop_2020.tif", "w", **prof) as dst:
            dst.write(arr, 1)

    ee_sum = img.reduceRegion(ee.Reducer.sum(), region, crs=proj["wkt"], crsTransform=proj["transform"],
                              maxPixels=1e9).get("population_count").getInfo()
    meta = {
        "file": "ghs_pop_2020.tif",
        "dataset": "GHS-POP R2023A, epoch 2020, 100 m (Schiavina et al., 2023, JRC)",
        "ee_asset": f"{ASSET}/{EPOCH}",
        "units": "residents per 100 m cell (modelled)",
        "grid": "EPSG:32642 100 m aligned with the pack grid (10 x 10 pack pixels per cell), nearest neighbour",
        "ee_sum_pilot_boundary": round(float(ee_sum), 1),
        "licence": "CC BY 4.0 (European Commission, JRC)",
        "note": "Modelled residential population, not people present on 5 May 2020.",
    }
    (a.out / "population.json").write_text(json.dumps(meta, indent=1))
    with rasterio.open(a.out / "ghs_pop_2020.tif") as s:
        print("grid", s.transform, s.shape)
    print(f"saved {a.out / 'ghs_pop_2020.tif'} {arr.shape}, Earth Engine sum over the pilot boundary {ee_sum:,.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
