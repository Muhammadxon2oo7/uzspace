"""Settlements whose every mapped drivable route out of the pilot area crosses the flood footprint.

The flooded crossings listed for a settlement form a CUT SET: every route out uses at least one of
them. A single crossing is "on every route" only if closing it alone cuts the settlement off
(`alone_cuts_off`); the wording in the priority list follows that distinction.

Graph of drivable OSM roads (pack layer), nodes = road vertices snapped at 1 m, edges = consecutive
vertices. Destinations ("exits") are road vertices on the pilot boundary: the pack roads are clipped
to it, so a road leaving the area ends there. A settlement is *potentially isolated* when no road
node within PLACE_RADIUS_M of it can reach any exit once edges touching the flood are removed.

Safeguards (each one reported):
  * control: on the dry graph every assessed settlement must reach an exit; nodes that cannot are
    never used, so topology gaps cannot produce false isolation;
  * settlements outside the pilot boundary, or with no connected drivable road within the radius,
    are reported as not assessed;
  * the output is indicative: OSM roads post-date May 2020 and place points are approximate.

The result says nothing about whether a road was actually impassable — only that every mapped
drivable route crosses the mapped flood footprint.
"""

from __future__ import annotations

from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .config import CRS_ANALYSIS

SNAP_M = 1.0
MIN_CROSS_M = 20.0        # an edge counts as flooded if >= 2 pixels of it lie in the footprint (ignores corner grazes)
ROBUST_CROSS_M = 50.0     # isolation that survives this stricter rule is reported as "high" confidence
EXIT_TOL_M = 2.0
PLACE_RADIUS_M = 500.0
ROAD_RANK = {"motorway": 6, "trunk": 6, "primary": 5, "secondary": 4, "tertiary": 3, "unclassified": 2,
             "residential": 2, "living_street": 1}


@dataclass
class RoadGraph:
    xy: np.ndarray            # node coordinates (n, 2)
    u: np.ndarray             # edge start node
    v: np.ndarray             # edge end node
    seg: np.ndarray           # shapely LineString per edge
    highway: np.ndarray       # road class per edge
    name: np.ndarray          # road name per edge
    osm_id: np.ndarray
    exits: np.ndarray         # bool per node

    @property
    def n(self) -> int:
        return len(self.xy)


def build_graph(roads: gpd.GeoDataFrame, aoi: gpd.GeoDataFrame, drivable_only: bool = True) -> RoadGraph:
    r = (roads[roads["is_drivable"]] if drivable_only else roads).explode(index_parts=False)
    r = r[r.geom_type == "LineString"]
    coords, owner = [], []
    for i, g in enumerate(r.geometry.values):
        c = np.asarray(g.coords)[:, :2]
        coords.append(c)
        owner.append(np.full(len(c), i))
    pts = np.vstack(coords)
    own = np.concatenate(owner)

    # 1 m snapping: union all vertices closer than SNAP_M (shared junctions, digitising gaps)
    pairs = cKDTree(pts).query_pairs(SNAP_M, output_type="ndarray")
    m = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(pts), len(pts)))
    _, node = connected_components(m, directed=False)
    xy = np.zeros((node.max() + 1, 2))
    xy[node] = pts                                  # representative coordinate per node

    same_line = own[:-1] == own[1:]
    a, b = node[:-1][same_line], node[1:][same_line]
    keep = a != b
    a, b = a[keep], b[keep]
    li = own[:-1][same_line][keep]
    seg = shapely.linestrings(np.stack([pts[:-1][same_line][keep], pts[1:][same_line][keep]], axis=1))

    boundary = aoi.to_crs(CRS_ANALYSIS).boundary.union_all()
    exits = shapely.distance(shapely.points(xy), boundary) <= EXIT_TOL_M
    return RoadGraph(xy=xy, u=a, v=b, seg=seg,
                     highway=r["highway"].to_numpy()[li], name=r["name"].fillna("").to_numpy()[li],
                     osm_id=r["osm_id"].to_numpy()[li], exits=exits)


