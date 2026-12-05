"""Directional change-detection flood mapping.

Rule (all in filtered dB):

    dVV        = post_VV - pre_VV
    flood_raw  = (dVV < dvv_drop_db) AND (post_VV < post_vv_water_db)
    flood      = flood_raw AND inside AOI AND NOT permanent water, patches >= MMU

Why directional: smooth open water reflects the radar pulse away (specular reflection),
so new water appears as a backscatter DROP. The Sardoba reservoir partially drained
after the breach; its exposed margins show a backscatter INCREASE. An undirected
|dVV| rule would count that drawdown as "new flooding" — the decrease-only rule plus
the permanent-water mask prevents it (quantified by `reservoir_diagnostics`).

Confidence classes for flood pixels:
    3 high      VH also dropped (dVH < dvh_drop_db) and not near a threshold
    2 medium    only VV evidence
    1 uncertain within `uncertain_margin_db` of either VV threshold
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import label

from .config import HA_PER_PIXEL, PARAMS, Params
from .io import Pack
from .sar import lee_filter_db

CONF_UNCERTAIN, CONF_MEDIUM, CONF_HIGH = 1, 2, 3
CONF_NAMES = {CONF_HIGH: "high", CONF_MEDIUM: "medium", CONF_UNCERTAIN: "uncertain"}


@dataclass
class Filtered:
    """Speckle-filtered SAR bands and their differences (dB)."""

    pre_vv: np.ndarray
    post_vv: np.ndarray
    pre_vh: np.ndarray
    post_vh: np.ndarray

    @property
    def dvv(self) -> np.ndarray:
        return self.post_vv - self.pre_vv

    @property
    def dvh(self) -> np.ndarray:
        return self.post_vh - self.pre_vh


@dataclass
class FloodResult:
    params: Params
    raw: np.ndarray  # rule only (before masks / MMU)
    mask: np.ndarray  # FINAL new-flood mask — the single source for every reported number
    confidence: np.ndarray  # uint8 0 (no flood) / 1 / 2 / 3
    removed_by_mmu_px: int

    @property
    def area_ha(self) -> float:
        return float(self.mask.sum()) * HA_PER_PIXEL


def filter_pack(pack: Pack, size: int | None = None, enl: float | None = None) -> Filtered:
    size = PARAMS.lee_size if size is None else size
    enl = PARAMS.enl if enl is None else enl
    return Filtered(
        pre_vv=lee_filter_db(pack.pre_vv, size, enl),
        post_vv=lee_filter_db(pack.post_vv, size, enl),
        pre_vh=lee_filter_db(pack.pre_vh, size, enl),
        post_vh=lee_filter_db(pack.post_vh, size, enl),
    )


def remove_small_patches(mask: np.ndarray, min_px: int, connectivity: int = 8) -> np.ndarray:
    if min_px <= 1:
        return mask.copy()
    structure = np.ones((3, 3), bool) if connectivity == 8 else None
    labels, _ = label(mask, structure=structure)
    sizes = np.bincount(labels.ravel())
    keep = sizes >= min_px
    keep[0] = False
    return keep[labels]


def eligible_area(pack: Pack) -> np.ndarray:
    """Pixels where new flooding may be reported: inside AOI, valid SAR, not permanent water."""
    return pack.aoi_mask & pack.sar_valid & ~pack.permanent_water


def detect_flood(pack: Pack, f: Filtered, params: Params = PARAMS) -> FloodResult:
    dvv, post = f.dvv, f.post_vv
    with np.errstate(invalid="ignore"):
        raw = (dvv < params.dvv_drop_db) & (post < params.post_vv_water_db)
    candidate = raw & eligible_area(pack)
    mask = remove_small_patches(candidate, params.mmu_px, params.connectivity)

    conf = np.zeros(pack.shape, np.uint8)
    with np.errstate(invalid="ignore"):
        vh_agrees = f.dvh < params.dvh_drop_db
        near = (np.abs(dvv - params.dvv_drop_db) < params.uncertain_margin_db) | (
            np.abs(post - params.post_vv_water_db) < params.uncertain_margin_db
        )
    conf[mask] = CONF_MEDIUM
    conf[mask & vh_agrees] = CONF_HIGH
    conf[mask & near] = CONF_UNCERTAIN

    return FloodResult(
        params=params,
        raw=raw,
        mask=mask,
        confidence=conf,
        removed_by_mmu_px=int(candidate.sum() - mask.sum()),
    )


def reservoir_diagnostics(pack: Pack, f: Filtered, flood: FloodResult) -> dict:
    """Quantify why the directional rule matters (reservoir drawdown trap).

    - rise_in_permanent_water_ha: permanent-water pixels whose backscatter ROSE by more
      than `reservoir_rise_db` (drained margins). Never counted as flooding.
    - undirected_extra_ha: area an undirected |dVV| rule (same thresholds magnitude,
      same AOI, same MMU, no permanent-water mask, no post-VV condition) would report
      on top of ours — i.e. how much a naive method would over-count.
    """
    p = flood.params
    aoi = pack.aoi_mask & pack.sar_valid
    with np.errstate(invalid="ignore"):
        rise = (f.dvv > p.reservoir_rise_db) & pack.permanent_water & aoi
        undirected = remove_small_patches((np.abs(f.dvv) > abs(p.dvv_drop_db)) & aoi, p.mmu_px, p.connectivity)
    in_pw_undirected = undirected & pack.permanent_water
    return {
        "rise_in_permanent_water_ha": round(float(rise.sum()) * HA_PER_PIXEL, 1),
        "undirected_rule_total_ha": round(float(undirected.sum()) * HA_PER_PIXEL, 1),
        "undirected_rule_inside_permanent_water_ha": round(float(in_pw_undirected.sum()) * HA_PER_PIXEL, 1),
        "undirected_rule_increase_pixels_ha": round(
            float((undirected & (f.dvv > 0)).sum()) * HA_PER_PIXEL, 1
        ),
        "new_flood_inside_permanent_water_ha": round(float((flood.mask & pack.permanent_water).sum()) * HA_PER_PIXEL, 1),
    }


def confidence_breakdown(flood: FloodResult) -> dict:
    out = {}
    for code, name in CONF_NAMES.items():
        out[f"flood_{name}_ha"] = round(float((flood.confidence == code).sum()) * HA_PER_PIXEL, 1)
    total = max(int(flood.mask.sum()), 1)
    out["vh_agreement_pct"] = round(100.0 * float((flood.confidence == CONF_HIGH).sum()) / total, 1)
    return out
