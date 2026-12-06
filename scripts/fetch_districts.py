#!/usr/bin/env python3
"""District (tuman) boundaries around the pilot area (run once, online; context only).

    python scripts/fetch_districts.py --pack <PACK_DIR>

Source: geoBoundaries gbOpen UZB ADM2, which redistributes the OCHA ROCCA 2020 administrative
boundaries (CC BY 3.0 IGO). Keeps the districts that intersect the pilot boundary and writes them,
unclipped and in EPSG:4326, to data/districts_uzb_adm2.geojson with data/districts_uzb_adm2.json
(source and licence).

These are humanitarian reference boundaries, simplified for mapping, not cadastral lines. Pixels
near a boundary may fall in the neighbouring district; the split is approximate, the totals are not
(every eligible pixel is assigned to exactly one district, see hydro/districts.py).
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import urllib.request
from pathlib import Path

import geopandas as gpd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hydro.io import load_pack  # noqa: E402

API = "https://www.geoboundaries.org/api/current/gbOpen/UZB/ADM2/"


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "toshqin-pipeline/1.0"})
    return urllib.request.urlopen(req, timeout=120).read()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("data/districts_uzb_adm2.geojson"))
    a = ap.parse_args()

    info = json.loads(_get(API))
    gdf = gpd.read_file(io.BytesIO(_get(info["gjDownloadURL"])))
    pack = load_pack(a.pack)
    aoi = pack.aoi.to_crs(gdf.crs).union_all()
    keep = gdf[gdf.intersects(aoi)][["shapeName", "shapeID", "geometry"]].rename(columns={"shapeName": "district"})
    a.out.unlink(missing_ok=True)
    keep.to_file(a.out, driver="GeoJSON")
    meta = {
        "file": a.out.name,
        "source": f"geoBoundaries gbOpen UZB ADM2 ({info['boundarySource']}, {info['boundaryYear']})",
        "source_url": info["boundarySourceURL"],
        "download_url": info["gjDownloadURL"],
        "licence": info["boundaryLicense"],
        "districts": sorted(keep["district"].tolist()),
        "note": "Humanitarian reference boundaries, simplified; the split between districts is approximate.",
    }
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=1))
    print(f"saved {len(keep)} districts: {', '.join(meta['districts'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
