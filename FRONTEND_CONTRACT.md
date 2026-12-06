# Frontend data contract

Everything the dashboard needs is produced by the pipeline and served by `server.py`.
The frontend never computes analysis numbers itself — it only displays what is in these files
or what the live API returns. This keeps the dashboard, the CSV deliverables and the pitch
numbers identical.

```bash
python run_pack.py --pack <PACK_DIR> --web        # writes outputs/ and outputs/web/  (~30 s, CPU)
python server.py --pack <PACK_DIR>                # http://127.0.0.1:8000  (static + live API)
python server.py                                  # static files only (no pack needed)
```

The dashboard build goes in `web/` (served at `/`). All URLs below are relative to the server root.
CORS is open (`Access-Control-Allow-Origin: *`), so a dev server on another port (Vite, Next) works.

---

## 1. Static files — `/data/…` (= `outputs/web/`)

### `meta.json` — load first

| key | type | use |
|---|---|---|
| `title` | string | page title |
| `event` | object | `name`, `breach_date`, `pre`/`post` (`scene_id`, `acquired_utc`, `date`), `orbit` |
| `bounds` | `[west, south, east, north]` | `map.fitBounds` |
| `center` | `[lon, lat]` | initial centre |
| `image_corners` | `[[lon,lat] × 4]` — **TL, TR, BR, BL** | `coordinates` of every raster image source |
| `layers` | `[{id, url, description}]` | raster overlays (below) |
| `vectors` | `{name: url}` | GeoJSON layers (below) |
| `params` | object | frozen method parameters (show in the Method panel) |

### Raster overlays — `layers/<id>.png`

RGBA PNGs in Web Mercator (20 m), transparent outside data. All share `meta.image_corners`.

| id | content | suggested default |
|---|---|---|
| `flood` | likely new flooding (final mask), blue | **on**, opacity 0.75 |
| `confidence` | green high (VV+VH agree), amber medium (VV only), red near a threshold | off |
| `permanent_water` | permanent water — excluded from totals | on, 0.6 |
| `reservoir_rise` | reservoir drawdown: backscatter **rose** inside permanent water — never counted | off |
| `cropland_exposed` | cropland inside the flood footprint | off |
| `dvv` | change post − pre VV: blue = drop, red = rise, ±8 dB | off |
| `timeline_20200505`, `timeline_20200511`, `timeline_20200517`, `timeline_20200529` | water by the same rule on later dates (context, Earth Engine) | time slider |
| `optical_modis_terra_20200502`, `_20200503`, `_20200504`, `optical_landsat7_20200507`, `optical_landsat8_20200508` | optical new water (cyan), grey = cloud / no data (context) | time slider, off |
| `coherence_built_up` | built-up land whose Sentinel-1 coherence collapsed between the breach and 5 May: possible water between buildings (context, never counted) | off |
| `rise_vegetation`, `rise_built_up` | strong radar brightening (> 7 dB) within 500 m of the flood: possible water the drop rule cannot see (context, never counted) | off |
| `sar_pre_vv`, `sar_post_vv` | Sentinel-1 VV greyscale, −25…0 dB | before/after slider |

MapLibre example:

```js
const meta = await (await fetch('/data/meta.json')).json();
for (const l of meta.layers) {
  map.addSource(l.id, { type: 'image', url: '/data/' + l.url, coordinates: meta.image_corners });
  map.addLayer({ id: l.id, type: 'raster', source: l.id,
                 paint: { 'raster-opacity': 0.75, 'raster-resampling': 'nearest' },
                 layout: { visibility: l.id === 'flood' ? 'visible' : 'none' } });
}
```

### Vectors — EPSG:4326 GeoJSON

