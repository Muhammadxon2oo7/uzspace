"""Settlement access on a toy road network (no data pack needed)."""

import geopandas as gpd
from shapely.geometry import LineString, Point, box

from hydro.network import assess

CRS = "EPSG:32642"
AOI = gpd.GeoDataFrame(geometry=[box(0, 0, 10_000, 10_000)], crs=CRS)


def _roads(lines, cls="unclassified"):
    return gpd.GeoDataFrame({"osm_id": range(1, len(lines) + 1), "highway": cls, "is_drivable": True, "name": ""},
                            geometry=lines, crs=CRS)


def _place(x, y):
    return gpd.GeoDataFrame({"osm_id": [99], "name": ["Village"], "place": ["village"]},
                            geometry=[Point(x, y)], crs=CRS).to_crs(4326)


def _flood(*geoms):
    return gpd.GeoDataFrame(geometry=list(geoms), crs=CRS)


VILLAGE = (5_000, 5_000)
EAST = LineString([VILLAGE, (10_000, 5_000)])      # ends on the boundary -> exit
WEST = LineString([VILLAGE, (0, 5_000)])


def test_single_route_through_flood_is_potentially_isolated():
    p, crossings, s = assess(_place(*VILLAGE), _roads([EAST]), AOI, _flood(box(7_000, 4_000, 7_500, 6_000)))
    assert p["status"].iloc[0] == "potentially_isolated"
    assert p["isolation_confidence"].iloc[0] == "high"      # 500 m crossing survives the 50 m rule
    assert len(crossings) == 1 and s["boundary_exits"] == 1


def test_second_dry_route_keeps_the_village_connected():
    p, crossings, _ = assess(_place(*VILLAGE), _roads([EAST, WEST]), AOI, _flood(box(7_000, 4_000, 7_500, 6_000)))
    assert p["status"].iloc[0] == "connected" and len(crossings) == 0


def test_grazing_contact_below_20_m_is_ignored():
    graze = box(7_000, 5_000 - 0.5, 7_010, 5_000 + 0.5)   # 10 m of road inside the footprint
    p, _, _ = assess(_place(*VILLAGE), _roads([EAST]), AOI, _flood(graze))
    assert p["status"].iloc[0] == "connected"


def test_short_crossing_gives_medium_confidence():
    p, _, _ = assess(_place(*VILLAGE), _roads([EAST]), AOI, _flood(box(7_000, 4_000, 7_030, 6_000)))  # 30 m
    assert p["status"].iloc[0] == "potentially_isolated"
    assert p["isolation_confidence"].iloc[0] == "medium"


def test_endpoints_within_1_m_are_snapped():
    a = LineString([VILLAGE, (7_000, 5_000)])
    b = LineString([(7_000.6, 5_000), (10_000, 5_000)])    # 0.6 m digitising gap
    p, _, _ = assess(_place(*VILLAGE), _roads([a, b]), AOI, _flood())
    assert p["status"].iloc[0] == "connected"


def test_unreachable_road_is_not_assessed_rather_than_isolated():
    island = LineString([(4_900, 5_000), (5_100, 5_000)])  # never reaches the boundary, even when dry
    p, _, _ = assess(_place(*VILLAGE), _roads([island]), AOI, _flood())
    assert p["status"].iloc[0] == "not_assessed"


def test_place_outside_boundary_is_not_assessed():
    p, _, _ = assess(_place(12_000, 5_000), _roads([EAST]), AOI, _flood())
    assert p["status"].iloc[0] == "not_assessed"
