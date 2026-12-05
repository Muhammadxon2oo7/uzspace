#!/usr/bin/env python3
"""Download an OpenStreetMap road snapshot *as it was on a given date* (Overpass attic query).

    python scripts/fetch_osm_snapshot.py --pack <PACK_DIR> --date 2020-05-01 --out data/osm_roads_20200501.gpkg
    python scripts/fetch_osm_snapshot.py --pack <PACK_DIR> --date now        --out data/osm_roads_now.gpkg

Why: the pack's osm_roads.gpkg is a recent OSM extract, so the brief asks for road totals to be
labelled *indicative*. A snapshot from the breach date lets us report a date-matched figure next to
the official one. The output mirrors the pack schema (same 15 highway classes, same is_drivable rule,
clipped to the pilot boundary, EPSG:32642), so it can be swapped in without code changes.

The `--date now` run is a control: it should reproduce the pack's own road network, which shows the
extraction matches the organisers' preparation. Run once online; the pipeline itself stays offline.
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
from shapely.geometry import LineString

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hydro.config import CRS_ANALYSIS  # noqa: E402
from hydro.exposure import DRIVABLE_CLASSES  # noqa: E402

ENDPOINTS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
USER_AGENT = "hydrolitics/0.1 (flood exposure research prototype)"


def query(bbox: tuple[float, float, float, float], date: str, classes: list[str]) -> dict:
    s, w, n, e = bbox[1], bbox[0], bbox[3], bbox[2]
    attic = "" if date == "now" else f'[date:"{date}T00:00:00Z"]'
    q = (f'[out:json][timeout:180]{attic};'
         f'way["highway"~"^({"|".join(classes)})$"]({s},{w},{n},{e});'
         f'out tags geom;')
    body = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for url in ENDPOINTS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=240) as r:
                    return json.loads(r.read())
            except Exception as ex:  # network / rate limit: back off and retry
                last = ex
                time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Overpass failed: {last}")


def to_gdf(data: dict, aoi: gpd.GeoDataFrame, classes: list[str]) -> gpd.GeoDataFrame:
    rows = []
    for el in data.get("elements", []):
        if el.get("type") != "way" or len(el.get("geometry", [])) < 2:
            continue
        t = el.get("tags", {})
        rows.append({
            "osm_id": el["id"], "highway": t.get("highway"), "name": t.get("name", ""),
            "ref": t.get("ref", ""), "surface": t.get("surface", ""),
            "geometry": LineString([(p["lon"], p["lat"]) for p in el["geometry"]]),
        })
    g = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326").to_crs(CRS_ANALYSIS)
    g = g[g["highway"].isin(classes)]
    g = gpd.clip(g, aoi.to_crs(CRS_ANALYSIS))
    g = g[~g.geometry.is_empty & g.geom_type.isin(["LineString", "MultiLineString"])].copy()
    g["is_drivable"] = g["highway"].isin(DRIVABLE_CLASSES)
    g["length_m"] = g.length.round(2)
    g["length_km"] = (g["length_m"] / 1000).round(4)
    return g.reset_index(drop=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--date", default="2020-05-01", help="YYYY-MM-DD or 'now'")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()

    aoi = gpd.read_file(a.pack / "01_aoi/pilot_boundary.gpkg")
    pack_roads = gpd.read_file(a.pack / "04_exposure/osm_roads.gpkg")
    classes = sorted(pack_roads["highway"].unique())          # mirror the pack's class list exactly
    bbox = tuple(aoi.to_crs(4326).total_bounds)

    print(f"Overpass snapshot {a.date} for {len(classes)} classes ...", flush=True)
    data = query(bbox, a.date, classes)
    base = data.get("osm3s", {}).get("timestamp_osm_base", "?")
    g = to_gdf(data, aoi, classes)

    a.out.parent.mkdir(parents=True, exist_ok=True)
    g.to_file(a.out, driver="GPKG", layer="roads")
    meta = {"snapshot_date": a.date, "overpass_base": base, "features": len(g),
            "total_km": round(float(g.length.sum()) / 1000, 2),
            "drivable_km": round(float(g.loc[g.is_drivable].length.sum()) / 1000, 2),
            "classes": classes, "source": "OpenStreetMap contributors (ODbL) via Overpass API"}
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: v for k, v in meta.items() if k != "classes"}, indent=2))
    print(f"pack reference: {len(pack_roads)} features, {pack_roads.length.sum() / 1000:.2f} km, "
          f"{pack_roads.loc[pack_roads.is_drivable].length.sum() / 1000:.2f} km drivable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
