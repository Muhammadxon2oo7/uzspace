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
| `priority.geojson` | 12 | `location_id`, `lat`, `lon`, `asset_type`, `priority_rank`, `priority_reason`, `confidence`, `notes`, `score` |
| `settlements.geojson` | 52 | `osm_id`, `name`, `place`, `status` (`connected` / `potentially_isolated` / `not_assessed`), `isolation_confidence` (`high`/`medium`/`""`), `reason` |
| `isolating_crossings.geojson` | 42 | `place`, `osm_id`, `highway`, `road_name`, `flooded_m`, `isolation_confidence` — flooded road crossings on every route out of an isolated settlement |
| `validation.geojson` | 36 | `point_id`, `suggested_label`, `model_output`, `category`, `dVV_db`, `dVH_db`, `post_vv_db`, `post_vh_db`, `worldcover_class`, `confidence`, `stratum`, `notes` |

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

`timeline` (list or `null`): `[{date, relative_orbit, pre_date, flood_ha, official_still_flooded_pct,
iou_with_official, nodata_in_aoi_pct, note}]` — drive a date slider over the `timeline_*` layers and
label it *"context — not official"*. The 5 May row is the calibration against the official map.

`settlement_access` (object or `null`): `{assessed, potentially_isolated, names[], note}` — show as a card
*"5 settlements: every mapped route out crosses the flood — check first"* and style
`settlements.geojson` by `status` (magenta = potentially isolated). Both files are listed in `meta.vectors`
only when present.

### Other documents

| file | shape | panel |
|---|---|---|
| `roads_by_class.json` | `[{highway, is_drivable, exposed_km, total_km, exposed_pct}]` — all 15 classes | roads table / bar chart |
| `method.json` | `rule`, `why_directional`, `params`, `honesty`, `sensitivity.{thresholds,filter,mmu}` (rows), `baselines` (rows), `independence` | Method & evidence |
| `data_context.json` | `rows: [{layer, date, id, matches_event, gaps}]`, `independence`, `attribution[]` | Data Context (required by the brief) + footer attribution |

---

## 2. Live API — requires `server.py --pack`

All responses are JSON. Errors: `{"error": "..."}` with HTTP 400 (bad input), 404, or 503 (live API not enabled).
Check `GET /api/health` → `live: true` before enabling interactive tools.

### `GET /api/health`
`{status, live, frozen_params, frozen_flood_ha, limits, image_corners}`

### `GET /api/point?lat=40.5025&lon=68.5336` — "why is this pixel flooded?" (~50 ms)

```json
{ "pre_vv_db": -9.23, "post_vv_db": -16.74, "dvv_db": -7.51, "pre_vh_db": -17.73, "post_vh_db": -24.16, "dvh_db": -6.43,
  "worldcover": "Built-up", "cropland": false, "flooded": true, "confidence": "high",
  "checks": { "inside_pilot_boundary": true, "not_permanent_water": true, "dvv_below_threshold": true,
              "post_vv_below_threshold": true, "rule_passed_before_mmu": true },
  "verdict": "Likely new flooding: strong VV drop to open-water level.",
  "thresholds": { "dvv_drop_db": -3.0, "post_vv_water_db": -15.0 } }
```
Render `checks` as a ✓/✗ list and `verdict` as the headline of the click popup.

### `POST /api/aoi` — numbers for a user-drawn polygon (~0.1 s)
Body: GeoJSON `Polygon` or `Feature` in EPSG:4326 (e.g. from `maplibre-gl-draw`).
Returns `area_ha_inside_pilot, flood_ha, cropland_ha, builtup_ha, drivable_roads_km, all_roads_km,
roads_by_class[{highway, is_drivable, km}], roads_label, label`.

### `POST /api/run` — what-if re-run (3–6 s first time, instant when cached)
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
Full submission files are also at `/outputs/<file>`.

---

## 3. Wording rules (from the brief)

Everything inside the flood footprint is **potentially exposed**.
Do not write *damaged, destroyed, losses, closed, blocked, cannot reach, evacuate, affected families* anywhere in the UI.
`python scripts/check_outputs.py outputs --text web/` scans the built dashboard for these words.
