"""Ranked inspection locations ("check first"), built from the data pack.

Optional: crossings that isolate a settlement (hydro/network.py, offline OSM place file in data/) add a
bonus and a small quota. Without that file the list is computed from the data pack alone.

Candidates
  road            each clipped road part inside the flood (midpoint)
  cropland        largest contiguous blocks of potentially exposed cropland
  settlement_edge built-up pixels (WorldCover 50) within 100 m of the flood
  uncertain zone  sizeable flood patches dominated by low-confidence pixels

Transparent score (weights published in the README):

  score = 0.35 * road_class      trunk/primary 1.0, secondary 0.8, tertiary 0.6,
                                 unclassified/residential/living_street 0.5, other 0.2
        + 0.25 * flood_share     share of flooded pixels within 500 m (how surrounded by water)
        + 0.20 * builtup_near    min(1, built-up ha within 300 m / 5 ha)
        + 0.20 * confidence      high 1.0, medium 0.6, uncertain 0.3
        + isolation bonus        +0.15 (high) / +0.10 (medium) if closing this road alone cuts a settlement off,
                                 +0.05 if it is one of several flooded crossings that together do

Selection: candidates closer than 500 m to an already chosen one are skipped, at most one
location per OSM way and two per named road, and each candidate type gets a small quota (roads 4, cropland 3,
settlement edge 3, uncertain 1; cropland quota filled by block size) before the remaining slots are filled by score. The final
list is ranked by score.
Nothing here claims damage or closure — every row is a place to verify first.
"""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.ndimage import binary_dilation, label
from shapely.geometry import Point

from .config import CRS_ANALYSIS, CRS_LATLON, EVENT, HA_PER_PIXEL
from .flood import CONF_HIGH, CONF_MEDIUM, CONF_NAMES, CONF_UNCERTAIN, FloodResult
from .io import Pack

W_ROAD, W_PATCH, W_BUILT, W_CONF = 0.35, 0.25, 0.20, 0.20
# Bonus for a flooded crossing on every mapped route out of a settlement (hydro/network.py), by isolation confidence.
ISOLATION_BONUS = {"high": 0.15, "medium": 0.10}   # the way alone cuts the settlement off
CUT_SET_BONUS = 0.05                                # one of several crossings that together do
ROAD_WEIGHT = {
    "motorway": 1.0, "trunk": 1.0, "primary": 1.0, "motorway_link": 1.0, "trunk_link": 1.0, "primary_link": 1.0,
    "secondary": 0.8, "secondary_link": 0.8, "tertiary": 0.6, "tertiary_link": 0.6,
    "unclassified": 0.5, "residential": 0.5, "living_street": 0.5,
}
CONF_SCORE = {CONF_HIGH: 1.0, CONF_MEDIUM: 0.6, CONF_UNCERTAIN: 0.3}
MIN_SPACING_M = 500.0


def _rc(pack: Pack, x: float, y: float) -> tuple[int, int]:
    c, r = ~pack.transform * (x, y)
    return int(r), int(c)


def _window(arr: np.ndarray, r: int, c: int, rad: int) -> np.ndarray:
    return arr[max(r - rad, 0): r + rad + 1, max(c - rad, 0): c + rad + 1]


def _component_points(mask: np.ndarray, pack: Pack, min_px: int) -> list[tuple[float, float, int]]:
    """(x, y, n_pixels) of an interior pixel nearest each component's centroid."""
    labels, n = label(mask, structure=np.ones((3, 3), bool))
    if n == 0:
        return []
    idx = np.flatnonzero(labels)
    lab = labels.ravel()[idx]
    rows, cols = np.divmod(idx, mask.shape[1])
    sizes = np.bincount(lab, minlength=n + 1)
    mr = np.bincount(lab, rows, minlength=n + 1) / np.maximum(sizes, 1)
    mc = np.bincount(lab, cols, minlength=n + 1) / np.maximum(sizes, 1)
    out = []
    order = np.argsort(lab, kind="stable")
    lab_s, rows_s, cols_s = lab[order], rows[order], cols[order]
    starts = np.searchsorted(lab_s, np.arange(1, n + 1))
    ends = np.searchsorted(lab_s, np.arange(1, n + 1), side="right")
    for k in range(1, n + 1):
        if sizes[k] < min_px:
            continue
        rr, cc = rows_s[starts[k - 1]: ends[k - 1]], cols_s[starts[k - 1]: ends[k - 1]]
        j = int(np.argmin((rr - mr[k]) ** 2 + (cc - mc[k]) ** 2))
        x, y = pack.transform * (cc[j] + 0.5, rr[j] + 0.5)
        out.append((x, y, int(sizes[k])))
    return out


