"""Export web-ready layers for the dashboard (see FRONTEND_CONTRACT.md).

Rasters are warped to Web Mercator (EPSG:3857) and saved as RGBA PNGs, so a MapLibre/
Leaflet image overlay with the four lon/lat corners from meta.json lines up exactly.
Vectors are written as GeoJSON in EPSG:4326 (RFC 7946). Nothing here is recomputed —
everything comes from the same pipeline objects that produced outputs/.
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds

from .config import CRS_ANALYSIS, CRS_LATLON, EVENT, HA_PER_PIXEL, PARAMS
from .flood import CONF_HIGH, CONF_MEDIUM, CONF_UNCERTAIN

WEB_CRS = "EPSG:3857"
WEB_RES_M = 20.0  # display resolution in Web Mercator metres (~15 m on the ground at 40° N)

COLORS = {
    "flood": (30, 136, 229),
    "permanent_water": (13, 42, 99),
    "reservoir_rise": (255, 152, 0),
    "cropland_exposed": (255, 214, 0),
    "rise_vegetation": (216, 27, 96),
    "rise_built_up": (123, 31, 162),
    "optical_water": (0, 172, 193),
    "optical_cloud": (158, 158, 158),
    "coherence_built_up": (255, 87, 34),
    CONF_HIGH: (0, 200, 83),
    CONF_MEDIUM: (255, 193, 7),
    CONF_UNCERTAIN: (229, 57, 53),
}


class _Warper:
    def __init__(self, pack):
        self.src_transform = pack.transform
        self.src_shape = pack.shape
        h, w = pack.shape
        left, bottom, right, top = array_bounds(h, w, pack.transform)
        self.dst_transform, self.width, self.height = calculate_default_transform(
            CRS_ANALYSIS, WEB_CRS, w, h, left, bottom, right, top, resolution=WEB_RES_M)
        wb = array_bounds(self.height, self.width, self.dst_transform)
        west, south, east, north = transform_bounds(WEB_CRS, CRS_LATLON, *wb)
        # MapLibre image source order: top-left, top-right, bottom-right, bottom-left.
        self.corners = [[west, north], [east, north], [east, south], [west, south]]
        self.bounds = [west, south, east, north]

    def warp(self, arr: np.ndarray, categorical: bool, nodata=np.nan) -> np.ndarray:
        dtype = "float32" if not categorical else "uint8"
        dst = np.full((self.height, self.width), nodata if not categorical else 0, dtype=dtype)
        reproject(arr.astype(dtype), dst, src_transform=self.src_transform, src_crs=CRS_ANALYSIS,
                  dst_transform=self.dst_transform, dst_crs=WEB_CRS,
                  resampling=Resampling.nearest if categorical else Resampling.bilinear,
                  src_nodata=None if categorical else np.nan, dst_nodata=None if categorical else np.nan)
        return dst


def _write_png(path: Path, rgba: np.ndarray) -> None:
    h, w, _ = rgba.shape
    with rasterio.open(path, "w", driver="PNG", width=w, height=h, count=4, dtype="uint8") as dst:
        for i in range(4):
            dst.write(rgba[:, :, i], i + 1)
    aux = path.with_suffix(path.suffix + ".aux.xml")
    aux.unlink(missing_ok=True)


def _gray(db: np.ndarray, lo: float, hi: float, alpha: np.ndarray) -> np.ndarray:
    v = np.clip((np.nan_to_num(db, nan=lo) - lo) / (hi - lo), 0, 1)
    g = (v * 255).astype("uint8")
    return np.dstack([g, g, g, np.where(alpha & ~np.isnan(db), 255, 0).astype("uint8")])


def _diverging(d: np.ndarray, lim: float, alpha: np.ndarray) -> np.ndarray:
    """Blue = decrease (possible new water), red = increase."""
    x = np.clip(np.nan_to_num(d) / lim, -1, 1)
    x = np.round(x * 16) / 16  # 33 colour steps: visually identical, ~5x smaller PNG
    r = np.where(x > 0, 255, (255 * (1 + x))).astype("uint8")
    b = np.where(x < 0, 255, (255 * (1 - x))).astype("uint8")
    g = (255 * (1 - np.abs(x))).astype("uint8")
    a = np.where(alpha & ~np.isnan(d), (60 + 195 * np.abs(x)).astype("uint8"), 0).astype("uint8")
    return np.dstack([r, g, b, a])


def _solid(mask: np.ndarray, color: tuple, a: int = 200) -> np.ndarray:
    out = np.zeros(mask.shape + (4,), np.uint8)
    out[mask] = (*color, a)
    return out


def _gj(gdf: gpd.GeoDataFrame, path: Path, simplify_m: float | None = None, precision: int = 6) -> None:
    g = gdf.copy()
    if simplify_m and g.crs and g.crs.to_epsg() == 32642:
        g["geometry"] = g.geometry.simplify(simplify_m, preserve_topology=True)
    g = g.to_crs(CRS_LATLON)
    path.unlink(missing_ok=True)
    g.to_file(path, driver="GeoJSON", COORDINATE_PRECISION=precision)


def _records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records"))


def export(web_dir: Path, pack, f, flood, flood_polys, exposed_roads, by_class, val_table, priority, info: dict,
           settlements=None, crossings=None, timeline=None, optical=None, rise_ctx=None,
           coherence_ctx=None, districts=None) -> None:
    web_dir = Path(web_dir)
    (web_dir / "layers").mkdir(parents=True, exist_ok=True)
    W = _Warper(pack)
    aoi = W.warp(pack.aoi_mask.astype("uint8"), True).astype(bool)
    full = np.ones((W.height, W.width), bool)

    pre_vv, post_vv = W.warp(f.pre_vv, False), W.warp(f.post_vv, False)
    dvv = post_vv - pre_vv
    pw = W.warp(pack.permanent_water.astype("uint8"), True).astype(bool)
    fm = W.warp(flood.mask.astype("uint8"), True).astype(bool)
    conf = W.warp(flood.confidence, True)
    with np.errstate(invalid="ignore"):
        rise = W.warp(((f.dvv > PARAMS.reservoir_rise_db) & pack.permanent_water & pack.aoi_mask).astype("uint8"), True).astype(bool)
    crop = W.warp((flood.mask & pack.cropland).astype("uint8"), True).astype(bool)

    conf_rgba = np.zeros(conf.shape + (4,), np.uint8)
    for code in (CONF_HIGH, CONF_MEDIUM, CONF_UNCERTAIN):
        conf_rgba[conf == code] = (*COLORS[code], 210)

    layers = {
        "sar_pre_vv": (_gray(pre_vv, -25, 0, full), f"Sentinel-1 VV before ({EVENT['pre']['date']}), Lee 5x5, -25..0 dB"),
        "sar_post_vv": (_gray(post_vv, -25, 0, full), f"Sentinel-1 VV after ({EVENT['post']['date']}), Lee 5x5, -25..0 dB"),
        "dvv": (_diverging(dvv, 8, aoi), "Change post - pre VV: blue = drop (water), red = rise; +/-8 dB"),
        "flood": (_solid(fm, COLORS["flood"]), "Likely new flooding (final mask)"),
        "permanent_water": (_solid(pw & aoi, COLORS["permanent_water"], 220), "Permanent water (JRC >= 80 % or WorldCover 80) — excluded"),
        "confidence": (conf_rgba, "Flood confidence: green high (VV+VH), amber medium (VV only), red near threshold"),
        "reservoir_rise": (_solid(rise, COLORS["reservoir_rise"], 230), "Reservoir drawdown: backscatter ROSE > 3 dB inside permanent water — never counted"),
        "cropland_exposed": (_solid(crop, COLORS["cropland_exposed"], 210), "Potentially exposed cropland (WorldCover 2020 class 40)"),
    }
    if timeline is not None:
        for date, mask in timeline[1].items():
            layers[f"timeline_{date.replace('-', '')}"] = (
                _solid(W.warp(mask.astype("uint8"), True).astype(bool), COLORS["flood"]),
                f"Context: water by the same rule on {date} (Earth Engine S1 GRD, not official)")
    if optical is not None:
        for key, m in optical[1].items():
            mm = W.warp(m, True)
            rgba = _solid((mm == 1) & aoi, COLORS["optical_water"])
            rgba[(mm == 255) & aoi] = (*COLORS["optical_cloud"], 90)
            layers[f"optical_{key}"] = (rgba, f"Context: optical new water ({key}); grey = cloud / no data")
    if rise_ctx is not None:
        for cls in ("vegetation", "built_up"):
            layers[f"rise_{cls}"] = (
                _solid(W.warp(rise_ctx[0][cls].astype("uint8"), True).astype(bool), COLORS[f"rise_{cls}"], 230),
                f"Context: strong backscatter rise (> {rise_ctx[1]['rise_db']:.0f} dB) within {rise_ctx[1]['near_m']:.0f} m "
                f"of the flood, {cls.replace('_', '-')} — possible water the drop rule cannot see; never counted")
    if coherence_ctx is not None:
        layers["coherence_built_up"] = (
            _solid(W.warp(coherence_ctx[0].astype("uint8"), True).astype(bool), COLORS["coherence_built_up"], 235),
            "Context: built-up land whose radar coherence collapsed between the breach and 5 May "
            "(Sentinel-1 SLC, NASA HyP3) — possible water between buildings; never counted")
    for name, (rgba, _) in layers.items():
        _write_png(web_dir / "layers" / f"{name}.png", rgba)

    # ---- vectors -----------------------------------------------------------------
    _gj(pack.aoi[["geometry"]], web_dir / "aoi.geojson")
    _gj(flood_polys, web_dir / "flood.geojson", simplify_m=5)
    roads = exposed_roads.copy()
    roads["exposed_km"] = roads["exposed_km"].round(3)
    _gj(roads[["osm_id", "highway", "is_drivable", "name", "exposed_km", "geometry"]], web_dir / "roads_exposed.geojson")
    allr = pack.roads[["osm_id", "highway", "is_drivable", "name", "geometry"]]
    _gj(allr, web_dir / "roads_all.geojson", simplify_m=2)
    vectors = ["aoi", "flood", "roads_exposed", "roads_all", "priority", "validation"]
    if settlements is not None:
        _gj(settlements[["osm_id", "name", "place", "status", "isolation_confidence", "robust_to_assumptions", "reason",
                         *(["residents_within_1km"] if "residents_within_1km" in settlements else []),
                         "geometry"]],
            web_dir / "settlements.geojson")
        _gj(crossings[["place", "osm_id", "highway", "road_name", "flooded_m", "isolation_confidence", "alone_cuts_off",
                       "crossings_for_place", "geometry"]],
            web_dir / "isolating_crossings.geojson")
        vectors += ["settlements", "isolating_crossings"]
    if districts is not None:
        dpath = Path(__file__).resolve().parents[1] / "data" / "districts_uzb_adm2.geojson"
        dg = gpd.read_file(dpath).to_crs(pack.aoi.crs).clip(pack.aoi.union_all())
        dg = dg[~dg.geometry.is_empty].rename(columns={"district": "district_source_name"})
        dg = dg.merge(districts[0], on="district_source_name", how="left")
        _gj(dg[["district", "flood_ha", "cropland_ha", "roads_drivable_km", "geometry"]], web_dir / "districts.geojson",
            simplify_m=20)
        vectors += ["districts"]
    (web_dir / "priority.geojson").unlink(missing_ok=True)
    priority.to_file(web_dir / "priority.geojson", driver="GeoJSON")
    vt = val_table.copy()
    _gj(gpd.GeoDataFrame(vt, geometry=gpd.points_from_xy(vt.lon, vt.lat), crs=CRS_LATLON).to_crs(CRS_ANALYSIS),
        web_dir / "validation.geojson")

    # ---- JSON documents ---------------------------------------------------------------
    s = info["summary"]
    meta = {
        "title": "Toshqin — Sardoba flood impact",
        "event": EVENT,
        "crs_analysis": CRS_ANALYSIS,
        "bounds": W.bounds,
        "center": [(W.bounds[0] + W.bounds[2]) / 2, (W.bounds[1] + W.bounds[3]) / 2],
        "image_corners": W.corners,
        "layers": [{"id": k, "url": f"layers/{k}.png", "description": d} for k, (_, d) in layers.items()],
        "vectors": {k: f"{k}.geojson" for k in vectors},
        "params": PARAMS.to_dict(),
        "generated_by": "run_pack.py --web",
    }
    summary = {
        "flood_ha": s["likely_newly_flooded_area"],
        "cropland_ha": s["potentially_exposed_cropland"],
        "drivable_roads_km": s["potentially_exposed_drivable_roads"],
        "all_roads_km": s["potentially_exposed_all_roads"],
        "roads_label": "indicative",
        "flood_range_ha": info["extra"]["flood_area_range_post_vv_pm1db_ha"],
        "builtup_in_flood_ha": info["extra"]["builtup_in_flood_ha"],
        "aoi_ha": info["extra"]["aoi_ha"],
        "sample_check": {
            "Correctly detected flooding": s["diag_correctly_detected_flooding"],
            "False positives": s["diag_false_positives"],
            "Missed flooding": s["diag_missed_flooding"],
            "Correctly non-flooded": s["diag_correctly_non_flooded"],
            "Uncertain cases": s["diag_uncertain_cases"],
            "note": "36-point sample check — describes the sample only, not area-wide accuracy",
        },
        "diagnostics": {k: info["extra"][k] for k in (
            "rise_in_permanent_water_ha", "undirected_rule_total_ha", "vh_agreement_pct",
            "flood_high_ha", "flood_medium_ha", "flood_uncertain_ha") if k in info["extra"]},
        "roads_osm_20200501": ({"drivable_km": info["extra"]["osm_20200501_drivable_km"],
                                "all_km": info["extra"]["osm_20200501_all_km"],
                                "network_km": info["extra"]["osm_20200501_network_km"],
                                "pack_network_km": info["extra"]["osm_pack_network_km"],
                                "note": "Same flood footprint over OpenStreetMap as it was on 2020-05-01 "
                                        "(Overpass attic query). Official totals use the pack roads."}
                               if "osm_20200501_all_km" in info["extra"] else None),
        "timeline": (_records(timeline[0]) if timeline is not None else None),
        "optical": (_records(optical[0]) if optical is not None else None),
        "coherence": ({**coherence_ctx[1], "note": "Built-up land that was stable (coherence >= 0.5, 11-23 April) "
                       "and lost it (< 0.3, 23 April - 5 May): possible water between buildings, including water "
                       "that drained before 5 May. Candidates only, never added to any total."}
                      if coherence_ctx is not None else None),
        "rise_candidates": ({**rise_ctx[1], "note": "Possible water under crops or between buildings (double bounce): "
                             "the radar brightens instead of darkening. Candidates only, never added to any total; "
                             "background_share_pct is the share that crop growth alone would explain."}
                            if rise_ctx is not None else None),
        "settlement_access": ({
            "assessed": info["extra"]["network_places_assessed"],
            "potentially_isolated": info["extra"]["network_places_potentially_isolated"],
            "names": sorted(settlements.loc[settlements["status"] == "potentially_isolated", "name"]),
            "robust_names": sorted(settlements.loc[settlements["robust_to_assumptions"], "name"]),
            "note": "Every mapped drivable route out of the pilot area crosses the flood footprint (>= 20 m of road "
                    "inside it). Indicative: OSM roads post-date 2020; says nothing about actual passability.",
        } if settlements is not None else None),
        "districts": (_records(districts[0].drop(columns=["district_source_name"])) if districts is not None else None),
        "districts_context": ({k: v for k, v in districts[1].items() if k not in ("_pop", "population")}
                              | {"note": "Split of the official figures by district (tuman). Boundaries are simplified "
                                         "humanitarian reference lines, so the split near a boundary is approximate; "
                                         "the rows add up to the official totals."}
                              if districts is not None else None),
        "population": (districts[1]["population"] if districts is not None else None),
        "interpretation": "Assets inside the mapped flood footprint are potentially exposed. This does not "
                          "establish confirmed damage, road closure, or the presence of people.",
    }
    rbc = by_class.copy()
    rbc["is_drivable"] = rbc["is_drivable"].astype(bool)
    snap = web_dir.parent / "road_exposure_osm_20200501.csv"
    if snap.exists():
        rbc = rbc.merge(pd.read_csv(snap)[["highway", "exposed_km_osm_20200501"]], on="highway", how="left")

    out_dir = web_dir.parent
    def _csv(name):
        p = out_dir / name
        return _records(pd.read_csv(p)) if p.exists() else []

    method = {
        "rule": "dVV = post_VV - pre_VV (Lee 5x5, dB);  flood = dVV < -3 dB AND post_VV < -15 dB;  "
                "exclude permanent water; keep patches >= 0.5 ha",
        "why_directional": "Open water reflects radar away, so new water is a backscatter DROP. The breached reservoir "
                           "drained; its exposed margins show a RISE. Counting only decreases and masking permanent water "
                           "keeps reservoir drawdown out of the flood total.",
        "params": PARAMS.to_dict(),
        "honesty": "Ten development points cannot discriminate between neighbouring threshold settings (6 of 9 cells "
                   "score 8/9). The final choice rests on physical reasoning and conservatism; the full area range is "
                   "reported. The 36 validation points were never used to choose parameters.",
        "sensitivity": {k: _csv(f"sensitivity_{k}.csv") for k in ("thresholds", "filter", "mmu")},
        "baselines": _csv("baseline_comparison.csv"),
        "independence": info["independence"],
    }
    ctx_path = Path(__file__).resolve().parents[1] / "data" / "event_context.json"
    ctx = json.loads(ctx_path.read_text()) if ctx_path.exists() else None
    extra_rows = []
    if ctx:
        r = {w["window"]: w["mean_mm"] for w in ctx["rainfall_imerg_v07"]}
        between = round(r.get("pre image -> breach", 0) + r.get("breach -> post image", 0), 1)
        extra_rows = [
            {"layer": "Sentinel-1 availability", "date": "2020-03-15 .. 2020-06-15",
             "id": f"{len(ctx['sentinel1_acquisitions'])} IW passes (GEE catalogue)",
             "matches_event": f"first pass after the breach: {ctx['first_acquisition_after_breach']} UTC",
             "gaps": "no image 1-4 May: peak extent was not observable by Sentinel-1"},
            {"layer": "Rainfall (context)", "date": "NASA GPM IMERG V07",
             "id": "pilot-boundary mean",
             "matches_event": f"{between} mm between the two images; {r.get('week before the pre image', 0)} mm the week before",
             "gaps": "wet soil can darken radar without standing water - a false-positive risk"},
        ]
    data_context = {
        "rows": [
            {"layer": "Sentinel-1 pre", "date": EVENT["pre"]["acquired_utc"], "id": EVENT["pre"]["scene_id"],
             "matches_event": "yes (8 days before)", "gaps": "NoData 0 %"},
            {"layer": "Sentinel-1 post", "date": EVENT["post"]["acquired_utc"], "id": EVENT["post"]["scene_id"],
             "matches_event": "4 days after breach — not peak extent", "gaps": "NoData 0 %"},
            {"layer": "Permanent water", "date": "JRC GSW 2020 + ESA WorldCover 2020", "id": "permanent_water_mask.tif",
             "matches_event": "yes", "gaps": "JRC alone misses the recently filled Sardoba reservoir; WorldCover added"},
            {"layer": "Cropland", "date": "ESA WorldCover 2020 v100", "id": "cropland_mask_2020.tif",
             "matches_event": "yes (same year)", "gaps": "10 m classification errors possible"},
            {"layer": "Roads", "date": "OpenStreetMap (current)", "id": "osm_roads.gpkg",
             "matches_event": "no — post-dates May 2020, totals INDICATIVE",
             "gaps": "network doubled since 2020 (419 km on 2020-05-01 vs 833 km in the pack); "
                     "date-matched totals reported alongside"},
            {"layer": "Validation reference", "date": "Sentinel-2 L2A 2020-04-19 / 2020-05-04", "id": "validation_points.csv",
             "matches_event": "1 day before the SAR pass", "gaps": "post scene 88.7 % clear in AOI; labels not expert-verified"},
            *extra_rows,
            *([{"layer": "Sentinel-1 coherence (context)", "date": "SLC pairs 11-23 Apr and 23 Apr - 5 May 2020",
                "id": "NASA ASF HyP3 INSAR_GAMMA, 40 m",
                "matches_event": "the co-event pair spans the breach and the 2 May peak",
                "gaps": f"{coherence_ctx[1]['valid_pct_of_aoi']:.0f}% of the area valid; 40 m pixels; "
                        "crops decorrelate anyway, so only built-up land is mapped"}] if coherence_ctx is not None else []),
            *([{"layer": "District boundaries", "date": "OCHA ROCCA 2020 (geoBoundaries gbOpen UZB ADM2)",
                "id": "data/districts_uzb_adm2.geojson",
                "matches_event": "yes (2020 edition)",
                "gaps": "simplified humanitarian lines: the split near a boundary is approximate, totals are exact"},
               {"layer": "Population (context)", "date": "GHS-POP R2023A, epoch 2020, 100 m",
                "id": "JRC/GHSL/P2023A/GHS_POP/2020 (GEE)",
                "matches_event": "yes (2020 epoch)",
                "gaps": "modelled residential population, not people present on 5 May; "
                        "reported as a range (weighted lower estimate, touching upper bound)"}]
              if districts is not None and districts[1]["population"] else []),
            *([{"layer": "Optical water (context)", "date": "MODIS 2-4 May 2020; Landsat 7/8 7-8 May 2020",
                "id": "MOD09GQ/GA 061, Landsat C2 L2 (GEE)",
                "matches_event": "MODIS is the only image between the breach and the radar pass",
                "gaps": "clouds: " + ", ".join(f"{r.date} {r.clear_pct_of_aoi:.0f}% clear"
                                               for r in optical[0].itertuples())
                        + "; MODIS pixels are 250 m"}] if optical is not None else []),
        ],
        "independence": info["independence"],
        "event_context": ctx,
        "attribution": [
            "Contains modified Copernicus Sentinel data [2020]",
            "ESA WorldCover 2020 (CC BY 4.0)",
            "EC JRC / Google Global Surface Water",
            "© OpenStreetMap contributors (ODbL)",
            *(["District boundaries: OCHA ROCCA 2020 via geoBoundaries (CC BY 3.0 IGO)",
               "GHS-POP R2023A, European Commission JRC (CC BY 4.0)"] if districts is not None else []),
        ],
    }
    official_path = Path(__file__).resolve().parents[1] / "data" / "reference" / "official_2020.json"
    if official_path.exists():
        official = json.loads(official_path.read_text())
        official["toshqin_for_comparison"] = {"flood_ha": summary["flood_ha"], "cropland_ha": summary["cropland_ha"],
                                              "all_roads_km": summary["all_roads_km"],
                                              "scope": "open water on 5 May 2020, pilot boundary only"}
        (web_dir / "official_2020.json").write_text(json.dumps(official, indent=2, ensure_ascii=False))
    for name, obj in {"meta": meta, "summary": summary, "roads_by_class": _records(rbc),
                      "method": method, "data_context": data_context}.items():
        (web_dir / f"{name}.json").write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=str))