| file | features | properties |
|---|---|---|
| `aoi.geojson` | 1 | pilot boundary (draw as outline) |
| `flood.geojson` | 604 | `patch_id` (FP-00001…), `area_ha` — sorted largest first, simplified 5 m |
| `roads_exposed.geojson` | 140 | `osm_id`, `highway`, `is_drivable`, `name`, `exposed_km` |
| `roads_all.geojson` | 1 263 | `osm_id`, `highway`, `is_drivable`, `name` (context, thin grey) |
| `priority.geojson` | 12 | `location_id`, `lat`, `lon`, `asset_type`, `priority_rank`, `priority_reason`, `confidence`, `notes`, `score`, `reason_parts`, `evidence` (see below) |
| `settlements.geojson` | 52 | `osm_id`, `name`, `place`, `status` (`connected` / `potentially_isolated` / `not_assessed`), `robust_to_assumptions`, `isolation_confidence` (`high`/`medium`/`""`), `reason`, `residents_within_1km` (GHS-POP 2020, modelled, context; `null` near or outside the grid edge) |
| `districts.geojson` | 4 | `district` (Uzbek Latin name), `flood_ha`, `cropland_ha`, `roads_drivable_km` — district (tuman) outlines clipped to the pilot boundary, simplified 20 m |
| `isolating_crossings.geojson` | 42 | `place`, `osm_id`, `highway`, `road_name`, `flooded_m`, `isolation_confidence`, `alone_cuts_off` (closing this road alone cuts the place off), `crossings_for_place` — flooded road crossings on every route out of an isolated settlement |
| `validation.geojson` | 36 | `point_id`, `suggested_label`, `model_output`, `category`, `dVV_db`, `dVH_db`, `post_vv_db`, `post_vh_db`, `worldcover_class`, `confidence`, `stratum`, `notes`, `note_code` |

`asset_type` ∈ `road | cropland | settlement_edge | mixed`; `confidence` ∈ `high | medium | uncertain`;
`category` ∈ the five brief categories (`Correctly detected flooding`, `False positives`,
`Missed flooding`, `Correctly non-flooded`, `Uncertain cases`).

### `summary.json` — headline cards

```json
{ "flood_ha": 10339.1, "cropland_ha": 5376.8, "drivable_roads_km": 31.89, "all_roads_km": 75.39,
  "roads_label": "indicative", "flood_range_ha": "9000.0-11239.1", "builtup_in_flood_ha": 40.1,
  "aoi_ha": 87612.5,
  "sample_check": { "Correctly detected flooding": 10, "False positives": 0, "Missed flooding": 4,
                    "Correctly non-flooded": 14, "Uncertain cases": 8, "note": "..." },
  "diagnostics": { "vh_agreement_pct": 78.2, "rise_in_permanent_water_ha": 584.1, "...": "..." },
  "interpretation": "Assets inside the mapped flood footprint are potentially exposed ..." }
```

Road numbers must always carry the word **indicative**. Show `flood_range_ha` next to the area.

`roads_osm_20200501` (object or `null`): `{drivable_km, all_km, network_km, pack_network_km, note}` —
the same footprint over OSM as it was on the breach date. Show it as a secondary line under the road
cards, e.g. *"On 2020 OSM: 39.4 km drivable · 45.5 km all (network then 419 km vs 833 km now)"*.
`roads_by_class.json` rows also carry `exposed_km_osm_20200501`.

`optical` (list or `null`): `[{date, sensor, resolution_m, clear_pct_of_aoi, new_water_ha_clear,
radar_flood_ha_clear, water_vs_radar, radar_seen_pct, source, note}]` — one row per `optical_*` layer.
Label *"context — optical, only inside clear sky"*; rows whose `note` starts with *too cloudy* should be greyed out.

`coherence` (object or `null`): `{stable_min, lost_max, pixel_m, pairs[], candidate_ha, candidate_within_500m_ha,
built_up_dry_ha, built_up_in_flood_loss_pct, built_up_far_rate_pct, background_ha, cropland_far_rate_pct,
flood_map_loss_pct, profile: [{from_m, to_m, built_up_ha, median_reference, median_co_event, loss_pct}],
valid_pct_of_aoi, note}` — `profile` is a ready-made bar chart: coherence loss falls with distance from the flood.

`rise_candidates` (object or `null`): `{rise_db, near_m, far_m, min_patch_ha, vegetation: {candidate_ha,
rate_near_pct, rate_far_pct, enrichment, background_share_pct}, built_up: {…}, cropland_rise_3db_pct, note}`.
Show next to the two `rise_*` layers; never add these hectares to any total.

`timeline` (list or `null`): `[{date, relative_orbit, pre_date, flood_ha, official_still_flooded_pct,
iou_with_official, nodata_in_aoi_pct, note}]` — drive a date slider over the `timeline_*` layers and
label it *"context — not official"*. The 5 May row is the calibration against the official map.

