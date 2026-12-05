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


NOTE_CODES = ("uncertain_reference", "missed_backscatter_rise", "missed_not_dark", "missed_vh_only",
              "missed_weak_change", "false_positive_wet_soil", "strong_drop_vh_agree", "strong_drop",
              "no_signature")


def _explain_coded(ref: str, mapped: str, dvv: float, dvh: float, post: float, wc: int, p) -> tuple[str, str]:
    """(note_code, plain-language note) for a point (diagnostic only). One code per template."""
    wc_name = WORLDCOVER_NAMES.get(wc, str(wc))
    if ref == "uncertain":
        return "uncertain_reference", f"Reference label uncertain; map says {mapped}. {wc_name}."
    if ref == "flooded" and mapped == "non_flooded":
        if dvv > 1.0:
            code, why = "missed_backscatter_rise", \
                "backscatter ROSE — consistent with flooded vegetation (double-bounce) hiding the water"
        elif post >= p.post_vv_water_db and dvv < p.dvv_drop_db:
            code, why = "missed_not_dark", \
                "drop present but post-event VV not dark enough for open water (shallow water / wet soil)"
        elif dvh < p.dvh_drop_db:
            code, why = "missed_vh_only", \
                "VH dropped but VV change stayed above the threshold — shallow water or receding water"
        else:
            code, why = "missed_weak_change", \
                "weak change — water may have receded between the 4 May optical reference and the 5 May SAR pass"
        return code, f"Missed: {why}. {wc_name}."
    if ref == "non_flooded" and mapped == "flooded":
        return "false_positive_wet_soil", \
            f"False positive: dark post-event surface with a strong drop — possible wet/irrigated soil. {wc_name}."
    if mapped == "flooded":
        agree = dvh < p.dvh_drop_db
        return ("strong_drop_vh_agree" if agree else "strong_drop"), \
            f"Strong VV drop to open-water level{' with VH agreement' if agree else ''}. {wc_name}."
    return "no_signature", f"No water signature. {wc_name}."


def _explain(ref: str, mapped: str, dvv: float, dvh: float, post: float, wc: int, p) -> str:
    return _explain_coded(ref, mapped, dvv, dvh, post, wc, p)[1]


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
        code, note = _explain_coded(ref, mapped, float(dvv[i]), float(dvh[i]), float(post_vv[i]), int(wc[i]), params)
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
                "notes": note,
                "note_code": code,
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
