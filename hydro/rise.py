"""Where the drop rule is blind: strong backscatter RISE next to the flood (context, never counted).

Water under crops or between buildings does not darken the radar image. Wave and stem (or wave and
wall) form a corner reflector, so VV can RISE ("double bounce"). The official rule only counts drops,
so these places are missed by design (2 of the 4 missed sample points show a rise).

A rise alone is not evidence: between 23 April and 5 May crops grew, and about a third of all
cropland pixels rose by more than 3 dB, near the flood or far from it. A STRONG rise is different:

    rise candidate = dVV > +7 dB  AND  within 500 m of the mapped flood
                     AND  eligible (pilot boundary, valid SAR, not permanent water, not the flood itself)
                     AND  patch >= 0.1 ha

Strong rises are several times more frequent next to the flood than > 3 km away. The ratio of the
two rates is reported as `enrichment`, and the far-away rate gives the share of candidates that
crop growth alone would explain (`background_share_pct`). The thresholds come from this near/far
contrast, not from the sample points. The layer marks places to look at, nothing more.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import distance_transform_edt

from .config import HA_PER_PIXEL
from .flood import FloodResult, Filtered, eligible_area, remove_small_patches
from .io import Pack

RISE_DB = 7.0
NEAR_M = 500.0
FAR_M = 3000.0
MIN_PX = 10  # 0.1 ha: double-bounce targets are small (field edges, building rows)
VEGETATION = (10, 20, 30, 40, 90)  # WorldCover: trees, shrubs, grass, cropland, herbaceous wetland
BUILT_UP = 50


def candidates(pack: Pack, f: Filtered, flood: FloodResult) -> tuple[dict[str, np.ndarray], dict]:
    """({'vegetation': mask, 'built_up': mask}, stats)."""
    dist_m = distance_transform_edt(~flood.mask) * abs(pack.transform.a)
    el = eligible_area(pack) & ~flood.mask
    with np.errstate(invalid="ignore"):
        strong = (f.dvv > RISE_DB) & el
    near, far = el & (dist_m <= NEAR_M), el & (dist_m > FAR_M)
    cand = remove_small_patches(strong & near, MIN_PX)
    wc = pack.worldcover
    masks = {"vegetation": cand & np.isin(wc, VEGETATION), "built_up": cand & (wc == BUILT_UP)}

    stats = {"rise_db": RISE_DB, "near_m": NEAR_M, "far_m": FAR_M, "min_patch_ha": MIN_PX * HA_PER_PIXEL}
    for name, cls in (("vegetation", np.isin(wc, VEGETATION)), ("built_up", wc == BUILT_UP)):
        n_near, n_far = float((near & cls).sum()), float((far & cls).sum())
        rate_near = float((strong & near & cls).sum()) / max(n_near, 1)
        rate_far = float((strong & far & cls).sum()) / max(n_far, 1)
        stats[name] = {
            "candidate_ha": round(float(masks[name].sum()) * HA_PER_PIXEL, 1),
            "rate_near_pct": round(100 * rate_near, 2),
            "rate_far_pct": round(100 * rate_far, 2),
            "enrichment": round(rate_near / rate_far, 1) if rate_far > 0 else None,
            "background_share_pct": round(100 * rate_far / rate_near, 0) if rate_near > 0 else None,
        }
    with np.errstate(invalid="ignore"):
        stats["cropland_rise_3db_pct"] = round(100 * float(((f.dvv > 3) & el & pack.cropland).sum())
                                               / max(float((el & pack.cropland).sum()), 1), 1)
    return masks, stats
