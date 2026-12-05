"""Exposure of cropland and roads to the mapped new-flood extent.

Interpretation rule (from the brief): an asset inside the mapped flood footprint is
*potentially exposed*. This does not establish damage, road closure or presence of people.

* Cropland: flood mask AND ESA WorldCover 2020 class 40 (cropland_mask_2020.tif == 1).
* Roads: OSM line geometry is CLIPPED to the flood polygons and the clipped length is
  measured in EPSG:32642 — never the full length of a segment that merely touches water.
  Current OSM geometry post-dates May 2020, so road totals are labelled *indicative*.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd

from .config import HA_PER_PIXEL
from .io import Pack

DRIVABLE_CLASSES = [
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street",
]


def cropland_exposure(pack: Pack, flood_mask: np.ndarray) -> tuple[np.ndarray, float]:
    exposed = flood_mask & pack.cropland
    return exposed, float(exposed.sum()) * HA_PER_PIXEL


def builtup_exposure_ha(pack: Pack, flood_mask: np.ndarray) -> float:
    return float((flood_mask & (pack.worldcover == 50)).sum()) * HA_PER_PIXEL


def clip_roads(roads: gpd.GeoDataFrame, flood_polys: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Intersect road lines with the flood footprint; keep only line parts inside water."""
    keep = ["osm_id", "highway", "is_drivable", "name", "ref", "surface"]
    cols = [c for c in keep if c in roads.columns]
    r = roads[cols + ["geometry"]].copy()
    r["source_length_m"] = r.length
    flood = flood_polys[["geometry"]]
    clipped = gpd.overlay(r, flood, how="intersection", keep_geom_type=True)
    # A road crossing several flood patches yields several parts — merge them per OSM way.
    # (Dissolve on osm_id only: grouping on nullable columns such as `name` would drop rows.)
    if len(clipped):
        clipped = clipped.dissolve(by="osm_id", as_index=False, aggfunc="first")
    clipped["exposed_m"] = clipped.length.round(2)
    clipped["exposed_km"] = (clipped["exposed_m"] / 1000).round(4)
    return clipped[clipped["exposed_m"] > 0].reset_index(drop=True)


def roads_by_class(roads: gpd.GeoDataFrame, exposed: gpd.GeoDataFrame) -> pd.DataFrame:
    """Every OSM class present in the pack, including classes with zero exposure."""
    classes = roads.groupby("highway")["is_drivable"].first().reset_index()
    exp = exposed.groupby("highway")["exposed_m"].sum() if len(exposed) else pd.Series(dtype=float)
    total = roads.assign(_m=roads.length).groupby("highway")["_m"].sum()
    classes["exposed_km"] = classes["highway"].map(exp).fillna(0.0) / 1000
    classes["total_km"] = classes["highway"].map(total) / 1000
    classes["exposed_pct"] = (100 * classes["exposed_km"] / classes["total_km"]).round(2)
    classes["exposed_km"] = classes["exposed_km"].round(3)
    classes["total_km"] = classes["total_km"].round(3)
    classes["is_drivable"] = classes["is_drivable"].astype(bool)
    return classes.sort_values(["is_drivable", "exposed_km"], ascending=[False, False]).reset_index(drop=True)


def road_totals(by_class: pd.DataFrame) -> dict:
    return {
        "drivable_km": round(float(by_class.loc[by_class["is_drivable"], "exposed_km"].sum()), 2),
        "all_km": round(float(by_class["exposed_km"].sum()), 2),
    }