def _reach_exit(g: RoadGraph, edge_ok: np.ndarray) -> np.ndarray:
    """Bool per node: can it reach a boundary exit using only edges where edge_ok is True?"""
    u, v = g.u[edge_ok], g.v[edge_ok]
    m = coo_matrix((np.ones(len(u)), (u, v)), shape=(g.n, g.n))
    _, comp = connected_components(m, directed=False)
    good = np.zeros(comp.max() + 1, bool)
    good[np.unique(comp[g.exits])] = True
    return good[comp], comp


def flooded_length(g: RoadGraph, flood_polys: gpd.GeoDataFrame) -> np.ndarray:
    """Metres of each edge inside the flood footprint."""
    tree = shapely.STRtree(flood_polys.geometry.values)
    hit = np.unique(tree.query(g.seg, predicate="intersects")[0])
    out = np.zeros(len(g.seg))
    if len(hit):
        out[hit] = shapely.length(shapely.intersection(g.seg[hit], flood_polys.union_all()))
    return out


SENSITIVITY_RADII_M = (250.0, 1000.0)


def _isolated(tree: cKDTree, pt, radius: float, dry_ok: np.ndarray, flood_ok: np.ndarray) -> bool | None:
    """True/False, or None when no connected road node lies within the radius."""
    near = np.array(tree.query_ball_point([pt.x, pt.y], radius), dtype=int)
    near = near[dry_ok[near]] if len(near) else near
    return None if not len(near) else bool(not flood_ok[near].any())


