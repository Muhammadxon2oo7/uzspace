"""Raster mask -> polygons (EPSG:32642), keeping area identical to the raster."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
from rasterio.features import shapes
from shapely import make_valid
from shapely.geometry import shape

from .config import CRS_ANALYSIS, HA_PER_PIXEL
from .io import Pack


def mask_to_polygons(pack: Pack, mask: np.ndarray, confidence: np.ndarray | None = None) -> gpd.GeoDataFrame:
    """One polygon per connected patch (8-connectivity), with id, area and confidence share."""
    geoms, values = [], []
    for geom, val in shapes(mask.astype("uint8"), mask=mask, transform=pack.transform, connectivity=8):
        g = shape(geom)
        # 8-connected patches can touch themselves at a pixel corner (ring self-intersection).
        # make_valid keeps the area and gives GIS tools a valid (multi)polygon.
        geoms.append(g if g.is_valid else make_valid(g))
        values.append(val)
    gdf = gpd.GeoDataFrame({"geometry": geoms}, crs=CRS_ANALYSIS)
    gdf["area_ha"] = (gdf.area / 10_000).round(3)
    gdf = gdf.sort_values("area_ha", ascending=False).reset_index(drop=True)
    gdf.insert(0, "patch_id", [f"FP-{i + 1:05d}" for i in range(len(gdf))])
    return gdf


def check_area(gdf: gpd.GeoDataFrame, mask: np.ndarray) -> dict:
    raster_ha = float(mask.sum()) * HA_PER_PIXEL
    vector_ha = float(gdf.area.sum()) / 10_000
    return {
        "raster_ha": round(raster_ha, 2),
        "vector_ha": round(vector_ha, 2),
        "diff_pct": round(100 * abs(vector_ha - raster_ha) / max(raster_ha, 1e-9), 4),
        "patches": len(gdf),
    }