def build_candidates(pack: Pack, flood: FloodResult, exposed_roads: gpd.GeoDataFrame,
                     exposed_cropland: np.ndarray) -> pd.DataFrame:
    cands = []
    # Roads: one candidate per clipped part.
    if len(exposed_roads):
        parts = exposed_roads.explode(index_parts=False)
        for _, rd in parts.iterrows():
            if rd.geometry.length < 30:
                continue
            mid = rd.geometry.interpolate(0.5, normalized=True)
            cands.append({"source": "road", "x": mid.x, "y": mid.y, "osm_id": rd["osm_id"],
                          "highway": rd["highway"], "road_name": rd.get("name") or "",
                          "clipped_m": float(rd["exposed_m"])})
    # Cropland blocks (>= 5 ha).
    for x, y, n in _component_points(exposed_cropland, pack, min_px=500):
        cands.append({"source": "cropland", "x": x, "y": y, "block_ha": n * HA_PER_PIXEL})
    # Settlement edge: built-up within 100 m of flood.
    near_flood = binary_dilation(flood.mask, iterations=10)
    edge = near_flood & (pack.worldcover == 50) & pack.aoi_mask
    for x, y, n in _component_points(edge, pack, min_px=10):
        cands.append({"source": "settlement_edge", "x": x, "y": y, "builtup_edge_ha": n * HA_PER_PIXEL})
    # Uncertain zones: patches >= 5 ha where most pixels are low-confidence.
    unc = flood.confidence == CONF_UNCERTAIN
    for x, y, n in _component_points(unc, pack, min_px=500):
        cands.append({"source": "uncertain_zone", "x": x, "y": y, "uncertain_ha": n * HA_PER_PIXEL})
    return pd.DataFrame(cands)


def _isolation_index(isolating: gpd.GeoDataFrame | None) -> dict:
    """osm_id -> (sorted settlement names, best isolation confidence, detail per settlement).

    detail: [{"place", "alone": this way alone cuts the place off, "n": flooded crossings around it}]
    """
    if isolating is None or not len(isolating):
        return {}
    out = {}
    for osm_id, grp in isolating.groupby("osm_id"):
        confs = set(grp["isolation_confidence"])
        g = grp.drop_duplicates("place").sort_values("place")
        alone = g["alone_cuts_off"] if "alone_cuts_off" in g else [False] * len(g)
        n = g["crossings_for_place"] if "crossings_for_place" in g else [0] * len(g)
        detail = [{"place": pl, "alone": bool(a), "n": int(k)} for pl, a, k in zip(g["place"], alone, n)]
        out[osm_id] = (sorted(set(grp["place"])), "high" if "high" in confs else "medium", detail)
    return out


def score_candidates(pack: Pack, flood: FloodResult, cands: pd.DataFrame,
                     exposed_roads: gpd.GeoDataFrame, isolating: gpd.GeoDataFrame | None = None) -> pd.DataFrame:
    flood_lab, _ = label(flood.mask, structure=np.ones((3, 3), bool))
    patch_px = np.bincount(flood_lab.ravel())
    patch_px[0] = 0
    built = pack.worldcover == 50
    roads_idx = exposed_roads.sindex if len(exposed_roads) else None
    iso = _isolation_index(isolating)

    recs = []
    for _, c in cands.iterrows():
        r, col = _rc(pack, c.x, c.y)
        # Road class: the candidate's own road, else the best exposed road within 150 m.
        road_w, best_hw, best_len = 0.0, "", 0.0
        if c.source == "road":
            road_w, best_hw, best_len = ROAD_WEIGHT.get(c.highway, 0.2), c.highway, c.clipped_m
        elif roads_idx is not None:
            hits = exposed_roads.iloc[roads_idx.query(Point(c.x, c.y).buffer(150))]
            for _, h in hits.iterrows():
                w = ROAD_WEIGHT.get(h["highway"], 0.2)
                if w > road_w or (w == road_w and h["exposed_m"] > best_len):
                    road_w, best_hw, best_len = w, h["highway"], float(h["exposed_m"])
        # Flood share within 500 m, and the largest patch nearby (reported, not scored).
        win = _window(flood.mask, r, col, 50)
        patch_score = float(win.mean()) if win.size else 0.0
        labs = _window(flood_lab, r, col, 15)
        labs = labs[labs > 0]
        patch = int(patch_px[labs].max()) if labs.size else 0
        # Built-up within 300 m.
        built_ha = float(_window(built, r, col, 30).sum()) * HA_PER_PIXEL
        built_score = min(1.0, built_ha / 5.0)
        # Confidence: dominant class of flood pixels within 50 m (fallback 150 m).
        conf_codes = _window(flood.confidence, r, col, 5)
        conf_codes = conf_codes[conf_codes > 0]
        if conf_codes.size == 0:
            conf_codes = _window(flood.confidence, r, col, 15)
            conf_codes = conf_codes[conf_codes > 0]
        conf = int(np.bincount(conf_codes).argmax()) if conf_codes.size else CONF_UNCERTAIN
        if c.source == "uncertain_zone":
            conf = CONF_UNCERTAIN

        score = W_ROAD * road_w + W_PATCH * patch_score + W_BUILT * built_score + W_CONF * CONF_SCORE[conf]
        places, iso_conf, iso_detail = iso.get(c.get("osm_id"), ([], "", [])) if c.source == "road" else ([], "", [])
        alone = any(d["alone"] for d in iso_detail)
        score += ISOLATION_BONUS.get(iso_conf, 0.0) if alone else (CUT_SET_BONUS if places else 0.0)
        recs.append({**c.to_dict(), "road_w": road_w, "near_highway": best_hw, "near_road_m": best_len,
                     "isolates": ", ".join(places), "isolation_confidence": iso_conf,
                     "isolation_detail": json.dumps(iso_detail, ensure_ascii=False), "isolates_alone": alone,
                     "patch_ha": patch * HA_PER_PIXEL, "flood_share_500m": patch_score, "builtup_ha_300m": built_ha,
                     "conf_code": conf, "score": round(score, 4)})
    return pd.DataFrame(recs).sort_values("score", ascending=False).reset_index(drop=True)


