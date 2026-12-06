"""Parameter sensitivity — scored on DEVELOPMENT points only.

Three tables:
  * threshold grid   dVV in {-2,-3,-4} x post_VV in {-14,-15,-16} (Lee 5x5, MMU 0.5 ha)
  * filter size      Lee 3x3 / 5x5 / 7x7 (frozen thresholds)
  * MMU              0 / 0.2 / 0.5 / 1.0 ha (frozen thresholds and filter)

Every cell reports the dev score and the resulting flood area, all computed by the same
code as the main pipeline. The 36 validation points are not touched here.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from .config import PARAMS
from .flood import Filtered, detect_flood, filter_pack
from .io import Pack
from .validate import score_dev


def _row(pack: Pack, f: Filtered, **kw) -> dict:
    params = replace(PARAMS, **kw)
    res = detect_flood(pack, f, params)
    ok, n = score_dev(pack, res.mask)
    return {**kw, "dev_correct": ok, "dev_total": n, "flood_ha": round(res.area_ha, 1),
            "frozen": all(getattr(PARAMS, k) == v for k, v in kw.items())}


def threshold_grid(pack: Pack, f: Filtered) -> pd.DataFrame:
    rows = [_row(pack, f, dvv_drop_db=d, post_vv_water_db=w)
            for d in (-2.0, -3.0, -4.0) for w in (-14.0, -15.0, -16.0)]
    return pd.DataFrame(rows)


def filter_sizes(pack: Pack, sizes=(3, 5, 7), cache: dict | None = None) -> pd.DataFrame:
    rows = []
    for s in sizes:
        f = cache[s] if cache and s in cache else filter_pack(pack, size=s)
        rows.append(_row(pack, f, lee_size=s))
    return pd.DataFrame(rows)


def mmu_sizes(pack: Pack, f: Filtered, sizes=(0, 20, 50, 100)) -> pd.DataFrame:
    return pd.DataFrame([_row(pack, f, mmu_px=s) | {"mmu_ha": s * 0.01} for s in sizes])


def otsu_threshold(values: np.ndarray, bins: int = 512) -> float:
    """Otsu's threshold: the cut that maximises between-class variance of the histogram."""
    v = values[np.isfinite(values)]
    lo, hi = np.percentile(v, [0.5, 99.5])
    hist, edges = np.histogram(v, bins=bins, range=(lo, hi))
    p = hist / hist.sum()
    mid = (edges[:-1] + edges[1:]) / 2
    w0 = np.cumsum(p)
    m0 = np.cumsum(p * mid)
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (m0[-1] * w0 - m0) ** 2 / (w0 * (1 - w0))
    return float(mid[int(np.nanargmax(between))])


def otsu_crosscheck(pack: Pack, f: Filtered) -> pd.DataFrame:
    """Scene-derived thresholds as a cross-check of the fixed, physically chosen ones (never used to tune).

    Otsu splits each histogram of the eligible area into two classes. On a scene where water covers
    ~12 % of the area the split lands on the land side of the valley, so it bounds the rule from above.
    """
    from .flood import eligible_area
    el = eligible_area(pack)
    t_dvv, t_post = otsu_threshold(f.dvv[el]), otsu_threshold(f.post_vv[el])
    rows = [{"rule": "frozen (physical)", **_row(pack, f, dvv_drop_db=PARAMS.dvv_drop_db,
                                                  post_vv_water_db=PARAMS.post_vv_water_db)},
            {"rule": "Otsu on dVV and post VV", **_row(pack, f, dvv_drop_db=round(t_dvv, 2), post_vv_water_db=round(t_post, 2))}]
    return pd.DataFrame(rows)


def run_all(pack: Pack, f_main: Filtered) -> dict[str, pd.DataFrame]:
    return {
        "thresholds": threshold_grid(pack, f_main),
        "filter": filter_sizes(pack, cache={PARAMS.lee_size: f_main}),
        "mmu": mmu_sizes(pack, f_main),
    }
