# Toshqin — from flood pixels to inspection priorities

**Uzspace Hackathon 2026 · Challenge 1: Flood Impact Analysis — Sardoba Dam Breach, 1 May 2020**

Toshqin maps **likely new flooding** from a Sentinel-1 pre/post pair, keeps it separate from
permanent water and from the reservoir drawdown, and turns the flood footprint into **potentially exposed**
cropland (ha), roads (km, by OSM class) and a **ranked list of places to check first**. Everything runs
offline on an ordinary laptop CPU in about a minute, and a local server lets an expert query any pixel,
draw any area, or re-run the rule with other thresholds live.

**Live dashboard:** <https://uzspace.e-investment.uz> — interactive map with the pre/post SAR images and
their dates, the new-flood layer with permanent water removed, the four totals, the priority list and
the 36-point check. **Live API:** <https://uzspace-api.e-investment.uz> (status page, pixel inspector,
user-drawn areas, what-if thresholds, downloads). Both show the files in `outputs/` of this repository.

> **Interpretation rule.** An asset inside the mapped flood footprint is *potentially exposed*.
> This does not establish confirmed damage, road closure, or the presence of people.

---

## Results (frozen parameters, inside `01_aoi/pilot_boundary.gpkg`, EPSG:32642)

| Metric | Value | Note |
|---|---:|---|
| Likely newly flooded area | **10,339.1 ha** | range 9,000–11,239 ha for post-VV threshold ±1 dB |
| Potentially exposed cropland | **5,376.8 ha** | ESA WorldCover 2020 class 40 |
| Potentially exposed drivable roads | **31.89 km** | *indicative* — OSM post-dates the event |
| Potentially exposed roads, all classes | **75.39 km** | *indicative*; 39.28 km of this is `track` |
| Built-up land inside the footprint | 40.1 ha | extra, not in the template |
| Roads on **OSM as of 2020-05-01** (date-matched check) | 39.44 km drivable · 45.50 km all | extra — see *Road data vs event date* |
| Settlements whose every mapped drivable route crosses the footprint | **5 of 26** assessed; **1 (Baliqchi)** holds under every assumption tested | extra — see *Settlement access* |
| Water by the same rule on 17 / 29 May | 3,021 ha / 1,417 ha | context — see *Flood recession* |
| Independent optical check, Landsat 8 on 8 May (55 % of the area cloud-free) | 1.01 × the radar water; 75 % of radar flood pixels still wet | context — see *What the radar rule cannot see* |
| Possible water under crops / between buildings (strong radar brightening) | 322 ha / 7 ha candidates | context, never counted |
| Built-up land whose radar **coherence** collapsed (Sentinel-1 SLC, NASA HyP3) | 437 ha candidates (≈ 33 ha expected by chance) | context, never counted — see *What the radar rule cannot see* |
| Permanent-water pixels counted as new flood | **0 ha** | 584 ha of reservoir drawdown excluded |

**Sample check — 36 validation points:**

| Correctly detected flooding | False positives | Missed flooding | Correctly non-flooded | Uncertain cases |
|---:|---:|---:|---:|---:|
| 10 | **0** | 4 | 14 | 8 |

These counts describe the checked sample only. They are not an area-wide accuracy estimate.

**Roads by OSM class (km inside the footprint):**

| Drivable | km | Not drivable | km |
|---|---:|---|---:|
| unclassified | 24.10 | track | 39.28 |
| residential | 4.74 | service | 3.87 |
| trunk | 1.80 | path | 0.35 |
| secondary | 0.97 | footway | 0.00 |
| living_street | 0.15 | construction | 0.00 |
| tertiary | 0.12 | | |
| trunk_link | 0.01 | | |
| primary, primary_link, secondary_link | 0.00 | | |

**Top inspection priorities** (12 in total, in `outputs/priority_locations.csv`):

| Rank | Type | Why |
|---|---|---|
| FL-001 | mixed | trunk road "Toshkent-Jizzax road", 0.27 km inside the flood, built-up land nearby; one of 18 flooded crossings around Yangi O'zbekiston |
| FL-002 | road | unclassified road, 4.56 km inside the flood, 72 % of the 500 m surroundings flooded; **closing this one road cuts Baliqchi off** (every mapped drivable route out uses it) |
| FL-003 | road | same trunk road at a second place, 0.26 km inside the flood, 50 % of surroundings flooded |

### Settlement access — "check these first"

For each OSM settlement inside the pilot boundary we ask: **does any mapped drivable road still lead
out of the pilot area without crossing the flood footprint?** (`hydro/network.py`)

- Graph of the pack's drivable roads: 3,795 nodes, 4,230 edges, vertices snapped at 1 m.
- Destinations: the 33 points where drivable roads leave the pilot boundary (roads are clipped to
  it), so villages near the edge are not falsely flagged.
- A road edge counts as crossing the footprint if ≥ 20 m of it (2 pixels) lies inside the flood.
- Control: without the flood, every road node used for a settlement must reach an exit; nodes that
  cannot (topology gaps) are never used. 98.3 % of all nodes pass.

| Settlement | Type | Isolation confidence | Why |
|---|---|---|---|
| Baliqchi | village | **high — robust** | surrounded by the flood; holds if crossings shorter than 50 m are ignored, for a 250 m and a 1,000 m search radius, and when service roads and tracks count as ways out. One flooded road alone cuts it off (FL-002) |
| Chinobod | village | medium | holds for both radii, but a service road or track leads out |
| Shodlik (town), Yangi O'zbekiston | | medium | some crossings are only 20–50 m; connected at a 1,000 m radius or by service roads and tracks |
| Juvonsiyroq | village | medium | rests on 2 road nodes; one flooded road alone cuts it off (FL-009); connected at a 1,000 m radius |