def _asset_type(row) -> str:
    if row.source == "road":
        return "mixed" if row.builtup_ha_300m >= 10.0 else "road"
    if row.source == "settlement_edge":
        return "mixed" if row.road_w >= 0.8 else "settlement_edge"
    if row.source == "cropland":
        return "mixed" if row.road_w >= 0.8 else "cropland"
    return "mixed"


def _reason_parts(row) -> list[tuple[dict, str]]:
    """(machine-readable clause, English text) pairs; the English join is `priority_reason`.

    Codes let a translated UI rebuild the sentence without parsing English:
    every_route_out, one_of_crossings, road_in_flood, road_within_150m, cropland_block, builtup_margin,
    uncertain_zone, share_500m, builtup_300m.
    """
    parts = []
    if getattr(row, "isolates", ""):
        detail = json.loads(getattr(row, "isolation_detail", "") or "[]") or \
            [{"place": pl, "alone": True, "n": 1} for pl in row.isolates.split(", ")]
        sole = [d["place"] for d in detail if d["alone"]]
        shared = [d for d in detail if not d["alone"]]
        if sole:  # closing this one way cuts the settlement off: the strong statement is true
            parts.append(({"code": "every_route_out", "places": sole, "confidence": row.isolation_confidence},
                          f"on every mapped drivable route out of {', '.join(sole)} "
                          f"({row.isolation_confidence} isolation confidence)"))
        for d in shared:  # one member of a cut set: every route uses at least one of the n crossings
            parts.append(({"code": "one_of_crossings", "places": [d["place"]], "crossings": d["n"],
                           "confidence": row.isolation_confidence},
                          f"one of {d['n']} flooded crossings around {d['place']}: every mapped drivable route "
                          f"out uses at least one of them ({row.isolation_confidence} isolation confidence)"))
    if row.source == "road":
        name = row.road_name if isinstance(row.road_name, str) and row.road_name else ""
        km = round(row.clipped_m / 1000, 2)
        label = f" '{name}'" if name else ""
        parts.append(({"code": "road_in_flood", "highway": row.highway, "name": name, "km": km},
                      f"{row.highway} road{label}: {km:.2f} km of this way inside the flood"))
    elif row.near_highway:
        km = round(row.near_road_m / 1000, 2)
        parts.append(({"code": "road_within_150m", "highway": row.near_highway, "km": km},
                      f"{row.near_highway} road within 150 m ({km:.2f} km exposed)"))
    if row.source == "cropland":
        parts.append(({"code": "cropland_block", "ha": round(row.block_ha, 1)},
                      f"contiguous exposed cropland block {row.block_ha:.1f} ha"))
    if row.source == "settlement_edge":
        parts.append(({"code": "builtup_margin", "ha": round(row.builtup_edge_ha, 1)},
                      f"built-up area at flood margin ({row.builtup_edge_ha:.1f} ha within 100 m)"))
    if row.source == "uncertain_zone":
        parts.append(({"code": "uncertain_zone", "ha": round(row.uncertain_ha, 1)},
                      f"high-impact uncertain zone ({row.uncertain_ha:.1f} ha near threshold)"))
    pct = int(f"{100 * row.flood_share_500m:.0f}")
    parts.append(({"code": "share_500m", "pct": pct}, f"{pct}% of the 500 m surroundings flooded"))
    if row.builtup_ha_300m >= 0.5 and row.source != "settlement_edge":
        parts.append(({"code": "builtup_300m", "ha": round(row.builtup_ha_300m, 1)},
                      f"{row.builtup_ha_300m:.1f} ha built-up within 300 m"))
    return parts


