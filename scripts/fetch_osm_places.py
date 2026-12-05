#!/usr/bin/env python3
"""Download OpenStreetMap settlement points around the pilot boundary (run once, online).

    python scripts/fetch_osm_places.py --pack <PACK_DIR> --out data/osm_places_sardoba.geojson

Keeps place = city | town | village | hamlet inside the pilot boundary + 5 km, in EPSG:4326, with
the Overpass data timestamp. The pipeline reads the saved file offline (hydro/network.py).
Data (c) OpenStreetMap contributors, ODbL.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Point

ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
USER_AGENT = "hydrolitics/0.1 (flood exposure research prototype)"
PLACES = ("city", "town", "village", "hamlet")
BUFFER_M = 5000


def overpass(q: str) -> dict:
    body = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for url in ENDPOINTS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.loads(r.read())
            except Exception as ex:
                last = ex
                time.sleep(4 * (attempt + 1))
    raise RuntimeError(f"Overpass failed on all endpoints: {last}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()

    aoi = gpd.read_file(a.pack / "01_aoi/pilot_boundary.gpkg").to_crs(32642)
    area = aoi.buffer(BUFFER_M).to_crs(4326)
    w, s, e, n = area.total_bounds
    data = overpass(f'[out:json][timeout:60];node["place"~"^({"|".join(PLACES)})$"]({s},{w},{n},{e});out body;')

    rows = [{
        "osm_id": el["id"], "name": el.get("tags", {}).get("name", ""),
        "name_en": el.get("tags", {}).get("name:en", ""), "place": el["tags"]["place"],
        "geometry": Point(el["lon"], el["lat"]),
    } for el in data.get("elements", []) if el.get("type") == "node"]
    g = gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)
    g = g[g.within(area.union_all())].sort_values(["place", "name"]).reset_index(drop=True)

    a.out.parent.mkdir(parents=True, exist_ok=True)
    g.to_file(a.out, driver="GeoJSON")
    meta = {"source": "OpenStreetMap contributors (ODbL) via Overpass API",
            "overpass_base": data.get("osm3s", {}).get("timestamp_osm_base"),
            "filter": f"node place in {PLACES}, pilot boundary + {BUFFER_M} m",
            "count": len(g), "by_type": g["place"].value_counts().to_dict()}
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