`settlement_access` (object or `null`): `{assessed, potentially_isolated, names[], robust_names[], note}`
(`robust_names`: the result holds for every search radius and road-class assumption tested — show these first) — show as a card
*"5 settlements: every mapped route out crosses the flood — check first"* and style
`settlements.geojson` by `status` (magenta = potentially isolated). Both files are listed in `meta.vectors`
only when present.

`districts` (list or `null`): one row per district (tuman) inside the pilot boundary —
`{district, pilot_area_ha, flood_ha, flood_high_ha, cropland_ha, built_up_ha, roads_drivable_km, roads_all_km,
roads_main_km, roads_local_km, roads_track_km, roads_other_km, residents_weighted, residents_touching,
residents_in_pilot}`. **The rows add up to the official totals** (flood, cropland, drivable and all roads);
`scripts/check_outputs.py` checks it. Road groups: `main` = trunk/primary/secondary/tertiary (+ links),
`local` = unclassified/residential/living_street, `track`, `other` = service/path/footway.
Order: largest `flood_ha` first. Boundaries are simplified humanitarian lines (OCHA 2020), so label the table
*"split by district — approximate near boundaries"*. `districts_context` has the source, licence and road groups.

`population` (object or `null`): `{residents_weighted, residents_touching, residents_in_pilot_boundary,
earth_engine_sum_pilot_boundary, grid_vs_native_pct, dataset, licence, method, note}` — GHS-POP 2020 modelled
residents. Show as a **range** *"≈ 450 – 1,500 modelled residents live in 100 m cells touched by the flood"*,
labelled *"context — modelled, not people present"*. Never present it as people affected or relocated.

### Other documents

| file | shape | panel |
|---|---|---|
| `roads_by_class.json` | `[{highway, is_drivable, exposed_km, total_km, exposed_pct}]` — all 15 classes | roads table / bar chart |
| `method.json` | `rule`, `why_directional`, `params`, `honesty`, `sensitivity.{thresholds,filter,mmu}` (rows), `baselines` (rows), `independence` | Method & evidence |
| `official_2020.json` | `{title, note, figures: [{measure, value, approx?, unit, scope, source, date, url}], toshqin_for_comparison}` — published figures with sources, for a "for scale" table; show `note` above it | Comparison with published figures |
| `data_context.json` | `rows: [{layer, date, id, matches_event, gaps}]`, `independence`, `attribution[]` | Data Context (required by the brief) + footer attribution |

---

### Codes for translated text (EN text stays; codes sit next to it)

`priority.geojson` (and `outputs/priority_locations.geojson`) carry two extra properties. The official
`priority_locations.csv` keeps the brief's template columns only.

* `reason_parts` — array (a real JSON array in the GeoJSON), one object per clause of `priority_reason`, same order:

  | `code` | fields | English clause |
  |---|---|---|
  | `every_route_out` | `places[]`, `confidence` (`high`/`medium`) | on every mapped drivable route out of … (… isolation confidence) — only when closing this one road cuts the place off |
| `one_of_crossings` | `places[]` (one), `crossings` (N), `confidence` | one of N flooded crossings around …: every mapped drivable route out uses at least one of them (… isolation confidence) |
  | `road_in_flood` | `highway`, `name` (may be `""`), `km` | trunk road 'name': 0.08 km of this way inside the flood |
  | `road_within_150m` | `highway`, `km` | secondary road within 150 m (0.40 km exposed) |
  | `cropland_block` | `ha` | contiguous exposed cropland block 412.3 ha |
  | `builtup_margin` | `ha` | built-up area at flood margin (3.1 ha within 100 m) |
  | `uncertain_zone` | `ha` | high-impact uncertain zone (6.0 ha near threshold) |
  | `share_500m` | `pct` | 52% of the 500 m surroundings flooded |
  | `builtup_300m` | `ha` | 7.3 ha built-up within 300 m |

* `evidence` — `vv_vh` | `vv_only` | `near_threshold` (the last clause of `notes`).

`validation.geojson` and `outputs/validation_results.csv` carry `note_code`, one per note template:
`uncertain_reference`, `missed_backscatter_rise`, `missed_not_dark`, `missed_vh_only`, `missed_weak_change`,
`false_positive_wet_soil`, `strong_drop_vh_agree`, `strong_drop`, `no_signature`.

`outputs/run_info.json` carries `pipeline_version` and `git_commit` (the code commit that produced the outputs).