def _reason(row) -> str:
    return "; ".join(text for _, text in _reason_parts(row))


EVIDENCE = {CONF_HIGH: ("vv_vh", "VV and VH both dropped"),
            CONF_MEDIUM: ("vv_only", "VV-only evidence"),
            CONF_UNCERTAIN: ("near_threshold", "close to detection threshold")}


QUOTA = {"road": 4, "cropland": 3, "settlement_edge": 3, "uncertain_zone": 1}
ISOLATION_QUOTA = 2  # crossings that isolate different settlements, taken first when available
MAX_PER_ROAD_NAME = 2


def select(scored: pd.DataFrame, n: int = 12) -> pd.DataFrame:
    xy = scored[["x", "y"]].to_numpy()
    osm = scored["osm_id"].to_numpy() if "osm_id" in scored else np.full(len(scored), np.nan)
    names = scored.get("road_name", pd.Series([""] * len(scored))).fillna("").astype(str).to_numpy()
    src = scored["source"].to_numpy()
    chosen: list[int] = []

    def ok(i: int) -> bool:
        if i in chosen:
            return False
        if not pd.isna(osm[i]) and any(osm[j] == osm[i] for j in chosen):
            return False
        if names[i] and sum(names[j] == names[i] for j in chosen) >= MAX_PER_ROAD_NAME:
            return False
        return all(np.hypot(*(xy[i] - xy[j])) >= MIN_SPACING_M for j in chosen)

    if "isolates" in scored:  # one crossing per isolated settlement group, best score first
        seen: set[str] = set()
        has = np.flatnonzero(scored["isolates"].fillna("").astype(str).str.len().to_numpy() > 0)
        if "isolates_alone" in scored:  # crossings that alone cut a settlement off come first
            has = has[np.argsort(~scored["isolates_alone"].to_numpy()[has].astype(bool), kind="stable")]
        for i in has:
            if len(chosen) == ISOLATION_QUOTA:
                break
            names_i = set(scored["isolates"].iloc[i].split(", "))
            if not (names_i & seen) and ok(i):
                chosen.append(i)
                seen |= names_i
    for source, q in QUOTA.items():  # guaranteed variety
        taken = 0
        idx = np.flatnonzero(src == source)
        if source == "cropland":  # brief: "largest contiguous flooded cropland blocks"
            idx = idx[np.argsort(-scored["block_ha"].to_numpy()[idx], kind="stable")]
        for i in idx:
            if taken == q or len(chosen) == n:
                break
            if ok(i):
                chosen.append(i)
                taken += 1
    for i in range(len(scored)):  # fill the rest by score
        if len(chosen) == n:
            break
        if ok(i):
            chosen.append(i)
    return scored.iloc[sorted(chosen, key=lambda i: -scored["score"].iloc[i])].reset_index(drop=True)


def priority_locations(pack: Pack, flood: FloodResult, exposed_roads: gpd.GeoDataFrame,
                       exposed_cropland: np.ndarray, n: int = 12,
                       isolating: gpd.GeoDataFrame | None = None) -> gpd.GeoDataFrame:
    cands = build_candidates(pack, flood, exposed_roads, exposed_cropland)
    top = select(score_candidates(pack, flood, cands, exposed_roads, isolating), n)
    gdf = gpd.GeoDataFrame(top, geometry=gpd.points_from_xy(top.x, top.y), crs=CRS_ANALYSIS)
    ll = gdf.to_crs(CRS_LATLON)
    post = EVENT["post"]["date"]
    out = pd.DataFrame({
        "location_id": [f"FL-{i + 1:03d}" for i in range(len(gdf))],
        "lat": ll.geometry.y.round(6),
        "lon": ll.geometry.x.round(6),
        "asset_type": [_asset_type(r) for r in top.itertuples()],
        "priority_rank": range(1, len(gdf) + 1),
        "priority_reason": [_reason(r) for r in top.itertuples()],
        "confidence": [CONF_NAMES[c] for c in top.conf_code],
        "notes": [f"S1A post {post}; potentially exposed — verify on site; {EVIDENCE[c][1]}" for c in top.conf_code],
        "score": top.score.round(3),
        # Machine-readable twins of priority_reason / notes (JSON string, same order as the English clauses).
        "reason_parts": [json.dumps([d for d, _ in _reason_parts(r)], ensure_ascii=False) for r in top.itertuples()],
        "evidence": [EVIDENCE[c][0] for c in top.conf_code],
    })
    return gpd.GeoDataFrame(out, geometry=ll.geometry.values, crs=CRS_LATLON)
