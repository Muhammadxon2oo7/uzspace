"""Context layers: rise candidates and optical comparison (synthetic, no data pack needed)."""

import json
from types import SimpleNamespace

import numpy as np
import rasterio
from rasterio.transform import from_origin

from hydro import optical, rise
from hydro.config import PARAMS
from hydro.flood import Filtered, detect_flood

N = 600  # 6 km at 10 m: room for "near" (<= 500 m) and "far" (> 3 km) rings


def _pack(wc=40):
    t = from_origin(0, N * 10, 10, 10)
    ones = np.ones((N, N), bool)
    return SimpleNamespace(shape=(N, N), transform=t, aoi_mask=ones, sar_valid=ones,
                           permanent_water=~ones, worldcover=np.full((N, N), wc, np.uint8), cropland=ones)


def _scene():
    pre = np.full((N, N), -8.0)
    post_vv, post_vh = pre.copy(), np.full((N, N), -15.0)
    post_vv[:100, :100], post_vh[:100, :100] = -18.0, -24.0  # flood in one corner
    return pre, post_vv, post_vh


def test_strong_rise_next_to_flood_is_a_candidate_far_rise_is_background():
    pack = _pack()
    pre, post_vv, post_vh = _scene()
    post_vv[110:120, 110:130] = 0.0      # +8 dB, 100-300 m from the flood: candidate
    post_vv[500:510, 500:520] = 0.0      # +8 dB, > 3 km away: background only
    post_vv[130:140, 150:170] = -4.0     # +4 dB near the flood: ordinary crop growth, not strong
    f = Filtered(pre, post_vv, np.full((N, N), -15.0), post_vh)
    fl = detect_flood(pack, f, PARAMS)
    masks, stats = rise.candidates(pack, f, fl)
    assert masks["vegetation"][110:120, 110:130].all()
    assert not masks["vegetation"][500:510, 500:520].any()
    assert not masks["vegetation"][130:140, 150:170].any()
    assert masks["vegetation"].sum() == 200 and not masks["built_up"].any()
    assert stats["vegetation"]["enrichment"] > 1


def _write(path, arr, t):
    with rasterio.open(path, "w", driver="GTiff", width=N, height=N, count=1, dtype="uint8",
                       crs="EPSG:32642", transform=t, nodata=255) as dst:
        dst.write(arr, 1)


def test_optical_compares_only_inside_clear_sky(tmp_path):
    pack = _pack()
    official = np.zeros((N, N), bool)
    official[:100, :100] = True                    # radar flood: 100 ha
    pre = np.zeros((N, N), np.uint8)
    pre[300:310, 300:310] = 1                      # water already there before the event
    post = np.zeros((N, N), np.uint8)
    post[:100, :100] = 1                           # optical sees the same flood...
    post[300:310, 300:310] = 1                     # ...and the old pond, which must not count
    post[:, 50:] = np.where(np.arange(N)[None, 50:] < 100, 255, post[:, 50:])  # cloud over half the flood
    _write(tmp_path / "pre.tif", pre, pack.transform)
    _write(tmp_path / "post.tif", post, pack.transform)
    (tmp_path / "optical.json").write_text(json.dumps({"dates": [
        {"date": "2020-04-30", "sensor": "landsat7", "role": "pre", "resolution_m": 30, "source": "x", "file": "pre.tif"},
        {"date": "2020-05-08", "sensor": "landsat8", "role": "post", "resolution_m": 30, "source": "y", "file": "post.tif"},
    ]}))
    df, masks = optical.load(pack, official, tmp_path)
    r = df.iloc[0]
    assert r.radar_flood_ha_clear == 50.0 and r.new_water_ha_clear == 50.0
    assert r.water_vs_radar == 1.0 and r.radar_seen_pct == 100.0
    assert (masks["landsat8_20200508"][:100, 50:100] == 255).all()


def test_coherence_loss_only_on_stable_built_up_outside_the_flood(tmp_path):
    from hydro import coherence
    pack = _pack(wc=40)
    pack.worldcover[200:240, 200:240] = 50            # a village next to the flood
    pack.worldcover[500:540, 500:540] = 50            # a village far away
    pack.profile = {"crs": "EPSG:32642"}
    pre, post_vv, post_vh = _scene()
    fl = detect_flood(pack, Filtered(pre, post_vv, np.full((N, N), -15.0), post_vh), PARAMS)
    t = from_origin(0, N * 10, 40, 40)                # coherence on a 40 m grid, like HyP3
    n = N // 4
    ref = np.full((n, n), 80, np.uint8)
    co = np.full((n, n), 75, np.uint8)
    co[50:60, 50:60] = 15                              # near village (rows/cols 200-240 at 10 m) lost coherence
    co[:25, :25] = 10                                  # the flood itself
    co[100:110, 0:10] = 10                             # cropland lost coherence too: never a candidate
    for name, arr in (("ref.tif", ref), ("co.tif", co)):
        with rasterio.open(tmp_path / name, "w", driver="GTiff", width=n, height=n, count=1, dtype="uint8",
                           crs="EPSG:32642", transform=t, nodata=255) as dst:
            dst.write(arr, 1)
    (tmp_path / "coherence.json").write_text(json.dumps({"pairs": [
        {"pair": "a", "role": "reference", "file": "ref.tif"}, {"pair": "b", "role": "co_event", "file": "co.tif"}]}))
    cand, stats = coherence.load(pack, fl, tmp_path)
    assert cand[205:235, 205:235].all()               # the near village is flagged
    assert not cand[500:540, 500:540].any()           # the stable far village is not
    assert not cand[400:440, 0:40].any()              # cropland is never flagged
    assert not (cand & fl.mask).any()                 # nothing already in the flood map
    assert stats["built_up_far_rate_pct"] == 0.0
