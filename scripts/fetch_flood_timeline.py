#!/usr/bin/env python3
"""Flood recession after 5 May from later Sentinel-1 passes (Earth Engine, run once, online).

    pip install -r requirements-online.txt
    GEE_PROJECT=<your-cloud-project> python scripts/fetch_flood_timeline.py --pack <PACK_DIR> --out data/timeline

For each post-breach pass the same directional rule is applied against a pre-event image from the
SAME relative orbit (identical geometry):

    dVV = post - pre < -3 dB  AND  post VV < -15 dB     (5x5 boxcar in linear power)

Earth Engine's COPERNICUS/S1_GRD is sigma0 (ellipsoid), the pack is gamma0 RTC. On the flat
Syrdarya plain we convert with the incidence angle, gamma0 = sigma0 - 10 log10(cos theta).
The 5 May pass is processed too, as a calibration against the pack-based official mask.

Masks are written as uint8 GeoTIFFs on the pack's exact 10 m grid (1 = rule passed, 0 = no,
255 = no data); permanent water, the pilot boundary and the 0.5 ha MMU are applied offline by the
pipeline exactly as for the official map. These layers are context only — official numbers come
from the pack.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import ee
import numpy as np
import rasterio
from rasterio.warp import Resampling, reproject, transform_bounds

# Last pre-breach pass per orbit. Orbit 49 (10 and 22 May) is left out: it covers only ~12 % of the
# pilot boundary.
PRE = {151: "2020-04-23", 71: "2020-04-29"}
POST = [("2020-05-05", 151), ("2020-05-11", 71), ("2020-05-17", 151), ("2020-05-29", 151)]


def s1_gamma0(date: str, orbit: int, region) -> ee.Image:
    col = (ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(region)
           .filterDate(date, ee.Date(date).advance(1, "day"))
           .filter(ee.Filter.eq("instrumentMode", "IW"))
           .filter(ee.Filter.eq("relativeOrbitNumber_start", orbit))
           .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV")))
    # mosaic() drops the native projection (default: 1-degree EPSG:4326), which would break the
    # pixel-based focal filter — restore the scene's own 10 m projection.
    img = col.mosaic().setDefaultProjection(col.first().select("VV").projection())
    lin = ee.Image(10).pow(img.select("VV").divide(10))
    lin = lin.focalMean(radius=2, kernelType="square", units="pixels")          # 5x5 boxcar
    sigma0_db = lin.log10().multiply(10)
    gamma0_db = sigma0_db.subtract(img.select("angle").multiply(3.141592653589793 / 180).cos().log10().multiply(10))
    return gamma0_db.rename("vv")


def download(img: ee.Image, profile: dict, region, path: Path) -> None:
    """Fetch at 10 m in the pack CRS, then resample (nearest) onto the pack's exact grid."""
    url = img.clip(region).getDownloadURL({"format": "GEO_TIFF", "crs": str(profile["crs"]), "scale": 10,
                                           "region": region})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=300) as r:
                data = r.read()
            break
        except Exception:
            time.sleep(10 * (attempt + 1))
    else:
        raise RuntimeError(f"download failed: {path.name}")
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        data = z.read(z.namelist()[0])
    out = np.full((profile["height"], profile["width"]), 255, np.uint8)
    with rasterio.MemoryFile(data) as mem, mem.open() as src:
        reproject(src.read(1), out, src_transform=src.transform, src_crs=src.crs, src_nodata=255,
                  dst_transform=profile["transform"], dst_crs=profile["crs"], dst_nodata=255,
                  resampling=Resampling.nearest)
    prof = {**profile, "dtype": "uint8", "count": 1, "nodata": 255, "compress": "deflate", "predictor": 2}
    with rasterio.open(path, "w", **prof) as dst:
        dst.write(out, 1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    project = os.environ.get("GEE_PROJECT") or sys.exit("set GEE_PROJECT to your Earth Engine cloud project id")
    ee.Initialize(project=project)

    with rasterio.open(a.pack / "02_sar/s1a_post_20200505_vv_db.tif") as src:
        profile = {k: src.profile[k] for k in ("driver", "width", "height", "crs", "transform")}
        b = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
    region = ee.Geometry.Rectangle(list(b))
    a.out.mkdir(parents=True, exist_ok=True)

    meta = []
    for date, orbit in POST:
        pre, post = s1_gamma0(PRE[orbit], orbit, region), s1_gamma0(date, orbit, region)
        rule = post.subtract(pre).lt(-3).And(post.lt(-15)).unmask(255).toUint8()
        path = a.out / f"rule_{date.replace('-', '')}.tif"
        print(f"{date} orbit {orbit} (pre {PRE[orbit]}) -> {path.name}", flush=True)
        download(rule, profile, region, path)
        meta.append({"date": date, "relative_orbit": orbit, "pre_date": PRE[orbit], "file": path.name})

    (a.out / "timeline.json").write_text(json.dumps({
        "method": "dVV < -3 dB AND post VV < -15 dB; GEE S1_GRD sigma0 -> gamma0 via incidence angle; "
                  "5x5 boxcar; pre image from the same relative orbit",
        "source": "Copernicus Sentinel-1 GRD (Google Earth Engine COPERNICUS/S1_GRD)",
        "passes": meta}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
