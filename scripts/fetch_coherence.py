#!/usr/bin/env python3
"""Sentinel-1 interferometric coherence from NASA ASF HyP3 (run once, online; context only).

    # 1. order two INSAR_GAMMA jobs (10x2 looks, 40 m) for the SLC pairs below, named "sardoba-coh",
    #    on https://hyp3-api.asf.alaska.edu (free Earthdata account), then:
    EARTHDATA_TOKEN=<token> python scripts/fetch_coherence.py --pack <PACK_DIR> --out data/coherence
    # or, with the product zips already downloaded:
    python scripts/fetch_coherence.py --pack <PACK_DIR> --out data/coherence --zips a.zip b.zip

Pairs (same relative orbit 151 as the pack, 12-day baselines):
  reference  S1A_IW_SLC__1SDV_20200411T012954_..._032073_03B4D0  ->  20200423T012954_..._032248_03BAF3
  co-event   S1A_IW_SLC__1SDV_20200423T012954_..._032248_03BAF3  ->  20200505T012955_..._032423_03C11E

Coherence (0-1) measures whether the radar phase of a pixel stayed the same between two dates.
Buildings keep it high; water standing between them destroys it, even when the image does not get
darker (double bounce). The co-event pair also covers the peak on 2 May, so it records water that
came and went before the 5 May image.

The 40 m `_corr.tif` of each pair is clipped to the pack extent and stored as uint8
(coherence x 100, 255 = no data) in the pack CRS at its native 40 m grid. No token is stored.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import from_bounds

HYP3 = "https://hyp3-api.asf.alaska.edu"
PAIRS = {"20200411_20200423": "reference", "20200423_20200505": "co_event"}


def _download(name: str, folder: Path) -> list[Path]:
    token = os.environ.get("EARTHDATA_TOKEN") or sys.exit("set EARTHDATA_TOKEN or pass --zips")
    req = urllib.request.Request(f"{HYP3}/jobs?name={name}", headers={"Authorization": f"Bearer {token}"})
    jobs = json.loads(urllib.request.urlopen(req, timeout=60).read())["jobs"]
    out = []
    for j in jobs:
        if j["status_code"] != "SUCCEEDED":
            sys.exit(f"job {j['job_id']} is {j['status_code']}")
        for f in j["files"]:
            p = folder / f["filename"]
            if not p.exists():
                urllib.request.urlretrieve(f["url"], p)
            out.append(p)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--zips", type=Path, nargs="*")
    ap.add_argument("--job-name", default="sardoba-coh")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    zips = a.zips or _download(a.job_name, a.out)

    with rasterio.open(a.pack / "02_sar/s1a_post_20200505_vv_db.tif") as ref:
        bounds, crs = ref.bounds, ref.crs
    meta = []
    for z in zips:
        zf = zipfile.ZipFile(z)
        corr = next(n for n in zf.namelist() if n.endswith("_corr.tif"))
        stem = Path(corr).name
        dates = f"{stem[5:13]}_{stem[21:29]}"
        role = PAIRS.get(dates)
        if role is None:
            continue
        with rasterio.MemoryFile(zf.read(corr)) as mem, mem.open() as src:
            if src.crs != crs:
                sys.exit(f"{stem}: CRS {src.crs} differs from the pack ({crs})")
            win = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
            arr = src.read(1, window=win, boundless=True, fill_value=0).astype(np.float32)
            transform = src.window_transform(win)
        q = np.where(arr > 0, np.clip(np.round(arr * 100), 0, 100), 255).astype(np.uint8)
        path = a.out / f"coherence_{dates}.tif"
        with rasterio.open(path, "w", driver="GTiff", width=q.shape[1], height=q.shape[0], count=1, dtype="uint8",
                           crs=crs, transform=transform, nodata=255, compress="deflate", predictor=2) as dst:
            dst.write(q, 1)
        meta.append({"pair": dates, "role": role, "file": path.name, "source": Path(z).stem,
                     "looks": "10x2", "pixel_m": 40})
        print(f"{dates} ({role}) -> {path.name}")
    (a.out / "coherence.json").write_text(json.dumps({
        "source": "NASA ASF HyP3 INSAR_GAMMA (GAMMA software), Sentinel-1A SLC, relative orbit 151",
        "values": "coherence x 100 (0-100), 255 = no data; pack CRS, native 40 m grid",
        "pairs": meta}, indent=2))
    for z in a.out.glob("*.zip"):  # downloaded products are not kept in the repository
        z.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
