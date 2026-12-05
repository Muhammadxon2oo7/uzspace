"""Unit tests on synthetic scenes — no data pack needed (run in CI)."""

from types import SimpleNamespace

import numpy as np
import pytest

from hydro.config import PARAMS
from hydro.flood import CONF_HIGH, CONF_MEDIUM, Filtered, detect_flood
from hydro.sar import lee_filter_db
from hydro.validate import CATEGORIES, category


# ---------------------------------------------------------------- Lee filter
def test_lee_keeps_constant_image():
    img = np.full((30, 30), -12.0)
    np.testing.assert_allclose(lee_filter_db(img), img, atol=1e-6)


def test_lee_reduces_speckle_and_keeps_mean():
    rng = np.random.default_rng(0)
    lin = 10 ** (-1.2) * rng.gamma(shape=4.4, scale=1 / 4.4, size=(200, 200))  # speckled -12 dB surface
    db = 10 * np.log10(lin)
    out = lee_filter_db(db)
    assert out.std() < 0.6 * db.std()
    assert abs(np.mean(10 ** (out / 10)) - np.mean(lin)) / np.mean(lin) < 0.05


def test_lee_preserves_nodata():
    img = np.full((20, 20), -10.0)
    img[5, 5] = np.nan
    out = lee_filter_db(img)
    assert np.isnan(out[5, 5]) and np.isfinite(out[0, 0])


# ---------------------------------------------------------------- flood rule
def _scene(n=60):
    """Dry land everywhere (-8 dB VV, -15 dB VH), then add test cases."""
    pre_vv, post_vv = np.full((n, n), -8.0), np.full((n, n), -8.0)
    pre_vh, post_vh = np.full((n, n), -15.0), np.full((n, n), -15.0)
    perm = np.zeros((n, n), bool)
    return pre_vv, post_vv, pre_vh, post_vh, perm


def _run(pre_vv, post_vv, pre_vh, post_vh, perm, params=PARAMS):
    n = pre_vv.shape[0]
    pack = SimpleNamespace(shape=(n, n), aoi_mask=np.ones((n, n), bool), sar_valid=np.ones((n, n), bool),
                           permanent_water=perm)
    return detect_flood(pack, Filtered(pre_vv, post_vv, pre_vh, post_vh), params)


def test_new_water_is_detected_with_high_confidence():
    pre_vv, post_vv, pre_vh, post_vh, perm = _scene()
    post_vv[10:20, 10:20] = -18.0      # VV drop 10 dB to open-water level
    post_vh[10:20, 10:20] = -24.0      # VH agrees
    r = _run(pre_vv, post_vv, pre_vh, post_vh, perm)
    assert r.mask[10:20, 10:20].all() and r.mask.sum() == 100
    assert (r.confidence[10:20, 10:20] == CONF_HIGH).all()


def test_vv_only_evidence_is_medium_confidence():
    pre_vv, post_vv, pre_vh, post_vh, perm = _scene()
    post_vv[10:20, 10:20] = -18.0
    r = _run(pre_vv, post_vv, pre_vh, post_vh, perm)
    assert (r.confidence[10:20, 10:20] == CONF_MEDIUM).all()


def test_drop_without_open_water_level_is_not_flood():
    pre_vv, post_vv, pre_vh, post_vh, perm = _scene()
    post_vv[10:20, 10:20] = -12.0      # 4 dB drop but still brighter than -15 dB (wet soil)
    assert _run(pre_vv, post_vv, pre_vh, post_vh, perm).mask.sum() == 0


def test_already_dark_surface_is_not_new_flood():
    pre_vv, post_vv, pre_vh, post_vh, perm = _scene()
    pre_vv[10:20, 10:20] = post_vv[10:20, 10:20] = -19.0   # dark before and after (asphalt, old water)
    assert _run(pre_vv, post_vv, pre_vh, post_vh, perm).mask.sum() == 0


def test_reservoir_drawdown_never_counts():
    pre_vv, post_vv, pre_vh, post_vh, perm = _scene()
    perm[30:50, 30:50] = True
    pre_vv[30:50, 30:50] = -22.0
    post_vv[30:50, 30:50] = -9.0       # drained margin: backscatter ROSE
    post_vv[35:45, 35:45] = -24.0      # and even a drop inside permanent water is excluded
    assert _run(pre_vv, post_vv, pre_vh, post_vh, perm).mask[30:50, 30:50].sum() == 0


def test_patches_below_mmu_are_removed():
    pre_vv, post_vv, pre_vh, post_vh, perm = _scene()
    post_vv[5:10, 5:10] = -18.0        # 25 px < 50 px (0.5 ha)
    r = _run(pre_vv, post_vv, pre_vh, post_vh, perm)
    assert r.mask.sum() == 0 and r.removed_by_mmu_px == 25


# ---------------------------------------------------------------- sample check categories
@pytest.mark.parametrize("ref,mapped,expected", [
    ("flooded", "flooded", "Correctly detected flooding"),
    ("flooded", "non_flooded", "Missed flooding"),
    ("non_flooded", "flooded", "False positives"),
    ("non_flooded", "non_flooded", "Correctly non-flooded"),
    ("uncertain", "flooded", "Uncertain cases"),
    ("uncertain", "non_flooded", "Uncertain cases"),
])
def test_category_mapping(ref, mapped, expected):
    assert category(ref, mapped) == expected
    assert expected in CATEGORIES


def test_unknown_label_raises():
    with pytest.raises(ValueError):
        category("maybe", "flooded")