---

## 2. Live API — requires `server.py --pack`

All responses are JSON, including unknown `/api/*` paths. Errors: `{"error": "..."}` with HTTP 400 (bad input),
404, 429 (rate limit on `/api/run`, with `Retry-After` in seconds) or 503 (live API not enabled).
Downloads and `/api/cache/*` overlays send `Cache-Control: public, max-age=86400`; `/data/*` and
`/outputs/*` send `max-age=3600`.
Check `GET /api/health` → `live: true` before enabling interactive tools.

### `GET /api/health`
`{status, live, frozen_params, frozen_flood_ha, limits, image_corners}`

### `GET /api/point?lat=40.5025&lon=68.5336` — "why is this pixel flooded?" (~50 ms)

```json
{ "pre_vv_db": -9.23, "post_vv_db": -16.74, "dvv_db": -7.51, "pre_vh_db": -17.73, "post_vh_db": -24.16, "dvh_db": -6.43,
  "worldcover": "Built-up", "cropland": false, "flooded": true, "confidence": "high",
  "checks": { "inside_pilot_boundary": true, "not_permanent_water": true, "dvv_below_threshold": true,
              "post_vv_below_threshold": true, "rule_passed_before_mmu": true },
  "verdict": "Likely new flooding: strong VV drop to open-water level.", "verdict_code": "strong_drop",
  "thresholds": { "dvv_drop_db": -3.0, "post_vv_water_db": -15.0 } }
```
Render `checks` as a ✓/✗ list and `verdict` as the headline of the click popup.
`verdict_code`: `strong_drop`, `outside_aoi`, `permanent_water`, `below_mmu`, `drop_not_dark`,
`backscatter_rise`, `not_flooded`.
A click outside the image is not an error: HTTP 200 with `checks.inside_pilot_boundary: false`,
`verdict_code: "outside_aoi"`, the other checks and all dB values `null`.

### `POST /api/aoi` — numbers for a user-drawn polygon (~0.1 s)
Body: GeoJSON `Polygon` or `Feature` in EPSG:4326 (e.g. from `maplibre-gl-draw`).
Returns `area_ha_inside_pilot, flood_ha, cropland_ha, builtup_ha, drivable_roads_km, all_roads_km,
roads_by_class[{highway, is_drivable, km}], roads_label, label, repaired_geometry`.
A self-intersecting ring (e.g. a bow-tie) is repaired with `make_valid` and answered normally with
`repaired_geometry: true`. HTTP 400 for a non-polygon body, an empty polygon, or a polygon that covers no
pixel inside the pilot area.

### `POST /api/run` — what-if re-run (~6–9 s first time, instant when cached)
Runs are queued one at a time on the server (point and AOI queries do not wait); identical parameters
are computed once and then served from the cache. nginx waits up to 180 s.
Body (all optional): `{"dvv_drop_db": -2, "post_vv_water_db": -15, "mmu_px": 50, "lee_size": 5}`
Limits: `dvv_drop_db` −8…−0.5, `post_vv_water_db` −25…−8, `mmu_px` 0…1000, `lee_size` odd 1…9.

```json
{ "label": "what-if run — official results stay frozen in outputs/",
  "params": {...}, "flood_ha": 10713.1, "cropland_ha": 5498.1, "drivable_roads_km": 32.73, "all_roads_km": 77.15,
  "dev_score": "8/9", "frozen": {"flood_ha": 10339.1}, "delta_vs_frozen_ha": 374.0,
  "overlay_url": "/api/cache/run_f0755f864732.png" }
```
Add `overlay_url` as an image source with `meta.image_corners`. Always show the "what-if" label —
these numbers never replace the official ones.

### `GET /api/export/<name>` — downloads for the expert
`priority.csv`, `priority.geojson`, `summary.csv`, `validation.csv`, `roads_by_class.csv`, `flood.geojson`.
Saved as `toshqin_<file name>` (`Content-Disposition`, exposed to browser JavaScript).
Full submission files are also at `/outputs/<file>`.

---

## 3. Wording rules (from the brief)

Everything inside the flood footprint is **potentially exposed**.
Do not write *damaged, destroyed, losses, closed, blocked, cannot reach, evacuate, affected families* anywhere in the UI.
`python scripts/check_outputs.py outputs --text web/` scans the built dashboard for these words.
