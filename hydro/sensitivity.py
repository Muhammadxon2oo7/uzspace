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


def run_all(pack: Pack, f_main: Filtered) -> dict[str, pd.DataFrame]:
    return {
        "thresholds": threshold_grid(pack, f_main),
        "filter": filter_sizes(pack, cache={PARAMS.lee_size: f_main}),
        "mmu": mmu_sizes(pack, f_main),
    }
