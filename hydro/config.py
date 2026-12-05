"""Frozen method parameters and data-pack file layout.

Every number that influences the reported results lives here, so the method can be
audited in one place. Thresholds were chosen from physical reasoning and checked on
the 10 development points only (see README, "Parameter selection"); the 36 validation
points were never used to set them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------------------
# Method parameters (FROZEN)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Params:
    # Speckle filter: Lee filter applied to linear-power backscatter.
    lee_size: int = 5  # window in pixels (5 x 10 m = 50 m)
    # Equivalent number of looks of Sentinel-1 IW GRDH (ESA product specification ~4.4).
    enl: float = 4.4

    # Directional change rule: new water = strong backscatter DROP and a dark post image.
    dvv_drop_db: float = -3.0  # post_VV - pre_VV must be below this
    post_vv_water_db: float = -15.0  # post_VV must be below this (open-water level)

    # Confidence: VH channel agrees (also drops) -> "high".
    dvh_drop_db: float = -3.0
    # Pixels within this margin of either VV threshold are flagged "uncertain".
    uncertain_margin_db: float = 0.5

    # Minimum mapping unit: connected flood patches smaller than this are removed.
    mmu_px: int = 50  # 50 px x 100 m^2 = 0.5 ha
    connectivity: int = 8

    # Reservoir drawdown diagnostic: backscatter INCREASE inside permanent water.
    reservoir_rise_db: float = 3.0

    def to_dict(self) -> dict:
        return asdict(self)


PARAMS = Params()

# --------------------------------------------------------------------------------------
# Grid / CRS
# --------------------------------------------------------------------------------------

CRS_ANALYSIS = "EPSG:32642"  # WGS 84 / UTM 42N — all areas and lengths
CRS_LATLON = "EPSG:4326"
PIXEL_AREA_M2 = 100.0  # 10 m x 10 m
HA_PER_PIXEL = PIXEL_AREA_M2 / 10_000.0
SAR_NODATA = -9999.0

# Event metadata (from the data pack README).
EVENT = {
    "name": "Sardoba Dam Breach, Syrdarya Region, Uzbekistan",
    "breach_date": "2020-05-01",
    "pre": {
        "scene_id": "S1A_IW_GRDH_1SDV_20200423T012955_20200423T013020_032248_03BAF3_rtc",
        "acquired_utc": "2020-04-23T01:30:08Z",
        "date": "2020-04-23",
    },
    "post": {
        "scene_id": "S1A_IW_GRDH_1SDV_20200505T012956_20200505T013021_032423_03C11E_rtc",
        "acquired_utc": "2020-05-05T01:30:08Z",
        "date": "2020-05-05",
    },
    "orbit": "Sentinel-1A, relative orbit 151, descending, IW GRD gamma0 RTC (dB)",
}

# --------------------------------------------------------------------------------------
# Data pack layout
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PackPaths:
    root: Path
    aoi: Path = field(init=False)
    pre_vv: Path = field(init=False)
    pre_vh: Path = field(init=False)
    post_vv: Path = field(init=False)
    post_vh: Path = field(init=False)
    jrc: Path = field(init=False)
    permanent_water: Path = field(init=False)
    worldcover: Path = field(init=False)
    cropland: Path = field(init=False)
    roads: Path = field(init=False)
    dev_points: Path = field(init=False)
    val_points: Path = field(init=False)
    tpl_summary: Path = field(init=False)
    tpl_priority: Path = field(init=False)

    def __post_init__(self) -> None:
        r = Path(self.root)
        files = {
            "aoi": "01_aoi/pilot_boundary.gpkg",
            "pre_vv": "02_sar/s1a_pre_20200423_vv_db.tif",
            "pre_vh": "02_sar/s1a_pre_20200423_vh_db.tif",
            "post_vv": "02_sar/s1a_post_20200505_vv_db.tif",
            "post_vh": "02_sar/s1a_post_20200505_vh_db.tif",
            "jrc": "03_water/jrc_gsw_occurrence_2020.tif",
            "permanent_water": "03_water/permanent_water_mask.tif",
            "worldcover": "04_exposure/worldcover_2020_10m.tif",
            "cropland": "04_exposure/cropland_mask_2020.tif",
            "roads": "04_exposure/osm_roads.gpkg",
            "dev_points": "05_validation/dev_examples.gpkg",
            "val_points": "05_validation/validation_points.csv",
            "tpl_summary": "06_templates/summary_metrics_template.csv",
            "tpl_priority": "06_templates/priority_locations_template.csv",
        }
        for name, rel in files.items():
            object.__setattr__(self, name, r / rel)

    def missing(self) -> list[str]:
        return [
            str(getattr(self, n))
            for n in self.__dataclass_fields__
            if n != "root" and not getattr(self, n).exists()
        ]
