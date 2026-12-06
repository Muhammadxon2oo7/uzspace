import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio.transform import from_origin
from shapely.geometry import Point

from hydro import districts


def test_road_groups_cover_the_brief_classes():
    assert districts.road_group("trunk") == "main"
    assert districts.road_group("tertiary") == "main"
    assert districts.road_group("unclassified") == "local"
    assert districts.road_group("residential") == "local"
    assert districts.road_group("track") == "track"
    assert districts.road_group("service") == "other"


def test_settlement_residents_sums_cells_and_refuses_the_grid_edge():
    pop = np.ones((50, 50))  # 5 x 5 km of 100 m cells, 1 resident each
    ctx = {"grid": (pop, from_origin(400000, 4500000, 100, 100))}
    pts = gpd.GeoDataFrame(geometry=[Point(402500, 4497500), Point(400200, 4499800)], crs=32642)
    out = districts.settlement_residents(pts, ctx, radius_m=1000)
    # cells whose centre is within 1 km: about pi * 10^2
    assert 300 <= out.iloc[0] <= 330
    assert pd.isna(out.iloc[1])
