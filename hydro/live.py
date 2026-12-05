"""In-memory engine for live "what-if" queries from the dashboard.

Loads the pack once, caches Lee-filtered bands per window size, and answers:

  point(lat, lon)           full evidence for one pixel (why is it / isn't it flooded?)
  aoi(geojson)              the four numbers for any user-drawn polygon (frozen mask)
  run(params)               re-run the rule with other thresholds -> numbers + PNG overlay

Live results are labelled "what-if" and never overwrite the frozen outputs/.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import replace
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from shapely import make_valid
from shapely.geometry import shape

from . import exposure
from .config import CRS_ANALYSIS, HA_PER_PIXEL, PARAMS
from .flood import CONF_NAMES, detect_flood, filter_pack
from .io import load_pack
from .validate import WORLDCOVER_NAMES, score_dev
from .vectorize import mask_to_polygons

LIMITS = {"dvv_drop_db": (-8.0, -0.5), "post_vv_water_db": (-25.0, -8.0), "mmu_px": (0, 1000), "lee_size": (1, 9)}


class LiveEngine:
    def __init__(self, pack_dir: str | Path, cache_dir: str | Path):
        self.pack = load_pack(pack_dir)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._filtered = {PARAMS.lee_size: filter_pack(self.pack)}
        self.frozen = detect_flood(self.pack, self._filtered[PARAMS.lee_size])
        self.frozen_polys = mask_to_polygons(self.pack, self.frozen.mask)
        self.frozen_roads = exposure.clip_roads(self.pack.roads, self.frozen_polys)
        self._to_utm = Transformer.from_crs("EPSG:4326", CRS_ANALYSIS, always_xy=True)
        self._lock = threading.Lock()
        self._warper = None
        threading.Thread(target=self._prewarm, daemon=True).start()

    def _prewarm(self):
        """Filter the other window sizes in the background so the first what-if is fast."""
        from .webexport import _Warper
        with self._lock:
            if self._warper is None:
                self._warper = _Warper(self.pack)
        for size in (3, 7):
            with self._lock:
                self._filtered_for(size)

    # -- helpers -------------------------------------------------------------------
    def _filtered_for(self, size: int):
        if size not in self._filtered:
            self._filtered[size] = filter_pack(self.pack, size=size)
        return self._filtered[size]

    def _rc(self, lat: float, lon: float) -> tuple[int, int] | None:
        x, y = self._to_utm.transform(lon, lat)
        c, r = ~self.pack.transform * (x, y)
        r, c = int(np.floor(r)), int(np.floor(c))
        h, w = self.pack.shape
        return (r, c) if 0 <= r < h and 0 <= c < w else None

    # -- queries -------------------------------------------------------------------
    def point(self, lat: float, lon: float) -> dict:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("lat/lon out of range")
        rc = self._rc(lat, lon)
        if rc is None:  # a click outside the scene is a normal user action, not an error
            return {
                "lat": lat, "lon": lon, "row": None, "col": None,
                **{k: None for k in ("pre_vv_db", "post_vv_db", "dvv_db", "pre_vh_db", "post_vh_db", "dvh_db",
                                     "worldcover", "confidence")},
                "cropland": False, "flooded": False,
                "checks": {"inside_pilot_boundary": False, "not_permanent_water": None, "dvv_below_threshold": None,
                           "post_vv_below_threshold": None, "rule_passed_before_mmu": None},
                "verdict": "Outside the pilot area and the image — not analysed.", "verdict_code": "outside_aoi",
                "thresholds": {"dvv_drop_db": PARAMS.dvv_drop_db, "post_vv_water_db": PARAMS.post_vv_water_db},
            }
        r, c = rc
        p, f, fl = self.pack, self._filtered[PARAMS.lee_size], self.frozen
        v = lambda a: None if np.isnan(a[r, c]) else round(float(a[r, c]), 2)  # noqa: E731
        dvv, post = v(f.dvv), v(f.post_vv)
        checks = {
            "inside_pilot_boundary": bool(p.aoi_mask[r, c]),
            "not_permanent_water": not bool(p.permanent_water[r, c]),
            "dvv_below_threshold": dvv is not None and dvv < PARAMS.dvv_drop_db,
            "post_vv_below_threshold": post is not None and post < PARAMS.post_vv_water_db,
            "rule_passed_before_mmu": bool(fl.raw[r, c]),
        }
        flooded = bool(fl.mask[r, c])
        if flooded:
            code, verdict = "strong_drop", "Likely new flooding: strong VV drop to open-water level."
        elif not checks["inside_pilot_boundary"]:
            code, verdict = "outside_aoi", "Outside the pilot boundary — not analysed."
        elif not checks["not_permanent_water"]:
            code, verdict = "permanent_water", "Permanent water — excluded from new-flood totals by design."
        elif checks["rule_passed_before_mmu"]:
            code, verdict = "below_mmu", "Rule passed but the patch is smaller than 0.5 ha (removed as speckle)."
        elif checks["dvv_below_threshold"]:
            code, verdict = "drop_not_dark", \
                "Backscatter dropped, but the post-event surface is not dark enough for open water."
        elif dvv is not None and dvv > 1:
            code, verdict = "backscatter_rise", ("Backscatter rose — not open water (could be flooded vegetation, "
                                                 "crop growth or drained reservoir margin).")
        else:
            code, verdict = "not_flooded", "No water signature."
        return {
            "lat": lat, "lon": lon, "row": r, "col": c,
            "pre_vv_db": v(f.pre_vv), "post_vv_db": post, "dvv_db": dvv,
            "pre_vh_db": v(f.pre_vh), "post_vh_db": v(f.post_vh), "dvh_db": v(f.dvh),
            "worldcover": WORLDCOVER_NAMES.get(int(p.worldcover[r, c]), str(int(p.worldcover[r, c]))),
            "cropland": bool(p.cropland[r, c]),
            "flooded": flooded,
            "confidence": CONF_NAMES.get(int(fl.confidence[r, c])),
            "checks": checks,
            "verdict": verdict,
            "verdict_code": code,
            "thresholds": {"dvv_drop_db": PARAMS.dvv_drop_db, "post_vv_water_db": PARAMS.post_vv_water_db},
        }

    def aoi(self, geojson: dict) -> dict:
        if not isinstance(geojson, dict):
            raise ValueError("body must be a GeoJSON Polygon or Feature")
        g = geojson.get("geometry", geojson)
        if not isinstance(g, dict) or g.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValueError("geometry must be a Polygon or MultiPolygon")
        try:
            geom = shape(g)
        except Exception as e:
            raise ValueError(f"invalid polygon: {e}") from None
        repaired = not geom.is_valid
        if repaired:  # e.g. a bow-tie drawn by accident: keep its polygonal parts
            geom = make_valid(geom)
            if geom.geom_type == "GeometryCollection":
                from shapely.ops import unary_union
                geom = unary_union([p for p in geom.geoms if p.geom_type in ("Polygon", "MultiPolygon")])
        if geom.is_empty or geom.area == 0:
            raise ValueError("polygon is empty")
        poly = gpd.GeoSeries([geom], crs="EPSG:4326").to_crs(CRS_ANALYSIS)
        from rasterio.features import rasterize
        m = rasterize(poly, out_shape=self.pack.shape, transform=self.pack.transform, fill=0, default_value=1,
                      dtype="uint8").astype(bool) & self.pack.aoi_mask
        if not m.any():
            raise ValueError("polygon is outside the pilot area (or smaller than one 10 m pixel)")
        flood = self.frozen.mask & m
        roads = gpd.clip(self.frozen_roads, poly) if len(self.frozen_roads) else self.frozen_roads
        by = roads.assign(km=roads.length / 1000).groupby(["highway", "is_drivable"])["km"].sum().round(3) \
            if len(roads) else []
        return {
            "label": "what-if: frozen method, user-drawn area",
            "area_ha_inside_pilot": round(float(m.sum()) * HA_PER_PIXEL, 1),
            "flood_ha": round(float(flood.sum()) * HA_PER_PIXEL, 1),
            "cropland_ha": round(float((flood & self.pack.cropland).sum()) * HA_PER_PIXEL, 1),
            "builtup_ha": round(float((flood & (self.pack.worldcover == 50)).sum()) * HA_PER_PIXEL, 1),
            "drivable_roads_km": round(float(roads[roads["is_drivable"]].length.sum()) / 1000, 2) if len(roads) else 0.0,
            "all_roads_km": round(float(roads.length.sum()) / 1000, 2) if len(roads) else 0.0,
            "roads_by_class": [{"highway": h, "is_drivable": bool(d), "km": float(k)} for (h, d), k in
                               (by.items() if len(roads) else [])],
            "roads_label": "indicative",
            "repaired_geometry": repaired,
        }

    def run(self, params: dict) -> dict:
        kw = {}
        for k, (lo, hi) in LIMITS.items():
            if k in params:
                val = type(getattr(PARAMS, k))(params[k])
                if not lo <= val <= hi:
                    raise ValueError(f"{k} must be in [{lo}, {hi}]")
                kw[k] = val
        if kw.get("lee_size", 1) % 2 == 0:
            raise ValueError("lee_size must be odd")
        p = replace(PARAMS, **kw)
        key = hashlib.sha1(json.dumps(p.to_dict(), sort_keys=True).encode()).hexdigest()[:12]
        cached = self.cache_dir / f"run_{key}.json"
        if cached.exists():
            return json.loads(cached.read_text())
        with self._lock:  # one heavy run at a time; point/aoi queries do not wait for it
            if cached.exists():  # the same params finished while this request was queued
                return json.loads(cached.read_text())
            f = self._filtered_for(p.lee_size)
            res = detect_flood(self.pack, f, p)
            polys = mask_to_polygons(self.pack, res.mask)
            roads = exposure.clip_roads(self.pack.roads, polys)
            tot = exposure.road_totals(exposure.roads_by_class(self.pack.roads, roads))
            ok, n = score_dev(self.pack, res.mask)
            png = self._overlay(res.mask, key)
            out = {
                "label": "what-if run — official results stay frozen in outputs/",
                "params": p.to_dict(),
                "flood_ha": round(res.area_ha, 1),
                "cropland_ha": round(float((res.mask & self.pack.cropland).sum()) * HA_PER_PIXEL, 1),
                "drivable_roads_km": tot["drivable_km"],
                "all_roads_km": tot["all_km"],
                "dev_score": f"{ok}/{n}",
                "frozen": {"flood_ha": round(self.frozen.area_ha, 1)},
                "delta_vs_frozen_ha": round(res.area_ha - self.frozen.area_ha, 1),
                "overlay_url": f"/api/cache/{png.name}",
            }
            tmp = cached.with_suffix(".tmp")
            tmp.write_text(json.dumps(out))
            tmp.replace(cached)  # atomic: a reader never sees a half-written file
        return out

    def _overlay(self, mask: np.ndarray, key: str) -> Path:
        from .webexport import COLORS, _solid, _Warper, _write_png
        if self._warper is None:
            self._warper = _Warper(self.pack)
        m = self._warper.warp(mask.astype("uint8"), True).astype(bool)
        path = self.cache_dir / f"run_{key}.png"
        _write_png(path, _solid(m, COLORS["flood"]))
        return path

    def health(self) -> dict:
        return {"status": "ok", "live": True, "frozen_params": PARAMS.to_dict(),
                "frozen_flood_ha": round(self.frozen.area_ha, 1), "limits": LIMITS,
                "image_corners": (self._warper or _lazy_corners(self)).corners}


def _lazy_corners(engine: LiveEngine):
    from .webexport import _Warper
    engine._warper = _Warper(engine.pack)
    return engine._warper
