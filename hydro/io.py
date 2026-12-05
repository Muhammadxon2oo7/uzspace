"""Load the official data pack and check that every raster shares one grid."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize

from .config import CRS_ANALYSIS, SAR_NODATA, PackPaths


@dataclass
class Pack:
    """All inputs on the common 10 m EPSG:32642 grid."""

    paths: PackPaths
    profile: dict  # rasterio profile of the reference grid
    transform: rasterio.Affine
    shape: tuple[int, int]
    pre_vv: np.ndarray  # dB, NaN where NoData
    pre_vh: np.ndarray
    post_vv: np.ndarray
    post_vh: np.ndarray
    permanent_water: np.ndarray  # bool
    jrc: np.ndarray  # uint8 0-100, 255 = NoData
    worldcover: np.ndarray  # uint8 ESA classes, 0 = NoData
    cropland: np.ndarray  # bool
    aoi_mask: np.ndarray  # bool, pixel centre inside the pilot boundary
    aoi: gpd.GeoDataFrame
    roads: gpd.GeoDataFrame
    dev_points: gpd.GeoDataFrame
    val_points: gpd.GeoDataFrame

    @property
    def sar_valid(self) -> np.ndarray:
        return ~(
            np.isnan(self.pre_vv)
            | np.isnan(self.post_vv)
            | np.isnan(self.pre_vh)
            | np.isnan(self.post_vh)
        )


def _read(path: Path) -> tuple[np.ndarray, dict]:
    with rasterio.open(path) as src:
        return src.read(1), src.profile.copy()


def _read_sar(path: Path) -> tuple[np.ndarray, dict]:
    arr, prof = _read(path)
    arr = arr.astype("float32")
    arr[arr == SAR_NODATA] = np.nan
    return arr, prof


def _same_grid(a: dict, b: dict, name: str) -> None:
    if (a["width"], a["height"]) != (b["width"], b["height"]) or a["transform"] != b["transform"]:
        raise ValueError(f"{name} is not on the reference grid")
    if str(b["crs"]) != str(a["crs"]):
        raise ValueError(f"{name} CRS {b['crs']} != {a['crs']}")


def load_pack(root: str | Path) -> Pack:
    paths = PackPaths(Path(root))
    missing = paths.missing()
    if missing:
        raise FileNotFoundError("Data pack incomplete, missing:\n  " + "\n  ".join(missing))

    pre_vv, ref = _read_sar(paths.pre_vv)
    if str(ref["crs"]) != CRS_ANALYSIS:
        raise ValueError(f"Expected {CRS_ANALYSIS}, got {ref['crs']}")

    layers = {}
    for name in ("pre_vh", "post_vv", "post_vh"):
        layers[name], prof = _read_sar(getattr(paths, name))
        _same_grid(ref, prof, name)
    for name in ("permanent_water", "jrc", "worldcover", "cropland"):
        layers[name], prof = _read(getattr(paths, name))
        _same_grid(ref, prof, name)

    aoi = gpd.read_file(paths.aoi).to_crs(CRS_ANALYSIS)
    shape = (ref["height"], ref["width"])
    aoi_mask = rasterize(
        aoi.geometry, out_shape=shape, transform=ref["transform"], fill=0, default_value=1, dtype="uint8"
    ).astype(bool)

    roads = gpd.read_file(paths.roads).to_crs(CRS_ANALYSIS)
    dev = gpd.read_file(paths.dev_points).to_crs(CRS_ANALYSIS)
    val_df = pd.read_csv(paths.val_points)
    val = gpd.GeoDataFrame(
        val_df, geometry=gpd.points_from_xy(val_df["lon"], val_df["lat"]), crs="EPSG:4326"
    ).to_crs(CRS_ANALYSIS)

    return Pack(
        paths=paths,
        profile=ref,
        transform=ref["transform"],
        shape=shape,
        pre_vv=pre_vv,
        pre_vh=layers["pre_vh"],
        post_vv=layers["post_vv"],
        post_vh=layers["post_vh"],
        permanent_water=layers["permanent_water"] == 1,
        jrc=layers["jrc"],
        worldcover=layers["worldcover"],
        cropland=layers["cropland"] == 1,
        aoi_mask=aoi_mask,
        aoi=aoi,
        roads=roads,
        dev_points=dev,
        val_points=val,
    )


def point_rowcol(pack: Pack, gdf: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Nearest-pixel (row, col) for each point; points are in EPSG:32642."""
    inv = ~pack.transform
    cols, rows = inv * (gdf.geometry.x.to_numpy(), gdf.geometry.y.to_numpy())
    return np.floor(rows).astype(int), np.floor(cols).astype(int)


def describe(pack: Pack) -> dict:
    """Short provenance summary used in logs and the Data Context panel."""
    h, w = pack.shape
    return {
        "grid": f"{w} x {h} px, 10 m, {CRS_ANALYSIS}",
        "aoi_ha": round(float(pack.aoi.area.sum()) / 10_000, 1),
        "aoi_pixels": int(pack.aoi_mask.sum()),
        "sar_nodata_pct_in_aoi": round(100 * float((~pack.sar_valid & pack.aoi_mask).sum()) / pack.aoi_mask.sum(), 3),
        "permanent_water_ha_in_aoi": round(float((pack.permanent_water & pack.aoi_mask).sum()) * 0.01, 1),
        "cropland_ha_in_aoi": round(float((pack.cropland & pack.aoi_mask).sum()) * 0.01, 1),
        "roads_km": round(float(pack.roads.length.sum()) / 1000, 2),
        "roads_drivable_km": round(float(pack.roads[pack.roads["is_drivable"]].length.sum()) / 1000, 2),
        "dev_points": len(pack.dev_points),
        "val_points": len(pack.val_points),
    }
