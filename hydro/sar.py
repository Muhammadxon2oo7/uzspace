"""Speckle filtering for Sentinel-1 backscatter.

The Lee (1980) filter is applied in **linear power**, not in dB: speckle is a
multiplicative process, so local statistics are only meaningful in linear units.

For a window W around each pixel:

    m   = mean(I in W)                  local mean
    v   = var(I in W)                   local variance
    Cu² = 1 / ENL                       speckle variation coefficient² (fully developed speckle)
    Ci² = v / m²                        observed variation coefficient²
    k   = clip((1 - Cu²/Ci²) / (1 + Cu²), 0, 1)
    out = m + k · (I - m)

In homogeneous areas Ci² ≈ Cu² so k → 0 and the pixel is replaced by the local mean;
at edges Ci² ≫ Cu² so k → 1 and the original value (and the edge) is preserved.

Reference: J.-S. Lee, "Digital image enhancement and noise filtering by use of local
statistics", IEEE TPAMI 2(2), 1980.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import uniform_filter


def db_to_linear(db: np.ndarray) -> np.ndarray:
    return np.power(10.0, db / 10.0, dtype="float64")


def linear_to_db(lin: np.ndarray) -> np.ndarray:
    return (10.0 * np.log10(np.maximum(lin, 1e-10))).astype("float32")


def lee_filter_db(db: np.ndarray, size: int = 5, enl: float = 4.4) -> np.ndarray:
    """Lee-filter a dB image. NaN pixels stay NaN and do not bias their neighbours."""
    if size < 1 or size % 2 == 0:
        raise ValueError("size must be a positive odd integer")
    if size == 1:
        return db.astype("float32", copy=True)

    valid = ~np.isnan(db)
    lin = np.where(valid, db_to_linear(np.nan_to_num(db, nan=-30.0)), 0.0)
    w = valid.astype("float64")

    # Normalised (NaN-aware) local moments.
    n = uniform_filter(w, size, mode="reflect")
    n = np.maximum(n, 1e-12)
    m = uniform_filter(lin, size, mode="reflect") / n
    m2 = uniform_filter(lin * lin, size, mode="reflect") / n
    v = np.maximum(m2 - m * m, 0.0)

    cu2 = 1.0 / enl
    ci2 = v / np.maximum(m * m, 1e-20)
    k = np.clip((1.0 - cu2 / np.maximum(ci2, 1e-12)) / (1.0 + cu2), 0.0, 1.0)
    out = m + k * (lin - m)

    res = linear_to_db(out)
    res[~valid] = np.nan
    return res
