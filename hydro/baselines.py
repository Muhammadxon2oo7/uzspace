"""Simpler reference methods, run with the same AOI, data and minimum mapping unit.

They exist to answer "why this method over a simpler baseline?" with numbers. None of
them is tuned; each uses a textbook rule or an automatic (Otsu) threshold.

    single_date     post_VV < -15 dB only (no change information)
    undirected      |dVV| > 3 dB, no permanent-water mask (the trap the brief warns about)
    otsu_directional  dVV < -3 dB AND post_VV < Otsu threshold of post_VV in the AOI
"""

from __future__ import annotations

import numpy as np

from .config import HA_PER_PIXEL, PARAMS
from .flood import Filtered, eligible_area, remove_small_patches
from .io import Pack


def otsu_threshold(values: np.ndarray, bins: int = 256) -> float:
    v = values[np.isfinite(values)]
    hist, edges = np.histogram(v, bins=bins)
    centers = (edges[:-1] + edges[1:]) / 2
    w0 = np.cumsum(hist)
    w1 = w0[-1] - w0
    m0 = np.cumsum(hist * centers) / np.maximum(w0, 1)
    m1 = (np.cumsum((hist * centers)[::-1])[::-1] - hist * centers) / np.maximum(w1, 1)
    between = w0 * w1 * (m0 - m1) ** 2
    return float(centers[int(np.argmax(between[:-1]))])


def run_baselines(pack: Pack, f: Filtered) -> dict[str, dict]:
    p = PARAMS
    elig = eligible_area(pack)
    aoi = pack.aoi_mask & pack.sar_valid
    out: dict[str, dict] = {}

    with np.errstate(invalid="ignore"):
        single = (f.post_vv < p.post_vv_water_db) & elig
        undirected = (np.abs(f.dvv) > abs(p.dvv_drop_db)) & aoi
        t_otsu = otsu_threshold(f.post_vv[aoi])
        otsu = (f.dvv < p.dvv_drop_db) & (f.post_vv < t_otsu) & elig

    defs = {
        "single_date": (single, "post_VV < -15 dB only (no pre-event image)"),
        "undirected": (undirected, "|dVV| > 3 dB, no permanent-water mask"),
        "otsu_directional": (otsu, f"dVV < -3 dB AND post_VV < Otsu ({t_otsu:.2f} dB)"),
    }
    for name, (m, desc) in defs.items():
        m = remove_small_patches(m, p.mmu_px, p.connectivity)
        out[name] = {
            "mask": m,
            "description": desc,
            "area_ha": round(float(m.sum()) * HA_PER_PIXEL, 1),
            "inside_permanent_water_ha": round(float((m & pack.permanent_water).sum()) * HA_PER_PIXEL, 1),
        }
    out["otsu_directional"]["otsu_threshold_db"] = round(t_otsu, 2)
    return out