def assess(places: gpd.GeoDataFrame, roads: gpd.GeoDataFrame, aoi: gpd.GeoDataFrame,
           flood_polys: gpd.GeoDataFrame) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, dict]:
    """Return (places with status, flooded crossings that isolate them, summary)."""
    g = build_graph(roads, aoi)
    wet_m = flooded_length(g, flood_polys)
    wet = wet_m >= MIN_CROSS_M
    dry_ok, _ = _reach_exit(g, np.ones(len(wet), bool))
    flood_ok, comp = _reach_exit(g, ~wet)
    strict_ok, _ = _reach_exit(g, ~(wet_m >= ROBUST_CROSS_M))

    p = places.to_crs(CRS_ANALYSIS).copy()
    inside = p.within(aoi.to_crs(CRS_ANALYSIS).union_all())
    tree = cKDTree(g.xy)
    status, reason, n_near, conf = [], [], [], []
    for pt, ins in zip(p.geometry, inside):
        if not ins:
            status.append("not_assessed"); reason.append("outside the pilot boundary"); n_near.append(0)
            conf.append("")
            continue
        near = np.array(tree.query_ball_point([pt.x, pt.y], PLACE_RADIUS_M), dtype=int)
        near = near[dry_ok[near]] if len(near) else near          # control: only nodes that reach an exit when dry
        n_near.append(len(near))
        if not len(near):
            status.append("not_assessed"); reason.append(f"no connected drivable road within {PLACE_RADIUS_M:.0f} m")
            conf.append("")
        elif flood_ok[near].any():
            status.append("connected"); reason.append("at least one mapped drivable route avoids the flood footprint")
            conf.append("")
        else:
            status.append("potentially_isolated")
            robust = not strict_ok[near].any()
            conf.append("high" if robust else "medium")
            reason.append("every mapped drivable route out of the pilot area crosses the flood footprint"
                          + ("" if robust else f" (some crossings are only {MIN_CROSS_M:.0f}-{ROBUST_CROSS_M:.0f} m long)"))
    p["status"], p["reason"], p["road_nodes_within_500m"], p["isolation_confidence"] = status, reason, n_near, conf

    # Sensitivity of the result to two choices: the search radius around the place point, and
    # whether service roads and tracks count as a way out. "robust" = holds under every variant.
    iso = p["status"].to_numpy() == "potentially_isolated"
    for radius in SENSITIVITY_RADII_M:
        p[f"isolated_r{radius:.0f}m"] = [_isolated(tree, pt, radius, dry_ok, flood_ok) if ins else None
                                         for pt, ins in zip(p.geometry, inside)]
    g_all = build_graph(roads, aoi, drivable_only=False)
    wet_all = flooded_length(g_all, flood_polys) >= MIN_CROSS_M
    dry_all, _ = _reach_exit(g_all, np.ones(len(wet_all), bool))
    flood_all, _ = _reach_exit(g_all, ~wet_all)
    tree_all = cKDTree(g_all.xy)
    p["isolated_all_road_classes"] = [_isolated(tree_all, pt, PLACE_RADIUS_M, dry_all, flood_all) if ins else None
                                      for pt, ins in zip(p.geometry, inside)]
    variants = [f"isolated_r{r:.0f}m" for r in SENSITIVITY_RADII_M] + ["isolated_all_road_classes"]
    p["robust_to_assumptions"] = iso & np.all([p[c].eq(True).to_numpy() for c in variants], axis=0)

    # crossings: flooded edges touching the dry component(s) of each isolated settlement
    rows = []
    for i in np.flatnonzero(p["status"].to_numpy() == "potentially_isolated"):
        pt = p.geometry.iloc[i]
        near = np.array(tree.query_ball_point([pt.x, pt.y], PLACE_RADIUS_M), dtype=int)
        comps = set(comp[near[dry_ok[near]]])
        touch = wet & (np.isin(comp[g.u], list(comps)) | np.isin(comp[g.v], list(comps)))
        if not touch.any():
            continue
        df = pd.DataFrame({"highway": g.highway[touch], "name": g.name[touch], "osm_id": g.osm_id[touch],
                           "wet_m": wet_m[touch], "geometry": g.seg[touch]})
        df["rank"] = df["highway"].map(ROAD_RANK).fillna(1)
        n_ways = df["osm_id"].nunique()
        good_near = near[dry_ok[near]]
        for osm_id, grp in df.groupby("osm_id"):
            geom = shapely.union_all(grp.geometry.values)
            # Does this one way cut the settlement off by itself? Close only its flooded edges.
            alone_ok, _ = _reach_exit(g, ~(wet & (g.osm_id == osm_id)))
            rows.append({"place": p["name"].iloc[i] or f"osm node {p['osm_id'].iloc[i]}",
                         "crossings_for_place": int(n_ways),
                         "alone_cuts_off": bool(not alone_ok[good_near].any()),
                         "place_osm_id": int(p["osm_id"].iloc[i]), "osm_id": int(osm_id),
                         "highway": grp["highway"].iloc[0], "road_name": grp["name"].iloc[0],
                         "rank": float(grp["rank"].iloc[0]), "flooded_m": round(float(grp["wet_m"].sum()), 1),
                         "geometry": geom.interpolate(0.5, normalized=True)})
    crossings = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_ANALYSIS) if rows else \
        gpd.GeoDataFrame(columns=["place", "crossings_for_place", "alone_cuts_off", "place_osm_id", "osm_id", "highway", "road_name", "rank", "flooded_m", "geometry"],
                         geometry="geometry", crs=CRS_ANALYSIS)

    summary = {
        "graph_nodes": int(g.n), "graph_edges": int(len(g.u)), "boundary_exits": int(g.exits.sum()),
        "flooded_edges": int(wet.sum()), "min_crossing_m": MIN_CROSS_M, "robust_crossing_m": ROBUST_CROSS_M,
        "nodes_reaching_exit_dry_pct": round(100 * float(dry_ok.mean()), 1),
        "places_total": int(len(p)), "places_inside": int(inside.sum()),
        "places_assessed": int((p["status"] != "not_assessed").sum()),
        "places_not_assessed_inside": int(((p["status"] == "not_assessed") & inside).sum()),
        "places_potentially_isolated": int((p["status"] == "potentially_isolated").sum()),
        "places_isolated_robust": int(p["robust_to_assumptions"].sum()),
        "isolating_crossings": int(len(crossings)),
        "crossings_alone_cutting_off": int(crossings["alone_cuts_off"].sum()) if len(crossings) else 0,
    }
    return p.to_crs(4326), crossings, summary
