"""Official figures split by district (tuman), plus a modelled population context.

District lines: geoBoundaries gbOpen UZB ADM2 (OCHA ROCCA 2020), saved by scripts/fetch_districts.py.
They are simplified humanitarian boundaries, so the split near a line is approximate. The totals are
exact: every pixel inside the pilot boundary goes to exactly one district (pixels in slivers that no
district polygon covers go to the nearest district), and every clipped road metre likewise. The
district rows therefore add up to the four official figures; scripts/check_outputs.py checks this.

Population (context only, never an official figure): GHS-POP R2023A epoch 2020, 100 m cells aligned
with the pack grid (scripts/fetch_population.py). GHS-POP is modelled residential population, not
people present on 5 May 2020. Two bounds are reported:

  residents_weighted   sum over cells of population x share of the cell's 100 pack pixels that are flood
                       (assumes residents are spread evenly within each hectare: a lower estimate)
  residents_touching   population of every cell with at least one flood pixel (an upper bound)
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from scipy.ndimage import distance_transform_edt

from .config import HA_PER_PIXEL
from .flood import CONF_HIGH, FloodResult
from .io import Pack

ROAD_GROUPS = {
    "main": {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
             "secondary", "secondary_link", "tertiary", "tertiary_link"},
    "local": {"unclassified", "residential", "living_street", "road"},
    "track": {"track"},
}
# The pack's OSM names are transliterated Russian-style; the report uses the Uzbek Latin names.
NAMES_UZ = {"Akaltin": "Oqoltin", "Mirzaabad": "Mirzaobod", "Sardoba": "Sardoba", "Khavas": "Xovos"}
POP_CELL = 10  # pack pixels per population cell side


def road_group(highway: str) -> str:
    for g, classes in ROAD_GROUPS.items():
        if highway in classes:
            return g
    return "other"


def _district_index(pack: Pack, d: gpd.GeoDataFrame) -> np.ndarray:
    """District number (0..n-1) for every pixel inside the pilot boundary, -1 outside."""
    idx = rasterize(((g, i + 1) for i, g in enumerate(d.geometry)), out_shape=pack.shape,
                    transform=pack.transform, fill=0, dtype="int16") - 1
    gap = pack.aoi_mask & (idx < 0)
    if gap.any():
        _, (r, c) = distance_transform_edt(idx < 0, return_indices=True)
        idx[gap] = idx[r[gap], c[gap]]
    idx[~pack.aoi_mask] = -1
    return idx


def _roads_by_district(exposed: gpd.GeoDataFrame, d: gpd.GeoDataFrame) -> pd.DataFrame:
    r = exposed[["highway", "is_drivable", "geometry"]].copy()
    parts = gpd.overlay(r, d[["district_no", "geometry"]], how="intersection", keep_geom_type=True)
    rest = gpd.overlay(r, d[["geometry"]].dissolve(), how="difference", keep_geom_type=True)
    if len(rest) and rest.length.sum() > 0.01:
        rest = gpd.sjoin_nearest(rest, d[["district_no", "geometry"]], how="left").drop(columns="index_right")
        rest = rest[~rest.index.duplicated()]
        parts = pd.concat([parts, rest[parts.columns]], ignore_index=True)
    parts["m"] = parts.length
    parts["group"] = parts["highway"].map(road_group)
    out = parts.pivot_table(index="district_no", columns="group", values="m", aggfunc="sum", fill_value=0.0)
    out["drivable"] = parts[parts["is_drivable"].astype(bool)].groupby("district_no")["m"].sum()
    out["all"] = parts.groupby("district_no")["m"].sum()
    return out.fillna(0.0) / 1000


def _population(pack: Pack, flood: FloodResult, idx: np.ndarray, folder: Path) -> dict | None:
    if not (folder / "population.json").exists():
        return None
    meta = json.loads((folder / "population.json").read_text())
    with rasterio.open(folder / meta["file"]) as src:
        pop = src.read(1).astype(np.float64)
        pt = src.transform
    t = pack.transform
    col0 = round((t.c - pt.c) / abs(t.a))
    row0 = round((pt.f - t.f) / abs(t.a))
    if (col0 % POP_CELL) or (row0 % POP_CELL) or round(pt.a / t.a) != POP_CELL:
        raise ValueError("population grid is not aligned with the pack grid (run scripts/fetch_population.py)")
    H, W = pop.shape[0] * POP_CELL, pop.shape[1] * POP_CELL

    def lift(a: np.ndarray, fill) -> np.ndarray:
        big = np.full((H, W), fill, a.dtype)
        big[row0:row0 + a.shape[0], col0:col0 + a.shape[1]] = a
        return big

    if row0 < 0 or col0 < 0 or row0 + pack.shape[0] > H or col0 + pack.shape[1] > W:
        raise ValueError("population grid does not cover the pack grid")

    def cells(a: np.ndarray) -> np.ndarray:
        return a.reshape(pop.shape[0], POP_CELL, pop.shape[1], POP_CELL).mean(axis=(1, 3))

    aoi_frac = cells(lift(pack.aoi_mask, False).astype(np.float32))
    flood_frac = cells(lift(flood.mask, False).astype(np.float32))
    # District of a cell = district of most of its pilot-boundary pixels.
    big_idx = lift(idx, np.int16(-1))
    n_d = int(idx.max()) + 1
    votes = np.stack([cells((big_idx == k).astype(np.float32)) for k in range(n_d)])
    cell_d = np.where(aoi_frac > 0, votes.argmax(axis=0), -1)

    pop_aoi = pop * aoi_frac
    weighted = pop * flood_frac
    touching = np.where(flood_frac > 0, pop, 0.0)
    rows = {}
    for k in range(n_d):
        m = cell_d == k
        rows[k] = {"residents_weighted": float(weighted[m].sum()), "residents_touching": float(touching[m].sum()),
                   "residents_in_pilot": float(pop_aoi[m].sum())}
    total_aoi = float(pop_aoi.sum())
    return {
        "by_district": rows,
        "summary": {
            "dataset": meta["dataset"], "licence": meta["licence"], "note": meta["note"],
            "residents_in_pilot_boundary": round(total_aoi),
            "earth_engine_sum_pilot_boundary": round(meta["ee_sum_pilot_boundary"]),
            "grid_vs_native_pct": round(100 * total_aoi / meta["ee_sum_pilot_boundary"], 1),
            "residents_weighted": round(float(weighted.sum())),
            "residents_touching": round(float(touching.sum())),
            "method": "weighted = population x flooded share of each 100 m cell (lower estimate); "
                      "touching = population of cells with any flood pixel (upper bound)",
        },
        "grid": (pop, pt),
    }


def settlement_residents(settlements: gpd.GeoDataFrame, pop_ctx: dict | None, radius_m: float = 1000.0) -> pd.Series | None:
    """Modelled residents of the 100 m cells whose centre lies within `radius_m` of each settlement point."""
    if pop_ctx is None:
        return None
    pop, pt = pop_ctx["grid"]
    rows, cols = np.indices(pop.shape)
    xs, ys = pt.c + (cols + 0.5) * pt.a, pt.f + (rows + 0.5) * pt.e
    x0, y1 = pt.c, pt.f
    x1, y0 = x0 + pop.shape[1] * pt.a, y1 + pop.shape[0] * pt.e
    out = []
    for p in settlements.to_crs(32642).geometry:
        if not (x0 + radius_m <= p.x <= x1 - radius_m and y0 + radius_m <= p.y <= y1 - radius_m):
            out.append(pd.NA)  # the circle leaves the population grid: no honest value
            continue
        m = (xs - p.x) ** 2 + (ys - p.y) ** 2 <= radius_m ** 2
        out.append(int(round(float(pop[m].sum()))))
    return pd.Series(out, index=settlements.index, dtype="Int64")


def by_district(pack: Pack, flood: FloodResult, exposed_roads: gpd.GeoDataFrame, districts_path: Path,
                pop_folder: Path) -> tuple[pd.DataFrame, dict]:
    d = gpd.read_file(districts_path).to_crs(pack.aoi.crs)
    meta = json.loads(districts_path.with_suffix(".json").read_text())
    d = d.clip(pack.aoi.union_all())
    d = d[~d.geometry.is_empty].sort_values("district").reset_index(drop=True)
    d["district_no"] = range(len(d))
    idx = _district_index(pack, d)
    roads = _roads_by_district(exposed_roads, d)
    pop = _population(pack, flood, idx, pop_folder)

    high = flood.confidence == CONF_HIGH
    built = pack.worldcover == 50
    rows = []
    for k, name in enumerate(d["district"]):
        m = idx == k
        fm = m & flood.mask
        r = roads.loc[k] if k in roads.index else pd.Series(dtype=float)
        row = {
            "district": NAMES_UZ.get(name, name),
            "district_source_name": name,
            "pilot_area_ha": round(float(m.sum()) * HA_PER_PIXEL, 1),
            "flood_ha": round(float(fm.sum()) * HA_PER_PIXEL, 1),
            "flood_high_ha": round(float((fm & high).sum()) * HA_PER_PIXEL, 1),
            "cropland_ha": round(float((fm & pack.cropland).sum()) * HA_PER_PIXEL, 1),
            "built_up_ha": round(float((fm & built).sum()) * HA_PER_PIXEL, 1),
            "roads_drivable_km": round(float(r.get("drivable", 0.0)), 2),
            "roads_all_km": round(float(r.get("all", 0.0)), 2),
            "roads_main_km": round(float(r.get("main", 0.0)), 2),
            "roads_local_km": round(float(r.get("local", 0.0)), 2),
            "roads_track_km": round(float(r.get("track", 0.0)), 2),
            "roads_other_km": round(float(r.get("other", 0.0)), 2),
        }
        if pop is not None:
            p = pop["by_district"][k]
            row |= {"residents_weighted": int(round(p["residents_weighted"])),
                    "residents_touching": int(round(p["residents_touching"])),
                    "residents_in_pilot": int(round(p["residents_in_pilot"]))}
        rows.append(row)
    table = pd.DataFrame(rows).sort_values("flood_ha", ascending=False).reset_index(drop=True)
    ctx = {
        "boundaries": {k: meta[k] for k in ("source", "source_url", "licence", "note")},
        "road_groups": {g: sorted(c) for g, c in ROAD_GROUPS.items()} | {"other": "service, path, footway, other classes"},
        "population": pop["summary"] if pop else None,
        "_pop": pop,
    }
    return table, ctx
