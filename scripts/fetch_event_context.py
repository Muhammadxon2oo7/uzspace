#!/usr/bin/env python3
"""Event context from Google Earth Engine (run once, online; needs an Earth Engine account).

    pip install -r requirements-online.txt
    GEE_PROJECT=<your-cloud-project> python scripts/fetch_event_context.py --pack <PACK_DIR> --out data/event_context.json

Records, for the pilot boundary:
  * every Sentinel-1 IW acquisition 2020-03-15 .. 2020-06-15 (date, relative orbit, pass), which shows
    when the first post-breach image could exist and which later passes could map recession;
  * NASA GPM IMERG V07 rainfall totals for the windows before, between and after the image pair
    (rain on bare or irrigated soil lowers backscatter without standing water).

The analysis itself never calls Earth Engine; it only reads the saved JSON for the Data Context.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import ee
import geopandas as gpd

WINDOWS = [
    ("week before the pre image", "2020-04-16", "2020-04-23"),
    ("pre image -> breach", "2020-04-23", "2020-05-01"),
    ("breach -> post image", "2020-05-01", "2020-05-05"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()

    project = os.environ.get("GEE_PROJECT")
    if not project:
        sys.exit("set GEE_PROJECT to your Earth Engine cloud project id")
    ee.Initialize(project=project)

    aoi = gpd.read_file(a.pack / "01_aoi/pilot_boundary.gpkg").to_crs(4326)
    region = ee.Geometry(aoi.union_all().__geo_interface__)

    s1 = (ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(region)
          .filterDate("2020-03-15", "2020-06-15").filter(ee.Filter.eq("instrumentMode", "IW")))
    times = s1.aggregate_array("system:time_start").getInfo()
    orbits = s1.aggregate_array("relativeOrbitNumber_start").getInfo()
    passes = s1.aggregate_array("orbitProperties_pass").getInfo()
    acq = sorted({(dt.datetime.fromtimestamp(t / 1000, dt.UTC).strftime("%Y-%m-%d %H:%M"), o, p)
                  for t, o, p in zip(times, orbits, passes)})

    imerg = ee.ImageCollection("NASA/GPM_L3/IMERG_V07").select("precipitation")  # mm/h, 30-min steps
    rain = []
    for label, start, end in WINDOWS:
        mm = (imerg.filterDate(start, end).sum().multiply(0.5)
              .reduceRegion(ee.Reducer.mean(), region, 10_000).get("precipitation").getInfo())
        rain.append({"window": label, "start": start, "end": end, "mean_mm": round(float(mm), 1)})

    out = {
        "generated_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%MZ"),
        "region": "pilot boundary",
        "sentinel1_acquisitions": [{"utc": t, "relative_orbit": o, "pass": p} for t, o, p in acq],
        "first_acquisition_after_breach": next(t for t, _, _ in acq if t >= "2020-05-01"),
        "rainfall_imerg_v07": rain,
        "sources": ["Copernicus Sentinel-1 GRD catalogue (Google Earth Engine COPERNICUS/S1_GRD)",
                    "NASA GPM IMERG Final Run V07 (Google Earth Engine NASA/GPM_L3/IMERG_V07)"],
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=2))
    print(json.dumps({k: v for k, v in out.items() if k != "sentinel1_acquisitions"}, indent=2))
    print(f"{len(acq)} Sentinel-1 acquisitions recorded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
