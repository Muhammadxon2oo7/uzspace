"""Development and validation point diagnostics.

* Development points (10, column `label`) may be used to inspect and choose parameters.
* Validation points (36, column `suggested_label`) are for self-diagnostic reporting ONLY.
  Nothing in this repository reads them while choosing parameters: `sensitivity.py`
  scores parameter grids exclusively with `score_dev`.

Sampling: nearest pixel (1 x 1) of the FINAL flood mask (after the minimum mapping unit).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .flood import CONF_NAMES, Filtered
from .io import Pack, point_rowcol

CATEGORIES = [
    "Correctly detected flooding",
    "False positives",
    "Missed flooding",
    "Correctly non-flooded",
    "Uncertain cases",
]

WORLDCOVER_NAMES = {
    10: "Tree cover", 20: "Shrubland", 30: "Grassland", 40: "Cropland", 50: "Built-up",
    60: "Bare / sparse vegetation", 70: "Snow and ice", 80: "Permanent water bodies",
    90: "Herbaceous wetland", 95: "Mangroves", 100: "Moss and lichen",
}


def category(reference: str, mapped: str) -> str:
    if reference == "uncertain":
        return "Uncertain cases"
    if reference == "flooded":
        return "Correctly detected flooding" if mapped == "flooded" else "Missed flooding"
    if reference == "non_flooded":
        return "False positives" if mapped == "flooded" else "Correctly non-flooded"
    raise ValueError(f"unknown reference label {reference!r}")


def sample_mask(pack: Pack, mask: np.ndarray, points) -> np.ndarray:
    rows, cols = point_rowcol(pack, points)
    h, w = pack.shape
    inside = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
    out = np.zeros(len(points), bool)
    out[inside] = mask[rows[inside], cols[inside]]
    return out


def score_dev(pack: Pack, mask: np.ndarray) -> tuple[int, int]:
    """(correct, total) on development points with a definite label."""
    dev = pack.dev_points
    pred = sample_mask(pack, mask, dev)
    definite = dev["label"].isin(["flooded", "non_flooded"]).to_numpy()
    truth = (dev["label"] == "flooded").to_numpy()
    return int((pred == truth)[definite].sum()), int(definite.sum())


def _explain(ref: str, mapped: str, dvv: float, dvh: float, post: float, wc: int, p) -> str:
    """Plain-language note for a point (diagnostic only)."""
    wc_name = WORLDCOVER_NAMES.get(wc, str(wc))
    if ref == "uncertain":
        return f"Reference label uncertain; map says {mapped}. {wc_name}."
    if ref == "flooded" and mapped == "non_flooded":
        if dvv > 1.0:
            why = "backscatter ROSE — consistent with flooded vegetation (double-bounce) hiding the water"
        elif post >= p.post_vv_water_db and dvv < p.dvv_drop_db:
            why = "drop present but post-event VV not dark enough for open water (shallow water / wet soil)"
        elif dvh < p.dvh_drop_db:
            why = "VH dropped but VV change stayed above the threshold — shallow water or receding water"
        else:
            why = "weak change — water may have receded between the 4 May optical reference and the 5 May SAR pass"
        return f"Missed: {why}. {wc_name}."
    if ref == "non_flooded" and mapped == "flooded":
        return f"False positive: dark post-event surface with a strong drop — possible wet/irrigated soil. {wc_name}."
    if mapped == "flooded":
        return f"Strong VV drop to open-water level{' with VH agreement' if dvh < p.dvh_drop_db else ''}. {wc_name}."
    return f"No water signature. {wc_name}."


def point_table(pack: Pack, f: Filtered, mask: np.ndarray, confidence: np.ndarray, points, label_col: str, params) -> pd.DataFrame:
    rows, cols = point_rowcol(pack, points)
    dvv, dvh = f.dvv[rows, cols], f.dvh[rows, cols]
    post_vv, post_vh = f.post_vv[rows, cols], f.post_vh[rows, cols]
    wc = pack.worldcover[rows, cols]
    flooded = mask[rows, cols]
    conf = confidence[rows, cols]

    recs = []
    for i in range(len(points)):
        ref = str(points[label_col].iloc[i])
        mapped = "flooded" if flooded[i] else "non_flooded"
        pid = points["point_id"].iloc[i]
        recs.append(
            {
                "point_id": pid,
                "suggested_label": ref,
                "model_output": mapped,
                "category": category(ref, mapped),
                "dVV_db": round(float(dvv[i]), 2),
                "dVH_db": round(float(dvh[i]), 2),
                "post_vv_db": round(float(post_vv[i]), 2),
                "post_vh_db": round(float(post_vh[i]), 2),
                "worldcover_class": int(wc[i]),
                "confidence": CONF_NAMES.get(int(conf[i]), ""),
                "stratum": points["stratum"].iloc[i] if "stratum" in points else "",
                "lat": round(float(points.to_crs(4326).geometry.y.iloc[i]), 6),
                "lon": round(float(points.to_crs(4326).geometry.x.iloc[i]), 6),
                "notes": _explain(ref, mapped, float(dvv[i]), float(dvh[i]), float(post_vv[i]), int(wc[i]), params),
            }
        )
    return pd.DataFrame(recs)


def validation_table(pack: Pack, f: Filtered, flood) -> pd.DataFrame:
    return point_table(pack, f, flood.mask, flood.confidence, pack.val_points, "suggested_label", flood.params)


def dev_table(pack: Pack, f: Filtered, flood) -> pd.DataFrame:
    t = point_table(pack, f, flood.mask, flood.confidence, pack.dev_points, "label", flood.params)
    return t.rename(columns={"suggested_label": "label"})


def category_counts(table: pd.DataFrame) -> dict:
    counts = table["category"].value_counts()
    return {c: int(counts.get(c, 0)) for c in CATEGORIES}