**Read the list as 1 robust result and 4 that depend on the assumptions.** The columns
`robust_to_assumptions`, `isolated_r250m`, `isolated_r1000m` and `isolated_all_road_classes` in
`outputs/settlement_access.csv` give each variant.

The flooded crossings listed for a settlement are a *cut set*: every route out uses at least one of
them. Only 2 of the 42 crossings cut a settlement off on their own (`alone_cuts_off`), and only those
are described as "on every mapped drivable route"; the others read "one of N flooded crossings".

21 settlements keep at least one route that avoids the footprint; 1 has no connected drivable road
within 500 m and 25 lie outside the boundary (not assessed). A crossing that alone cuts a settlement
off gets a score bonus (+0.15 high, +0.10 medium), a member of a cut set +0.05, and two crossings for
different settlements are guaranteed a slot in the priority list, sole crossings first — so FL-002
is the road out of Baliqchi and FL-009 the road out of Juvonsiyroq.

This is **indicative**: OSM roads post-date 2020, place points are approximate, and the result says
nothing about whether a road was passable — only that every mapped route crosses the mapped footprint.
Settlement points are an offline file in the repository (`data/osm_places_sardoba.geojson`, fetched
once with `scripts/fetch_osm_places.py`); without it the priority list is computed from the pack alone.

### Split by district (tuman) and modelled population (context)

`outputs/district_exposure.csv` splits the official figures by district, for the district
administrations (*hokimiyat*). The boundaries are OCHA ROCCA 2020 lines via geoBoundaries
(`scripts/fetch_districts.py`). They are simplified, so the split near a boundary is approximate. Every
pixel and every clipped road metre goes to exactly one district, so the rows add up to the official
totals; `scripts/check_outputs.py` checks it.

| District | Flood (ha) | of it high confidence | Cropland (ha) | Drivable roads (km, indicative) | All roads (km, indicative) | Modelled residents in flooded cells |
|---|---:|---:|---:|---:|---:|---:|
| Mirzaobod | 8,844.2 | 7,342.7 | 4,246.5 | 31.76 | 73.98 | 392 – 1,241 |
| Oqoltin | 1,374.3 | 700.9 | 1,055.1 | 0.13 | 1.40 | 59 – 255 |
| Sardoba | 113.0 | 43.1 | 75.2 | 0.00 | 0.00 | 2 – 13 |
| Xovos | 7.6 | 2.8 | 0.0 | 0.00 | 0.00 | 0 – 0 |
| **Total** | **10,339.1** | **8,089.5** | **5,376.8** | **31.89** | **75.39** | **453 – 1,508** |

The pilot boundary lies mostly in Oqoltin (47,974 ha), but the water on 5 May sits mostly in
Mirzaobod, downstream to the north.

**Population is context, never an official figure.** GHS-POP R2023A (epoch 2020, 100 m, European
Commission JRC; `scripts/fetch_population.py`) is a model: census totals spread over built-up
volume. It says where people are registered to live, not who was present on 5 May. The lower value
weights each 100 m cell by its flooded share; the upper value counts every cell that the flood
touches. The 100 m grid is aligned with the pack grid and keeps 99.6 % of the Earth Engine total
for the pilot boundary (56,431 of 56,662 modelled residents). `settlement_access.csv` adds
`residents_within_1km` for each settlement.

Published figures for the event, with sources, are in `data/reference/official_2020.json`
(see "How this compares with published figures").

### Flood recession and independent reproduction (context)

The pack holds one post-event image. Earth Engine lists every later Sentinel-1 pass, so we applied
the **same rule** to them (`scripts/fetch_flood_timeline.py`): Sentinel-1 GRD sigma0 converted to
gamma0 with the incidence angle, 5×5 boxcar, pre image from the same orbit, then the same offline
masks (pilot boundary, permanent water, 0.5 ha MMU).

| Date | Orbit | Water by the rule | Official 5 May pixels still wet | Note |
|---|---|---:|---:|---|
| 5 May | 151 desc. | 10,695.9 ha | 90.5 % (IoU 0.80) | **calibration**: different processing chain, same date |
| 11 May | 71 asc. | 8,899.2 ha | 69.3 % | different geometry |
| 17 May | 151 desc. | 3,021.1 ha | 24.2 % | same geometry as the official pair |
| 29 May | 151 desc. | 1,417.3 ha | 8.2 % | same geometry |

