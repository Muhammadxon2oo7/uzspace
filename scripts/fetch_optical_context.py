#!/usr/bin/env python3
"""Optical water maps around the event: MODIS for the peak (2-4 May), Landsat after it (Earth Engine, run once).

    pip install -r requirements-online.txt
    GEE_PROJECT=<your-cloud-project> python scripts/fetch_optical_context.py --pack <PACK_DIR> --out data/optical

Sentinel-1 did not image the area between the breach (1 May) and 5 May. Daily MODIS did, through
broken cloud, and Landsat 7/8 imaged it on 7 and 8 May. Both are optical sensors with their own
water tests, so they are also an independent check of the radar map.

  MODIS Terra/Aqua (MOD09GQ/MYD09GQ 250 m red/NIR + MOD09GA/MYD09GA 500 m SWIR and 1 km state QA)
      water = (NIR + 13.5) / (red + 1081.1) < 0.7  AND  red < 2027  AND  SWIR2 < 675.1
      (NASA near-real-time global flood mapping, Nigro et al. 2014; reflectance x 10 000)
      clear = state_1km cloud bits "clear", no cloud shadow, no internal cloud, not next to a cloud

  Landsat 7 ETM+ / 8 OLI (Collection 2 Level 2 surface reflectance, 30 m)
      water = MNDWI = (green - SWIR1) / (green + SWIR1) > 0
      clear = QA_PIXEL without fill, dilated cloud, cirrus, cloud or cloud shadow (Landsat 7 scan gaps = no data)

Each date is written as uint8 on the pack's 10 m grid (nearest): 0 dry, 1 water, 255 cloud / no data.
Pre-event dates (30 April) give the water that was already there. The pipeline applies the pilot
boundary and the permanent-water mask offline. Context only: official numbers come from the pack.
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

# (date, sensor, role). Dates chosen from the catalogue: the clearest pre-event day and every
# post-breach day with usable clear sky over the pilot area.
DATES = [
    ("2020-04-30", "modis_aqua", "pre"),
    ("2020-05-02", "modis_terra", "post"),
    ("2020-05-03", "modis_terra", "post"),
    ("2020-05-04", "modis_terra", "post"),
    ("2020-04-30", "landsat7", "pre"),
    ("2020-05-07", "landsat7", "post"),
    ("2020-05-08", "landsat8", "post"),
]
SCALE = {"modis_terra": 250, "modis_aqua": 250, "landsat7": 30, "landsat8": 30}


def _one_day(col_id: str, date: str, region) -> ee.Image:
    col = ee.ImageCollection(col_id).filterDate(date, ee.Date(date).advance(1, "day")).filterBounds(region)
    return ee.Image(col.first())


def modis(date: str, sensor: str, region) -> tuple[ee.Image, str]:
    p = "MOD" if sensor == "modis_terra" else "MYD"
    gq = _one_day(f"MODIS/061/{p}09GQ", date, region)
    ga = _one_day(f"MODIS/061/{p}09GA", date, region)
    red, nir = gq.select("sur_refl_b01"), gq.select("sur_refl_b02")
    swir2 = ga.select("sur_refl_b07").resample("bilinear").reproject(gq.select("sur_refl_b01").projection())
    water = nir.add(13.5).divide(red.add(1081.1)).lt(0.7).And(red.lt(2027)).And(swir2.lt(675.1))
    st = ga.select("state_1km").reproject(gq.select("sur_refl_b01").projection())
    clear = (st.bitwiseAnd(3).eq(0)                       # cloud state: clear
             .And(st.bitwiseAnd(1 << 2).eq(0))           # no cloud shadow
             .And(st.bitwiseAnd(1 << 10).eq(0))          # no internal cloud
             .And(st.bitwiseAnd(1 << 13).eq(0)))         # not adjacent to cloud
    return water.where(clear.Not(), 255).toUint8(), f"{p}09GQ/{p}09GA.061 {date}"


def landsat(date: str, sensor: str, region) -> tuple[ee.Image, str]:
    if sensor == "landsat8":
        col_id, green, swir1 = "LANDSAT/LC08/C02/T1_L2", "SR_B3", "SR_B6"
    else:
        col_id, green, swir1 = "LANDSAT/LE07/C02/T1_L2", "SR_B2", "SR_B5"
    col = ee.ImageCollection(col_id).filterDate(date, ee.Date(date).advance(1, "day")).filterBounds(region)
    img = col.mosaic().setDefaultProjection(col.first().select(green).projection())
    g = img.select(green).multiply(0.0000275).add(-0.2)
    s = img.select(swir1).multiply(0.0000275).add(-0.2)
    water = g.subtract(s).divide(g.add(s)).gt(0)
    qa = img.select("QA_PIXEL")
    bad = 0
    for bit in (0, 1, 2, 3, 4):  # fill, dilated cloud, cirrus, cloud, cloud shadow
        bad |= 1 << bit
    clear = qa.bitwiseAnd(bad).eq(0)
    ids = ",".join(col.aggregate_array("LANDSAT_PRODUCT_ID").getInfo())
    return water.where(clear.Not(), 255).unmask(255).toUint8(), ids


def download(img: ee.Image, profile: dict, region, scale: int, path: Path) -> None:
    url = img.clip(region).getDownloadURL({"format": "GEO_TIFF", "crs": str(profile["crs"]), "scale": scale,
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
    for date, sensor, role in DATES:
        img, source = (modis if sensor.startswith("modis") else landsat)(date, sensor, region)
        path = a.out / f"{sensor}_{date.replace('-', '')}.tif"
        print(f"{date} {sensor} ({role}) -> {path.name}", flush=True)
        download(img, profile, region, SCALE[sensor], path)
        meta.append({"date": date, "sensor": sensor, "role": role, "resolution_m": SCALE[sensor],
                     "source": source, "file": path.name})

    (a.out / "optical.json").write_text(json.dumps({
        "modis_rule": "(NIR+13.5)/(red+1081.1) < 0.7 AND red < 2027 AND SWIR2 < 675.1 (Nigro et al. 2014)",
        "landsat_rule": "MNDWI (green - SWIR1)/(green + SWIR1) > 0",
        "values": "0 dry, 1 water, 255 cloud/no data",
        "dates": meta}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
