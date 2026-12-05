"""Machine-readable twins of the English text must stay in step with it."""

from types import SimpleNamespace

from hydro.config import PARAMS
from hydro.priority import _reason, _reason_parts
from hydro.validate import NOTE_CODES, _explain_coded


def _row(**kw):
    base = dict(isolates="", isolation_confidence="", source="road", road_name="Toshkent-Jizzax road",
                highway="trunk", clipped_m=80.0, near_highway="", near_road_m=0.0,
                flood_share_500m=0.52, builtup_ha_300m=7.3)
    return SimpleNamespace(**{**base, **kw})


def test_reason_parts_match_english_clauses():
    row = _row(isolates="Shodlik, Chinobod", isolation_confidence="medium")
    parts = _reason_parts(row)
    assert [d["code"] for d, _ in parts] == ["every_route_out", "road_in_flood", "share_500m", "builtup_300m"]
    assert parts[0][0]["places"] == ["Shodlik", "Chinobod"]
    assert parts[1][0] == {"code": "road_in_flood", "highway": "trunk", "name": "Toshkent-Jizzax road", "km": 0.08}
    assert _reason(row) == ("on every mapped drivable route out of Shodlik, Chinobod (medium isolation confidence); "
                            "trunk road 'Toshkent-Jizzax road': 0.08 km of this way inside the flood; "
                            "52% of the 500 m surroundings flooded; 7.3 ha built-up within 300 m")


def test_reason_parts_cropland_without_road():
    row = _row(source="cropland", block_ha=412.34, near_highway="", builtup_ha_300m=0.0, flood_share_500m=0.9)
    assert [d["code"] for d, _ in _reason_parts(row)] == ["cropland_block", "share_500m"]


def test_note_codes_cover_every_template():
    p = PARAMS
    cases = [("uncertain", "flooded", -5, -5, -18, 40), ("flooded", "non_flooded", 2, 0, -10, 40),
             ("flooded", "non_flooded", -5, 0, -12, 40), ("flooded", "non_flooded", -1, -5, -12, 40),
             ("flooded", "non_flooded", -1, 0, -12, 40), ("non_flooded", "flooded", -5, -5, -18, 40),
             ("flooded", "flooded", -5, -5, -18, 40), ("flooded", "flooded", -5, 0, -18, 40),
             ("non_flooded", "non_flooded", 0, 0, -8, 40)]
    codes = [_explain_coded(*c, p)[0] for c in cases]
    assert codes == list(NOTE_CODES)