Two things follow. First, the rule is not tied to the pack's preprocessing: on the same date, a
different chain (sigma0 from Earth Engine instead of the pack's RTC gamma0, boxcar instead of Lee)
reproduces the official extent with 0.80 IoU (+3.5 % area). Second, most of the water drained within
two weeks: three-quarters of the official footprint was dry again by 17 May. Orbit 49 (10 and
22 May) covers only ~12 % of the pilot boundary and is left out. These maps are context layers; the
official numbers come from the pack only.

### What the radar rule cannot see — and what we did about it

Every limitation below is measured, not only listed. None of these layers changes an official number.

**1. Nothing between the breach and the radar pass → MODIS (2–4 May) and Landsat (7–8 May).**
Sentinel-1 did not image the area on 1–4 May. Daily MODIS did, through broken cloud, and Landsat 7/8
imaged it three days after the radar pass (`scripts/fetch_optical_context.py`, Earth Engine). These
are optical sensors with their own published water tests (MODIS: NASA NRT flood rule, Nigro et al. 2014;
Landsat: MNDWI > 0), so they also check the radar map independently. Water already present on
30 April (same sensor family) and permanent water are removed; comparison only inside clear sky.

| Date | Sensor | Cloud-free part of the area | Optical new water ÷ radar flood (same clear area) | Radar flood pixels the optical map also calls water |
|---|---|---:|---:|---:|
| 2 May | MODIS Terra, 250 m | 26 % | 3.16 | 29 % |
| 3 May | MODIS Terra, 250 m | 21 % (covers 4,299 ha of the radar flood) | **1.07** | **84 %** |
| 4 May | MODIS Terra, 250 m | 9 % | — too cloudy to interpret | — |
| 7 May | Landsat 7, 30 m (scan gaps) | 27 % | 1.09 | 51 % |
| 8 May | Landsat 8, 30 m | **55 %** | **1.01** | **75 %** |

Reading: on 3 May, two days after the breach, MODIS saw about the same water as the radar map in the
part it could see (×1.07, 84 % of radar flood pixels wet). On 2 May the clear patch is small and lies
where water was still spreading. On 8 May an independent 30 m optical sensor finds 1.01 × the radar
water and 75 % of the radar pixels still wet — between the radar's own 5 May map and its 11 May map
(69 %), as recession predicts.

**2. Water under crops or between buildings brightens the radar → rise candidates.**
Wave and stem (or wave and wall) form a corner reflector, so VV can RISE. A rise alone is not evidence:
crops grew between 23 April and 5 May, and 32 % of all eligible cropland rose by more than 3 dB, near
the flood or far from it. A *strong* rise is different: rises above 7 dB are **6 × more frequent
within 500 m of the flood than more than 3 km away** (vegetation 1.73 % vs 0.29 %; built-up 1.57 % vs
0.24 %). We map those as candidates (`hydro/rise.py`, ≥ 0.1 ha): **322 ha** of vegetation and **7 ha**
of built-up. About 17 % of them is what crop growth alone would produce (the far-away rate). The
thresholds come from this near/far contrast, not from the sample points. None of the four missed
sample points is in the layer (VAL-04 rose by 5 dB, below the strong-rise level), so the layer does
not improve the sample check and we do not claim it does.

**3. Water between buildings → Sentinel-1 SLC coherence** (`scripts/fetch_coherence.py`, `hydro/coherence.py`).
This is the one place where SLC adds something GRD cannot. Coherence measures whether the radar phase
of a pixel stays the same between two passes. Buildings keep it high; water standing between them
destroys it, even when the image stays bright (Chini et al. 2019). We ordered two interferometric
pairs from NASA ASF HyP3 (GAMMA, 40 m), both on relative orbit 151 like the pack:

| Pair | Dates | Role |
|---|---|---|
| reference | 11 → 23 April 2020 | both before the breach: what "stable" looks like |
| co-event | 23 April → 5 May 2020 | spans the breach and the 2 May peak |

Built-up land (WorldCover 50) outside the flood map, by distance to the mapped flood:

| Distance to the flood | Built-up area | Median coherence, reference → co-event | Share that lost coherence (≥ 0.5 → < 0.3) |
|---|---:|---|---:|
| 0–100 m | 180 ha | 0.76 → **0.26** | 58 % |
| 100–300 m | 286 ha | 0.80 → 0.32 | 43 % |
| 300–1,000 m | 662 ha | 0.83 → 0.48 | 28 % |
| 1–3 km | 510 ha | 0.83 → 0.73 | 8 % |
| > 3 km | 555 ha | 0.82 → **0.77** | **1.5 %** |

Far from the flood, buildings stay coherent; next to it, coherence collapses, and the effect fades
smoothly with distance far beyond the 40 m pixel. Inside the flood map, 76 % of built-up pixels lost
coherence too. We map **437 ha** of candidates (283 ha within 500 m of the flood); the far-away rate
predicts about 33 ha by chance. Because the co-event pair spans 1–5 May, this also records water that
had drained before the 5 May image.

Cropland is not mapped this way: crops, irrigation and 37 mm of rain decorrelate fields anyway
(12.5 % of cropland more than 3 km from the flood lost coherence). Diagnostic only, on the sample:
three of the four missed points lose coherence (VAL-07 0.90 → 0.26, VAL-13 0.73 → 0.14, VAL-06
0.98 → 0.35), but so do two dry cropland points (VAL-25, VAL-26), which is why the layer is limited to
built-up land. Nothing here changes an official number.

**4. Roads mapped after 2020 → date-matched OSM** (see *Road data vs event date*). The official 2020
road network is not public; OSM on 2020-05-01 is the best date-matched source we found.

### Road data vs event date

The pack's roads are a recent OSM extract (833 km inside the pilot boundary). We re-downloaded OSM
**as it was on 1 May 2020** with an Overpass date query (`scripts/fetch_osm_snapshot.py`, same 15
classes, same `is_drivable` rule, same clipping). A control run on today's OSM reproduces the pack
(870 km vs 833 km; OSM has grown since the pack was prepared), so the extraction is consistent.

| Same flood footprint over… | Road network | Drivable exposed | All roads exposed | of which `track` |
|---|---:|---:|---:|---:|
| Pack roads (official, current OSM) | 832.9 km | **31.89 km** | **75.39 km** | 39.28 km |
| OSM on 2020-05-01 | 419.1 km | 39.44 km | 45.50 km | 1.70 km |

The road network roughly doubled after the event. About 30 of the 39.3 km of exposed `track` did
not exist in OSM in 2020, so the official all-roads total largely reflects mapping since the event.
The drivable total goes the other way: of the 34.8 km exposed `unclassified` road in the 2020
snapshot, 21.2 km are still `unclassified`, 5.5 km are now tagged `track` (not drivable) and 8.2 km
were later deleted or redrawn under new IDs. Both totals depend on OSM mapping and
tagging, which is why they are labelled *indicative*. The official template uses the pack roads so
that teams stay comparable; the date-matched figures are in `outputs/road_exposure_osm_20200501.csv`.

---

## Method

```
pre VV/VH (2020-04-23) ─┐
                         ├─ Lee filter 5×5 (linear power, ENL 4.4) ─ ΔVV = post − pre (dB)
post VV/VH (2020-05-05) ─┘
                                        │
    likely new flood = ΔVV < −3 dB  AND  post VV < −15 dB
                       AND NOT permanent water  AND inside the pilot boundary
                                        │
           remove patches < 0.5 ha (50 px, 8-connected)  →  new_flood_mask
                                        │
   confidence: high = VH also dropped (ΔVH < −3 dB) · medium = VV only · uncertain = within 0.5 dB of a threshold
                                        │
   × cropland mask → ha   × OSM roads (clip, by class) → km   → priority scoring → 12 locations
```

**Why a directional rule.** Calm open water reflects the radar pulse away from the satellite, so new
water appears as a backscatter **drop** to a very dark level. The rule needs both: a drop (change since
before the event) and a dark post-event surface (it is water now). A rule using the absolute change
`|ΔVV|` also picks up the drained reservoir margins, where backscatter **rose** as the water left. On this
pack it flags 34,708 ha, including 849 ha of permanent water and 4 false positives on the sample.

**Reservoir drawdown.** The breach lowered the Sardoba reservoir. Inside the permanent-water mask,
584 ha show a backscatter rise > 3 dB. This is reported as a diagnostic layer (`reservoir_rise`) and is
never counted as flooding. The permanent-water mask (JRC ≥ 80 % or WorldCover 80) removes every
reservoir pixel from the totals: **0 ha** of new flood lies inside it.

**Projected CRS.** Every area and length is computed in EPSG:32642 (UTM 42N) on the pack's 10 m grid
(1 px = 0.01 ha). The flood polygons and the raster mask agree to 0.0 %. Web layers are reprojected to
EPSG:3857 for display only.

**Priority scoring.** Candidates are exposed road segments, cropland blocks and flood edges next to
built-up land. Score = 0.35 × road class + 0.25 × flood share within 500 m + 0.20 × built-up within 300 m
+ 0.20 × confidence, plus an isolation bonus for crossings on every route out of a settlement. Selection keeps locations ≥ 500 m apart, at most one per OSM way and two per road
name, with a type mix (roads, cropland, settlement edges), so the list is not twelve points on one road.
Every row carries a plain-language reason.

### Parameters and why

| Parameter | Value | Reason |
|---|---|---|
| Lee window | 5×5 | 3×3 leaves speckle (7/9 dev points); 7×7 gives nearly the same area (−0.2 %) but blurs field edges |
| ENL | 4.4 | nominal value of the Sentinel-1 IW GRD high-resolution product; the resampled RTC pack is closer to 5–6, which only makes the filter smooth slightly less |
| ΔVV threshold | −3 dB | standard change-detection value (Twele et al. 2016; Clement et al. 2018); −4 dB loses a dev point |
| post-VV water level | −15 dB | open water in C-band VV is typically < −15 dB; flat terrain, no radar shadow |
| Minimum mapping unit | 50 px = 0.5 ha | removes speckle islands (188 ha); 0.2–1.0 ha changes the total by < 2 % |
| VH agreement | ΔVH < −3 dB | used only for confidence, not detection; 78.2 % of flood pixels are in the *high* class (VH agrees and VV is not near the threshold); ΔVH < −3 dB alone holds for 83.2 % |

### Sensitivity and honesty statement

Ten development points cannot tell neighbouring threshold settings apart: **6 of the 9 grid cells score
8/9**. The final choice therefore rests on physical reasoning and conservatism, and we report the full
range instead of a single "best" number. The 36 validation points were **never** used to choose any
parameter — `hydro/validate.py::score_dev` is the only scorer used for tuning.

| ΔVV \ post VV | −14 dB | −15 dB | −16 dB |
|---|---:|---:|---:|
| −2 dB | 11,815.5 (8/9) | 10,713.1 (8/9) | 9,232.8 (8/9) |
| **−3 dB** | 11,239.1 (8/9) | **10,339.1 (8/9)** | 9,000.0 (8/9) |
| −4 dB | 10,067.9 (7/9) | 9,446.5 (7/9) | 8,381.5 (7/9) |

Lee 3×3 → 10,169.7 ha (7/9) · 7×7 → 10,315.9 ha (8/9). MMU 0 / 0.2 / 1.0 ha → 10,527.1 / 10,442.8 / 10,184.4 ha.

### Baselines

| Method | Area (ha) | In permanent water (ha) | Dev | Validation (correct / FP / missed / non-flooded / uncertain) |
|---|---:|---:|---:|---|
| **Toshqin** (directional, masked) | **10,339.1** | **0** | 8/9 | 10 / **0** / 4 / 14 / 8 |
| Single date (post VV < −15 dB) | 11,243.2 | 0 | 8/9 | 10 / 0 / 4 / 14 / 8 |
| Undirected (\|ΔVV\| > 3 dB, no mask) | 34,707.7 | 849.0 | 5/9 | 11 / 4 / 3 / 10 / 8 |
| Otsu threshold on post VV (−12.26 dB) | 12,240.7 | 0 | 8/9 | 10 / 1 / 4 / 13 / 8 |

Validation counts in this table are shown for diagnosis only. The rule and its thresholds were fixed
before any of them was computed (see the history of `hydro/config.py`); only the development points
enter the sensitivity grid.

**Scene-derived thresholds as a cross-check** (`outputs/otsu_crosscheck.csv`). Otsu's method on the
ΔVV and post-VV histograms of the eligible area gives −1.39 dB and −11.97 dB; with those the same rule
maps 14,206 ha (dev 8/9). Our fixed −3 dB / −15 dB sit on the conservative side of both, by design:
−3 dB is a halving of returned power and −15 dB gamma0 (about −15.6 to −16.6 dB sigma0 across the swath)
is at the dark end of the open-water range in the literature (UN-SPIDER's SNAP practice uses about
−16.5 dB sigma0). The frozen map is therefore a **lower-bound, high-precision** extent: 0 false
positives on the sample, and misses where water is shallow, vegetated or already receding.

The single-date map scores the same on the sample, but it adds 904 ha where backscatter changed by
less than 3 dB. Half of that area was already water-dark (< −15 dB) **before** the breach, and a third
became brighter. A single image cannot tell new water from surfaces that were always dark, and the
36-point sample is too small to show the difference.

---

## Sample check — what the errors tell us

The 36 points are sampled at the nearest 10 m pixel of the final mask.

With 28 points that have a definite label, the counts carry wide intervals (Wilson, 95 %):
detected 10 of 14 flooded points → 45–88 %; 0 of 14 dry points flagged → a false-positive rate
anywhere from 0 to 22 % is still compatible; 24 of 28 correct → 69–94 %. The sample supports
"no sign of false alarms, clear omissions", not an accuracy figure.

- **Missed flooding (4):** VAL-04 and VAL-06 show a backscatter **rise** (+5.0 and +1.1 dB). This fits
  flooded vegetation, where double-bounce between water and stems brightens the signal. VAL-07 shows no
  change (−0.1 dB): the water may have receded between the 4 May optical reference and the 5 May radar
  pass. VAL-13 has a VH drop, but VV dropped only 1.6 dB (shallow or receding water).
- **False positives (0):** none on the sample. Wet irrigated soil could cause false positives elsewhere.
- **Uncertain (8):** the reference label itself is uncertain. The map output is reported for each point,
  but these points are not counted as correct or wrong.

Every row of `outputs/validation_results.csv` contains the dB values, confidence and a plain-language note.

**Are the errors caused by our preprocessing?** No. The independent Earth Engine chain (sigma0 →
gamma0, boxcar instead of Lee; see *Flood recession*) gives exactly the same sample check on 5 May —
10 / 0 / 4 / 14 / 8, with the same four missed points. None of the four is wet on 11, 17 or 29 May
either. The misses come from the physics of the scene (flooded vegetation brightening the signal,
water receding before the radar pass), not from a filter or threshold choice, and no rule on this
image pair can recover them without also mapping brightening as water.

### Sources of uncertainty

| Source | Effect on this map |
|---|---|
| Flooded vegetation (double-bounce) | water under crops or trees appears **brighter** → missed (VAL-04, VAL-06); strong-rise candidates mapped as context |
| Timing: post image 4 days after the breach | shows conditions on 5 May, not the peak extent; receding water is missed (VAL-07). MODIS on 3 May sees ×1.07 in its clear part |
| Wet soil after rain / irrigation | 37 mm of rain fell between the images; wet soil darkens radar → possible false positives. The −15 dB open-water level rejects most of it (none on the sample) |
| Smooth surfaces (runways, asphalt, bare fields) | dark before and after → excluded by the change term |
| Radar shadow / layover | negligible: the Syrdarya plain is flat |
| Built-up areas | double-bounce hides water between buildings → built-up exposure is a lower bound; SLC coherence maps 437 ha of candidates (context) |
| OSM roads are current, not 2020 | road totals are **indicative** |
| 10 m WorldCover classes | cropland edges ± 1 pixel |

---

## Data Context

| Layer | Date / version | Matches the event? | Known gaps |
|---|---|---|---|
| Sentinel-1A pre | 2020-04-23 01:30 UTC, rel. orbit 151 desc. | yes, 8 days before | NoData 0 % |
| Sentinel-1A post | 2020-05-05 01:30 UTC, same geometry | 4 days after the breach — not peak extent | NoData 0 % |
| Permanent water | JRC GSW 2020 + ESA WorldCover 2020 | yes | JRC alone misses the newly filled reservoir; WorldCover added |
| Cropland | ESA WorldCover 2020 v100 | yes (same year) | 10 m classification errors |
| Roads | OpenStreetMap (current extract) | **no** — later than May 2020 → totals *indicative* | network doubled since 2020; date-matched totals from OSM on 2020-05-01 reported alongside |
| Roads (check) | OpenStreetMap on 2020-05-01 (Overpass date query) | yes | 2020 mapping was sparser; rural tracks largely missing |
| Settlements | OpenStreetMap `place` nodes (current), pilot boundary + 5 km | no (current OSM) | points, not outlines; 52 places, 27 inside the boundary |
| Validation reference | Sentinel-2 L2A 2020-04-19 / 2020-05-04 | 1 day before the radar pass | labels not expert-verified |
| Sentinel-1 availability | 22 IW passes, 15 Mar – 15 Jun 2020 | first pass after the breach is the pack's 5 May image | **no image on 1–4 May**: the peak extent was never observable by Sentinel-1 |
| Sentinel-1 coherence (context) | SLC pairs 11–23 Apr and 23 Apr – 5 May 2020, NASA ASF HyP3 (GAMMA), 40 m | the co-event pair spans the breach and the 2 May peak | 96.5 % of the area valid; crops decorrelate anyway, so only built-up land is mapped |
| Optical water (context) | MODIS Terra 2–4 May; Landsat 7 7 May, Landsat 8 8 May 2020 (Earth Engine) | the only images between the breach and the radar pass (MODIS) | clouds: 26 / 21 / 9 / 27 / 55 % clear; MODIS pixels 250 m; Landsat 7 scan gaps |
| District boundaries | OCHA ROCCA 2020 via geoBoundaries gbOpen UZB ADM2 | yes (2020 edition) | simplified lines: the split near a boundary is approximate, the totals are exact |
| Population (context) | GHS-POP R2023A, epoch 2020, 100 m (JRC, Earth Engine) | yes (2020 epoch) | modelled residential population, not people present on 5 May; reported as a range |
| Rainfall (context) | NASA GPM IMERG V07, pilot-boundary mean | 37.4 mm between the two images (25.3 mm before the breach, 12.1 mm after); 0.1 mm the week before | wet soil can darken radar without standing water |

**Independence.** Detection uses Sentinel-1 only. Sentinel-2 (2020-04-19, 2020-05-04) is not used
anywhere in the method, so the 36-point sample check is independent of it.

---

## Run it

### 1. Get the data pack (not in this repository)

Download `uzspace_ch1_sardoba_flood_pack.zip` (~88 MB) from the **Challenge 1 Local Data Pack**
Google Drive folder (also distributed via hackathon.uzspace.uz) and unzip it anywhere, e.g. next to
this repository:

```
parent/
├── hydrolitics/                          ← this repository
└── uzspace_ch1_sardoba_flood_pack/       ← 01_aoi, 02_sar, 03_water, 04_exposure, 05_validation, 06_templates
```

The pack is in `.gitignore` and is never committed.

### 2. Install and run (tested on Python 3.14, CPU only, offline)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python run_pack.py --pack ../uzspace_ch1_sardoba_flood_pack --out outputs --web
python scripts/check_outputs.py outputs --pack ../uzspace_ch1_sardoba_flood_pack --text README.md outputs/web
python server.py --pack ../uzspace_ch1_sardoba_flood_pack      # → http://127.0.0.1:8000
```

Unit tests (synthetic scenes, no data pack):

```bash
pip install -r requirements-dev.txt && python -m pytest -q      # 31 tests, < 2 s
```

They pin the behaviour that matters: new water is detected and VH sets confidence, wet soil and
already-dark surfaces are not flood, reservoir drawdown never counts, small patches are removed, the
five sample-check categories are exact, and the settlement-access graph handles boundary exits,
1 m snapping, short crossings and unreachable roads.

`--skip-sensitivity` gives a faster re-run and reuses the saved sensitivity tables.
`check_outputs.py` runs 43 checks: template order, 36 rows, category sums, totals consistent across
files, CRS, priority schema and spacing, and forbidden wording. It exits non-zero on any failure.

**Runtime** (Intel Core i5-1035G1 laptop, 8 threads, no GPU, no internet):

| Stage | s |
|---|---:|
| load pack | 0.9 |
| Lee filter (4 bands) | 3.4 |
| flood mask + vectorise | 2.4 |
| exposure (cropland, roads) | 2.1 |
| sensitivity grid + baselines + Otsu cross-check | 13.4 |
| settlement access (road graph, 3 sensitivity variants) | 17.8 |
| priority + reports + context layers | ≈ 4 |
| web export (`--web`) | ≈ 7 |
| **total** | **≈ 51** with `--web` (≈ 37 with `--skip-sensitivity`) |

### 3. Live API (expert input)

`server.py --pack` loads the pack once and answers:

| Endpoint | What it does | Latency |
|---|---|---|
| `GET /api/point?lat=&lon=` | dB values, each rule check ✓/✗, confidence and a verdict for any pixel | ~50 ms |
| `POST /api/aoi` | the four numbers + roads by class for any drawn polygon | ~0.1 s |
| `POST /api/run` | re-run with other ΔVV / post-VV / MMU / Lee values → numbers, dev score, map overlay | 3–6 s, then cached |
| `GET /api/export/<file>` | priority CSV/GeoJSON, summary, validation, roads by class, flood GeoJSON | — |

`GET /` shows a small status page with the headline numbers, the endpoints and the downloads.
What-if results are labelled as such and never overwrite `outputs/`. Full schemas: [FRONTEND_CONTRACT.md](FRONTEND_CONTRACT.md).

---

## Outputs

| File | Content |
|---|---|
| `outputs/summary_metrics.csv` | the 9 template metrics, in template order |
| `outputs/exposed_roads_by_class.csv` | `highway, is_drivable, exposed_km` — all 15 classes |
| `outputs/validation_results.csv` | 36 rows: `point_id, suggested_label, model_output, category` + evidence |
| `outputs/priority_locations.csv` / `.geojson` | 12 locations in the template schema (+ score) |
| `outputs/new_flood_extent.gpkg` | 604 flood polygons, EPSG:32642 |
| `outputs/exposed_roads.gpkg` | road segments inside the footprint, EPSG:32642 |
| `outputs/exposed_cropland.tif` | binary, EPSG:32642, 10 m (255 = outside AOI) |
| `outputs/new_flood_mask.tif`, `flood_confidence.tif` | raster mask and confidence (1 uncertain, 2 medium, 3 high) |
| `outputs/otsu_crosscheck.csv` | the rule with scene-derived (Otsu) thresholds, as a cross-check |
| `outputs/flood_timeline.csv` | water by the same rule on 5, 11, 17 and 29 May (context, Earth Engine) |
| `outputs/optical_context.csv` | MODIS (2–4 May) and Landsat (7–8 May) water vs the radar map, inside clear sky (context) |
| `outputs/coherence_built_up.csv`, `coherence_candidates.tif` | built-up coherence loss by distance to the flood, and the candidate mask (context, never counted) |
| `outputs/rise_candidates.csv`, `rise_candidates.tif` | strong radar brightening next to the flood: 1 vegetation, 2 built-up (context, never counted) |
| `outputs/settlement_access.csv`, `settlement_access_crossings.geojson` | status of each OSM settlement and the flooded crossings that isolate it |
| `outputs/district_exposure.csv` | the official figures split by district, plus modelled residents (context); rows add up to the totals |
| `outputs/road_exposure_osm_20200501.csv` | exposed km by class: pack roads vs OSM on the breach date |
| `outputs/sensitivity_*.csv`, `baseline_comparison.csv`, `dev_results.csv`, `extra_metrics.csv`, `run_info.json` | evidence behind the numbers |
| `outputs/web/` | dashboard layers (PNG + corners), GeoJSON and JSON documents |

## Repository layout

```
hydro/
  config.py       frozen parameters, event metadata, pack layout
  io.py           load + validate the pack on one 10 m grid
  sar.py          Lee filter (linear power)
  flood.py        directional change rule, MMU, confidence, reservoir diagnostics
  vectorize.py    mask → polygons (area check)
  exposure.py     cropland ha, road clipping by class
  validate.py     5-category sample check; dev-only scorer
  sensitivity.py  threshold / filter / MMU grids (dev points only)
  baselines.py    single-date, undirected, Otsu
  priority.py     candidate scoring and diverse selection
  network.py      settlement access: road graph, boundary exits, isolating crossings
  timeline.py     flood recession from later Sentinel-1 passes (context)
  optical.py      MODIS / Landsat water vs the radar map (context)
  rise.py         strong backscatter rise next to the flood: possible hidden water (context)
  coherence.py    Sentinel-1 SLC coherence loss on built-up land (context)
  report.py       template CSVs, GeoPackages, GeoTIFFs, run_info
  webexport.py    dashboard layers
  live.py         in-memory engine for the live API
run_pack.py       one-command pipeline
server.py         status page + data + live API (Python standard library)
web/index.html    API status page (the dashboard at https://uzspace.e-investment.uz is a separate frontend that reads outputs/)
scripts/check_outputs.py   submission checker
scripts/fetch_osm_snapshot.py   OSM roads as of a given date (run once, online)
scripts/fetch_osm_places.py     OSM settlement points (run once, online)
scripts/fetch_event_context.py  Sentinel-1 pass list + GPM rainfall via Earth Engine (run once, online)
scripts/fetch_flood_timeline.py same rule on later Sentinel-1 passes via Earth Engine (run once, online)
scripts/fetch_optical_context.py MODIS and Landsat water maps around the event via Earth Engine (run once, online)
scripts/fetch_coherence.py      Sentinel-1 SLC coherence from NASA ASF HyP3 (run once, online, free Earthdata account)
tests/          unit tests on synthetic scenes (pytest)
```

---

## Team

**Team E-Investment** · Challenge 1: Flood Impact Analysis

| Member | Role |
|---|---|
| Muhammadxon Toshpoʻlatov ([@Muhammadxon2oo7](https://github.com/Muhammadxon2oo7)) | Team leader, frontend developer: web dashboard, map and information design, EN/UZ/RU, adapter from these outputs to the web bundle |
| Muhammadalixon Qodirov ([@Muhammadalixon-Qodirov](https://github.com/Muhammadalixon-Qodirov)) | AI/ML engineer: flood model, analysis pipeline, priority ranking, settlement access, live API (this repository) |
| Xojiakbar Nozimjonov | Data analyst: data checks, validation and sample-check analysis, figures and limitations |

## AI disclosure

We used Claude (Anthropic) as a coding assistant to write and review the analysis code, the checker and
the documentation. The team chose the method, the parameters and the trade-offs, reviewed every
result against the data, and can explain and re-derive each number. Parameters were tuned on the
10 development points only. No AI model makes any detection decision: the flood map comes from the
transparent rule above.

| Part | Built before the hackathon | Built during the hackathon |
|---|---|---|
| Flood model, exposure, validation, priority, reports (`hydro/`, `run_pack.py`) | — | all |
| Live API and server (`server.py`, `hydro/live.py`) | — | all |
| Submission checker (`scripts/`) | — | all |
| Status page (`web/`) | — | all |
| Dashboard (<https://uzspace.e-investment.uz>, Next.js, separate repository) | — | all |

The full commit history is public in this repository.

## How this compares with published figures

No published map gives a flooded area for this boundary and date, so there is nothing to match
exactly. The numbers below set the scale.

| Figure | What it measures | Source |
|---|---|---|
| **10,339 ha** | open water on 5 May, pilot boundary only, 4 days after the breach | this work |
| 8,700 ha of sown land | Oqoltin district alone, cumulative | President of Uzbekistan, 15 May 2020 |
| ≈ 20,000 ha of agricultural land | three Uzbek districts, cumulative, official damage assessment | President of Uzbekistan, 15 May 2020 |
| 32,381 ha (30,718 ha cropland) | same three districts, cumulative | Ministry of Emergency Situations, via CAWater-Info Yearbook 2020 |
| > 35,000 ha, "almost 300 km²" | both countries | press; Geneva Water Hub (2020) |

Our figure is a snapshot of open water inside a sub-area, during recession: MODIS analyses put the
maximum spread on 2 May (CSSTEAP via UN-SPIDER), and water crossed into Kazakhstan by 3 May (Xie et
al., 2022). Official totals are cumulative, cover whole districts and come from an official damage assessment. A third
to a half of them is the expected order of magnitude, and it is what we find. The same reasoning
applies to roads (official assessment: 828 km; ours: 75 km inside the 5 May open-water footprint).

Published work on this event confirms the two blind spots we measure above. Tavus et al. (2021, 2022)
found flooded vegetation "not separable in SAR data" alone on Sardoba and needed Sentinel-2 fusion;
their pre/post pair mixes ascending and descending orbits, while this pack uses one orbit (151).

**Terrain plausibility** (`scripts/fetch_terrain_check.py`, `data/terrain_check.json`). The brief
suggests a HAND filter for elevated false positives. On this plain it removes nothing: 0.1 % of flood
pixels lie more than 5 m above the nearest drainage (MERIT Hydro), against 0.4 % of the rest. Elevation
does carry signal: the mapped water sits in the low ground (median 264.6 m, Copernicus DEM GLO-30)
while the rest of the area has a median of 272.8 m. We therefore report the check and apply no
terrain mask.

## References

- UN-SPIDER. Recommended Practice: flood mapping and damage assessment using Sentinel-1 SAR data in
  Google Earth Engine; Recommended Practice: radar-based flood mapping (SNAP).
- Chini, M., Hostache, R., Giustarini, L., Matgen, P. (2017). A hierarchical split-based approach for
  parametric thresholding of SAR images. *IEEE TGRS*, 55(12).
- Chini, M. et al. (2019). Sentinel-1 InSAR coherence to detect floodwater in urban areas. *Remote Sensing*, 11(2), 107.
- Grimaldi, S. et al. (2020). Flood mapping under vegetation using single SAR acquisitions. *Remote Sensing of Environment*, 237.
- Nigro, J. et al. (2014). NASA/DFO MODIS near real-time global flood mapping product evaluation.
- Tavus, B., Kocaman, S., Gokceoglu, C. (2021). Flood mapping using Sentinel-1 and Sentinel-2 data and
  machine learning: the Sardoba dam failure. *ISPRS Archives*, XLIII-B3; and (2022) *Science of the Total Environment*, 816, 151585.
- Xie, L. et al. (2022). The 2020 Sardoba dam failure seen by InSAR. *Int. J. Applied Earth Observation and Geoinformation*, 111, 102849.
- Petricola, S. et al. (2022). Assessing road criticality and loss of healthcare accessibility during floods
  (OpenStreetMap). *International Journal of Health Geographics*, 21.
- Olofsson, P. et al. (2014). Good practices for estimating area and assessing accuracy of land change. *Remote Sensing of Environment*, 148.
- Pekel, J.-F. et al. (2016). High-resolution mapping of global surface water. *Nature*, 540.

- Twele, A., Cao, W., Plank, S., Martinis, S. (2016). Sentinel-1-based flood mapping: a fully automated
  processing chain. *International Journal of Remote Sensing*, 37(13).
- Clement, M. A., Kilsby, C. G., Moore, P. (2018). Multi-temporal synthetic aperture radar flood mapping
  using change detection. *Journal of Flood Risk Management*, 11(2).
- Lee, J.-S. (1980). Digital image enhancement and noise filtering by use of local statistics.
  *IEEE TPAMI*, 2(2).

## Attribution

Contains modified Copernicus Sentinel data [2020]. ESA WorldCover 2020 v100 (CC BY 4.0).
EC JRC / Google Global Surface Water (Pekel et al., 2016). Road and place data © OpenStreetMap contributors (ODbL).
Rainfall: NASA GPM IMERG V07.
District boundaries: OCHA ROCCA 2020 via geoBoundaries (CC BY 3.0 IGO). Population: GHS-POP R2023A,
European Commission JRC (CC BY 4.0).

Code: MIT License (see [LICENSE](LICENSE)); data keep their own licenses.
