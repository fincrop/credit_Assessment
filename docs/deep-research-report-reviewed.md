# Deep research report: corrected, checked against the code, and turned into a design

**As of:** 9 Dec 2026 (revised the same day with the owner's decisions: sections 2 item 7, 4, 6.2 S11–S12, 6.4, 6.5, 8, 9; with a review of the rewritten report: section 10; with the shared boundary check: 6.6; and with the build plan and console mapping: section 11)
**Status:** the reference design (owner, 9 Dec 2026). `docs/deep-research-report.md` is outside input only. No code changes until the owner has finished reviewing.
**Reviews:** `docs/deep-research-report.md` (left unchanged for reference)
**Method:** each claim in the report was checked against the repo (component layout of 26 Nov 2026), the owner brief (`CLAUDE.md`), the 1 Dec 2026 testing-farm runs, and fresh web sources (listed at the end).
**Authority:** where this file and `CLAUDE.md` differ, `CLAUDE.md` wins. Nothing here changes a decision marked DECIDED.

---

## 1. Verdict in one page

The report never saw the code. Its section 1 says so: *"we cannot specify exact file names or function statuses"*. So its "baseline" column describes a generic NDVI-plus-rules prototype. That is not this pipeline.

| Report's view of the baseline | What the repo actually does |
|---|---|
| "Mostly NDVI and static rules" | 7 optical indices per pixel in the raster engine, 15 in the credit path, plus Sentinel-1 VV/VH/RVI per orbit |
| "No smoothing" | Weighted Whittaker with an upper envelope (Atzberger & Eilers 2011) |
| "Fixed offsets from sowing date" | Sowing **posterior** (onset prior × curve-fit × radar emergence, robust likelihood, P10–P90, `insufficient_evidence` refusal) |
| "No phenology" | TIMESAT amplitude-fraction SOS/EOS with a bare-soil precondition, plus a double-logistic shape-model fit (Sakamoto 2005, Beck 2006) that also checks the crop |
| "No uncertainty" | P10–P90 everywhere, `low_resolution`, pixel-budget classes, readiness L0–L4, confidence gate in the risk index |
| "Likely no SPI or drought index" | SPI/SPEI-like standardisation, dry spells, GDD, heat days, Hargreaves PET and onset in the credit path |
| "No SAR or thermal" | S1 per orbit in sowing, gap-fill and stress; Landsat `ST_B10` and MODIS LST in the older point engine |
| "Re-downloads scenes every run" | Per-scene cache per village grid, mirrored to the Supabase bucket; a rerun reads disk |
| "Pest patterns from NDVI dips" | Deliberately **never** names pests. Stage × weather risk **windows** from cited rule packs |
| "Lacks tests" | About 840 tests across the components (baseline in `CLAUDE.md` §10) |

**What is still worth taking from the report:**
- its insistence on honesty ("indices are indicators, not diagnoses");
- SPI from a long rainfall record;
- crop-model or radiation-use-efficiency (RUE) yield as a *second* estimator;
- a structured validation plan;
- the ESG layer.

Most of these already exist in some form. Section 5 says which to adopt, adapt or drop.

**What the report missed entirely:**
- AgriBegri's business split (we supply signals, they own advice);
- the Knowledge Library and readiness levels;
- the village-cohort reference frame;
- small-plot pixel classes;
- Saurashtra rabi crops (cumin, castor);
- the data-licence traps (IMD, Open-Meteo, GEE commercial use);
- India's own label sources (AgriStack Digital Crop Survey, PMFBY YES-TECH, CROPIC).

---

## 2. Corrections to the report's audit (section 1 of the report)

| # | Report says | Correct statement | Where |
|---|---|---|---|
| A1 | Uses Sentinel-2 and weather for a "rule-based credit score" | The credit engine is an **agronomic risk index 0–100**: four weighted sub-indices (land use 30, vigour 25, stability 20, weather 25), a data-confidence **gate** (0.6–1.0, with viability and land-cover penalties), and reason codes. It deliberately gives **no rupee limit** | `credit_assessment/assessment/risk_index_engine.py` |
| A2 | "Probably NDVI/EVI from cloud-free composites" | Per-scene pixel stacks, not composites. Masks are Cloud Score+ `cs_cdf ≥ 0.6` plus SCL classes. Landsat 8/9 is **cross-calibrated to S2 on the village's own same-day pairs** | `raster/fetch.py`, `raster/indices.py` |
| A3 | "Crop cycles imply calendar logic" | Cycle detection (credit), a sowing posterior and harvest window (Farm line), and pick schedules for multi-pick cotton, all read from the Knowledge Library with a fallback chain | `crop_analysis/crop_cycle_detector.py`, `raster/sowing.py`, `raster/knowledge.py`, `fi_core.knowledge` |
| A4 | "Likely IMD or ERA5 rainfall" | CHIRPS, ERA5-Land, IMERG and NASA POWER at village level, then Open-Meteo as the last fallback and for the 16-day forecast. IMD is an optional `imdlib` hook | `raster/fetch.py`, `data_acquisition/weather_analyzer.py`, `open_meteo.py` |
| A5 | "No ML" | There are classifiers (`tier1_mh_v1`, `fused_v3`) and a region guard that **abstains** outside its training support. Crop labels are soft context | `common/models/`, `crop_analysis/region_guard.py` |
| A6 | "Separate monitoring and classification services" | One FastAPI gateway with one router per component. Five components: AgriStack, Credit, Classification & Monitoring, Farm Monitoring, ESG & Carbon | `backend/app.py`, `CLAUDE.md` §4.15 |
| A7 | "No clear separation of concerns" | Science is shared (`common/`, `fi_core`), knowledge is data (`fi_knowledge`), storage sits behind an interface (`fi_platform.storage`, Mongo or Supabase Postgres) | `CLAUDE.md` §4 |
| A8 | "No uncertainty quantification" | See the table in section 1 above | — |
| A9 | "No ESG" (implied; ESG proposed as new) | An `esg_carbon` component exists: EUDR checks, VM0051 rice, VM0047 trees with control-plot matching, residue burning (dNBR + FIRMS), climate risk | `backend/esg_carbon/` |

**Real weaknesses the report could not see** (from the code; section 6 builds on these):

1. **The soil-water bucket is a Deccan constant.** AWC is fixed at 150 mm (vertisol) and Kc at 0.8 for every crop and stage. This breaks the "no region constants in code" rule, and it is wrong for shallow Saurashtra soils and for rabi crops. `raster/stress.py: water_balance`.
2. **The yield reproductive windows are a module constant.** They are keyed to Marathwada crops. Groundnut, castor, cumin, wheat and gram fall back to the default (40–110 DAS). `raster/yield_index.py: REPRODUCTIVE_WINDOW`.
3. **The village normal is kharif-only.** It covers May–Dec, is aligned on monsoon onset, and has hard-coded years 2019–2025. Rabi villages (cumin, wheat, gram) have no normal. `raster/village_normal.py`.
4. **The village baseline carries no village weather and no rainfall standardisation.** SPI exists only in the credit path. WP6 status note in `CLAUDE.md`.
5. **Two monitoring engines live side by side.** The older point engine (`src/pipeline.py`, `observe.py`, `nitrogen.py`, `yield_model.py`, with MODIS/Landsat LST) is still wired to the classification API. The raster engine is the Farm line base. Science is duplicated (guardrail: "don't duplicate science"). Section 6.5 has the retirement plan.
6. **The raster engine has no heat signal on the crop.** Heat appears only as forecast alerts (≥40 °C) and in credit heat days. No stage-aware heat or cold rule is evaluated on observed weather.
7. **The credit score counts canopy moisture in two sub-indices.** LSWI and NDMI are the same formula on S2 (B8, B11; `satellite_collector.py` ~1119 and ~1127).
   - NDMI carries 20% of the biomass index (CVI = 0.5·NDVI + 0.3·EVI + 0.2·NDMI), which feeds **vigour**. `performance_analyzer.py` ~456, ~1294.
   - LSWI drives the water-stress events, which feed **stability & stress**. `performance_analyzer.py` ~809.
   - So one dry spell lowers two pillars. *Corrected 9 Dec:* the first version of this note said the credit path "counts one signal twice" and proposed removing LSWI. That is wrong as a fix. The trained classifier `tier1_mh_v1` uses `LSWI_mean` as an input feature (`crop_detector.py` ~80), so the band cannot be removed without retraining. The fix is in section 6.2, S11.
8. **Validation is empty.** Reference templates are header-only, and no crop or zone has reached L4. The 1 Dec testing-farm run shows sowing corrections of about 22 days on declared dates. That is useful, but it is not a measured accuracy.

---

## 3. Factual errors in the report's science and data sections

| # | Report says | Correct | Impact if left in |
|---|---|---|---|
| F1 | Sentinel-2 "5-day revisit (with Sentinel-3B)" | The 5-day revisit comes from **S2A + S2B**. S2C took over from S2A on 21 Jan 2025, and S2A stayed in an extended campaign from 13 Mar 2025, giving about 3-day revisit while it lasts. Sentinel-3 is a different mission | Under-states the looks available; check whether the S2A extension is still running |
| F2 | Sentinel-1 "12-day, combine A/B for 6-day" | S1B failed in Dec 2021. S1C launched Dec 2024 and S1D on 4 Nov 2025. The **6-day repeat was restored on 24 Jun 2026** by S1C + S1D, and S1A ended on 29 Jun 2026 | Kharif 2027 is the first pilot season with a full 6-day radar repeat. Radar sowing and emergence cues get about twice the looks |
| F3 | "Standing water gives high VH backscatter" | Open water is a **specular, low-backscatter** surface (very low VV and VH). Flooded *vegetation* can raise VV by double bounce | The engine already uses the right signs (`WATER_VH_DB = -22`, `WATER_VV_DB = -16` in `raster/stress.py`). Do not copy the report |
| F4 | "NBR rises on vegetation browning" | NBR = (NIR − SWIR2)/(NIR + SWIR2) **falls** as canopy browns or burns. dNBR (pre − post) rises | `esg_carbon/burning.py` uses it correctly |
| F5 | "LSWI (Landsat SWIR version)" | LSWI is (NIR − SWIR1)/(NIR + SWIR1) on any sensor. On S2 (B8, B11) it is numerically NDMI | Explains item 7 in section 2 |
| F6 | "nights above a threshold (POD = photo-oxidation)" | Not a recognised index. High **night temperature** (Tmin) stress is real for rice and wheat grain fill | Drop the term |
| F7 | "WOFOST has been used in India's MARS program" | MARS is the EU JRC crop-yield forecasting system. India's operational chain is FASAL / MNCFC, now with YES-TECH under PMFBY | Misleading precedent |
| F8 | "FAO/Mahalanobis FASAL forecasts" | FASAL is run by MNCFC (Ministry of Agriculture) with ISRO; FAO is not involved | Attribution |
| F9 | "`MapBiomas/IND` if available" | MapBiomas Indonesia exists; there is no MapBiomas India | Dead lead |
| F10 | Repos `tim-breeze/MARS`, `sat-indexes`, `WA_POR` | Could not be found; treat them as non-existent. Real equivalents: PCSE (`ajwdewit/pcse`), Awesome Spectral Indices / `spyndex`, the FAO WaPOR v3 catalog in GEE | Avoid building on fabricated links |
| F11 | "TerraX blog by Dr. Leeth Singh" as main evidence for NDRE | A blog is not evidence. The red-edge vs NDVI saturation argument stands on peer-reviewed work (e.g. Gitelson et al. on red-edge chlorophyll indices; Boiarskii & Hasegawa 2019 is weak) | Cite primary literature in packs |
| F12 | "IMD … available in GEE" (as a free input) | `IMD_RAINFALL` in GEE is **available to non-commercial users only**, and IMD terms bar commercial reproduction without permission | **Licence risk for a paid API.** See section 4 |
| F13 | "WaPOR (dekadal AET 300m–100m)" for India | WaPOR v3 Level 1 (300 m) is global, so it covers India. **Level 2 (100 m) covers Africa and the Near East only** | 300 m is village context, never a parcel value |
| F14 | IMD temperature "1°" only | IMD also publishes 0.5° gridded temperature (check the dataset page); 1° is the older product | Minor |
| F15 | "Unilever uses EE for palm oil", "Regrow" | Plausible industry examples, not evidence for any method choice | Keep only as market context |

---

## 4. What fresh research adds (things the report missed)

**Data and sensors**

1. **Sentinel-1 6-day repeat (S1C + S1D) from 24 Jun 2026.**
   - Radar is the main cue for monsoon sowing (framework doc §6). Kharif 2027 gets about twice the looks.
   - *Action:* keep the per-orbit series. Raise the expected radar-look count in the sowing confidence logic. Re-test `RADAR_LAG` on 2026 data.
2. **Sentinel-2C (and S2A extended).** More clear looks during the monsoon break and rabi. No code change; the cache handles it.
3. **CHIRPS v3** (`UCSB-CHC/CHIRPS/V3/DAILY_RNL` and `DAILY_SAT`, 1981 to near-present, public domain).
   - A long, licence-clean record for **SPI per village** with a 30+ year climatology.
   - The `SAT` daily split uses IMERG Late; `RNL` uses ERA5.
   - *Action:* use v3 for climatology and SPI. Keep v2 only until a parity check passes.
4. **WaPOR v3 L1** (300 m, global, dekadal AETI, 2018 onwards, in GEE).
   - Only a **village or taluka** water-use context (ET anomaly vs normal), useful for ESG water stewardship and the cluster line.
   - Never a parcel value: a 300 m pixel is about 9 ha against 0.4–0.8 ha plots.
5. **AlphaEarth Satellite Embeddings** (`GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL`, 64-d per 10 m pixel per year, 2017 onwards, CC-BY 4.0).
   - Reported to classify crops well from about 150 labels per class.
   - This is the cheapest route to a **Gujarat crop classifier once the first labels arrive** (Cluster line, G13), and to a similarity search for "fields like this one".
   - Limits: annual, so no in-season state, and it is a black box. Use it for **classification and crop-check only, never stress or yield**. CC-BY allows commercial use with attribution; confirm GEE's commercial terms.
6. **Soil water capacity.** SoilGrids or OpenLandMap (in GEE) give texture-based available water at 250 m. In India, the NBSS&LUP soil series and Soil Health Card data are better where obtainable.
   - *Action:* replace the fixed 150 mm AWC with a village value from the soil layer, falling back to a pack value.

**India label and market sources**

7. **AgriStack Digital Crop Survey (DCS).**
   - A plot-wise crop record every season. Kharif 2025 reached 604 districts and over 28.5 crore plots.
   - Gujarat runs statewide DCS: about 1 crore plots across 33 districts in rabi 2024-25, and a 45-day kharif 2026 survey from 15 Aug.
   - This is a **potential source of thousands of Saurashtra crop labels per season** for the Cluster line and for the crop check. It is reached through AgriStack, which we already integrate.
   - *Action:* ask AgriBegri or the state about API or consented access. Treat DCS labels as *noisy* (surveyor-entered) and validate them on a blind subsample before training.
8. **PMFBY YES-TECH.**
   - A technology-based yield must carry at least **30% weight** in crop-insurance yield (paddy and wheat from kharif 2023; Madhya Pradesh uses 100%).
   - It validates the market for model-based yield, sets the bar (CCE agreement), and gives a reference method family.
   - **CROPIC** (geo-tagged crop photos) is the government's photo programme, the same idea as our WP9 photo observations.
9. **Gujarat cotton yield from satellite: Cole, Harigaya, Killeen & Krishna (J. Dev. Econ. 2025).**
   - Smallholder cotton in Gujarat, 1,585 farmers.
   - Satellite yield calibrated with OLS was more precise than farmer-reported yield, but simple calibration can bias effect estimates.
   - Directly relevant to yield Stage 2 (`yield_index.calibrate`) and to how far farmer-reported yields can be trusted as labels.
10. **Krishi-DSS (MoA&FW and ISRO, Aug 2024).**
    - National crop condition, drought and soil layers.
    - No public API was found. Watch it as a benchmark and as a possible future source of official crop maps.

**Licence terms and the owner's decisions (9 Dec 2026)**

We are at an early, pre-commercial stage. Free tiers are used for now. Paid plans start when the work becomes commercial.

| Source | Terms | Decision |
|---|---|---|
| IMD gridded rain (GEE `IMD_RAINFALL`, IMD Pune) | Non-commercial; commercial use needs IMD permission | **Kept out of the product** until IMD gives written permission. Use CHIRPS v3 and ERA5. The existing `imdlib` hook stays off (`WEATHER_IMD_ENABLE` false) |
| Open-Meteo | Free API is non-commercial | **Free API for now.** Switch to the paid plan when we go commercial (`OPEN_METEO_API_KEY` in `config.PipelineConfig` is already wired) |
| Google Earth Engine | Commercial use needs a paid plan | **Current (non-commercial) access for now.** Paid plan when we go commercial |
| AlphaEarth embeddings | CC-BY 4.0 | Attribution in outputs and docs |
| CHIRPS v3, ERA5-Land, Sentinel, Landsat | Open (Copernicus or public domain) | Cite |

**Trigger to revisit:** the first paid contract, a paid pilot with AgriBegri, or any revenue from outputs. Whichever comes first, move Open-Meteo and Earth Engine to paid plans before it.

---

## 5. Each suggestion in the report: adopt, adapt, already have, or drop

| Report suggestion | Verdict | Reason and what we do |
|---|---|---|
| NDVI + EVI + SAVI/MSAVI | **Already have** (credit); raster has NDVI | Adding EVI or MSAVI2 to the raster engine gives little at 0.4–0.8 ha. Keep NDVI as the canopy driver; MSAVI2 is optional for early canopy only |
| Red-edge NDRE / CIre for nitrogen | **Already have** (NDRE, CIre per pixel; NDRE z-score in stress typing) | **Adapt:** publish only as "chlorophyll lower than comparable fields", never as N deficiency or a dose. B5 is 20 m, so withhold for `field_scalar` parcels with too few 20 m pixels |
| Whittaker / SG smoothing, GPR gap-fill | **Already have** (Whittaker + envelope; physics-limited gap-fill with radar ≤ 30%) | GPR adds cost without a clear gain at our scale. Drop |
| Robust z-score anomalies | **Already have** (1.4826·MAD vs same-crop cohort aligned on DAS) | Keep. Add the second frame (village normal) for rabi; see design §6.3 |
| Field vs neighbours to localise issues | **Already have** (village cohort is the primary frame, §4.17) | Keep |
| NDMI / LSWI water stress | **Already have** | Count canopy moisture in one credit pillar only (S11). LSWI stays as a classifier input |
| SPI from CHIRPS or IMD | **Adopt** (Farm line) | Village SPI-1 and SPI-3 from CHIRPS v3 (1991–2020 base) in the village baseline (WP6). IMD excluded for licence reasons |
| ET deficit, Kc × ET0 | **Adapt** | Stage-wise FAO-56 Kc from packs, AWC from the soil layer, inside the existing bucket. No WaPOR at parcel level |
| WaPOR AET | **Adapt** | Village or taluka context and ESG water only |
| SMAP / SMOS soil moisture | **Drop** for parcels (9–40 km); ERA5-Land soil moisture is already in observe | — |
| MODIS LST heat / frost | **Adapt** | Stage-aware heat and cold from ERA5-Land Tmax/Tmin as pack rules (cheap, daily, India-wide). LST only as a landscape cue; it already exists in the point engine |
| GDD-driven stages | **Adapt** | Stages already come from DAS bands scaled by the fitted stretch. Add a **GDD clock for rabi** (cumin, wheat, gram are temperature-driven) as a pack option, then compare on labels |
| Harvest readiness from senescence | **Already have** (EOS, harvest crash, pick schedule, window) | Add rabi harvest rules to packs |
| Sentinel-1 for cloud gaps, flood | **Already have** (per orbit; waterlogging class) | Benefit from the 6-day repeat (section 4.1) |
| S1 coherence | **Drop for now** | Needs SLC processing, which is not in GEE; cost is high for the pilot |
| Pest flags from "spotty NDVI dips" | **Drop** | Breaks §4.8. We publish weather × stage risk windows; NDVI anomalies stay "cause unconfirmed" |
| Crop model WOFOST / PCSE | **Defer**, then trial | Cotton, groundnut, wheat and chickpea have WOFOST parameter sets (to confirm in the PCSE crop-parameter repo); cumin and castor do not. Without calibration it adds false precision. Trial it in Phase 3 as one ensemble member against the DES district series |
| RUE / light-use-efficiency yield | **Adopt as the second estimator** | Σ(fAPAR·PAR)·RUE·HI, with fAPAR from NDVI and PAR from ERA5 SSR, values in packs. It is cheap, explainable and gives a signal independent of the cohort percentile |
| District yield anchor | **Already have** (`yield_index`, DES rows) | Fill Rajkot rows only from DES (§8 WP1) |
| Evidence tiers and confidence | **Already have** (readiness, `status: confirmed`, `inferred`, `low_resolution`) | Expose an `evidence` field per alert: satellite / weather / satellite+weather / ground |
| Composites exported to GCS/BigQuery, Pub/Sub | **Drop** | Data must stay in India (ap-south-1); per-scene cache plus Supabase already solve it |
| "Overall crop stress index" (weighted sum) | **Drop** | Breaks §4.17 (three frames are never merged into one score) |
| Validation: 20 fields × strata, crop cuts | **Adopt, made stricter** | Spatially blocked validation, L4 at ≥ 85%, the existing `evaluation/` tooling. See §7 |
| ESG land-use layer | **Already have** (`esg_carbon`) | Add WaPOR water context and the SPI climate-risk feed |
| Endpoints `/fields/{id}/health` etc. | **Already have, different shape** | `/v1/parcels/{id}/state`, `/timeseries`, `/alerts`, `/v1/villages/.../baseline` |
| Textual advice ("consider soil test") | **Drop** | AgriBegri owns wording. We return codes, evidence and caveats |

---

## 6. Final design: what the monitoring science should look like by the kharif 2027 pilot

The skeleton stays as it is (`CLAUDE.md` §4). Changes go inside the existing modules, through packs, and behind the Knowledge Library resolver. Nothing below is region-specific code.

### 6.1 Layers

```text
L0 Observation    S2 (Cloud Score+), Landsat 8/9 (cross-cal), S1 per orbit (6-day), DW/WorldCover masks
                  CHIRPS v3 + ERA5-Land + IMERG + POWER + Open-Meteo (paid)       [unchanged + v3]
                  Soil AWC layer (SoilGrids/OpenLandMap; pack fallback)          [NEW]
L1 Field signal   per-pixel indices -> field-mean on clear looks -> Whittaker     [unchanged]
L2 Field state    sowing posterior, stage (DAS bands x stretch | GDD clock), harvest/picks,
                  soil-water bucket (AWC from soil, Kc by stage from pack)       [bucket NEW]
L3 Interpretation three frames, never merged (§4.17):
                    a) village cohort z-scores (stress type, persistence)        [unchanged]
                    b) village normal: canopy (kharif + rabi) + SPI + bucket     [rabi + SPI NEW]
                    c) intra-field map (field_map only)                          [unchanged]
                  risk windows: stage x weather rules incl. heat/cold by stage   [heat/cold NEW]
L4 Products       state, timeseries, alerts (risk window | weather | stage | stress), baseline,
                  yield = median(cohort percentile on district, RUE x HI) + band [RUE NEW]
                  every value: source level, readiness, evidence tier, versions
```

### 6.2 Changes, each tied to an existing file and work package

| # | Change | Where | WP | Why |
|---|---|---|---|---|
| S1 | Move `REPRODUCTIVE_WINDOW`, the bucket AWC and Kc into packs (`yield.reproductive_das`, `water.kc_by_stage`, `water.awc_mm` default); parity test keeps Marathwada byte-identical | `raster/yield_index.py`, `raster/stress.py`, `fi_knowledge` packs | WP1 | Removes the remaining region constants; groundnut, cumin and castor get real windows |
| S2 | Village AWC from a soil layer, fetched once per grid and cached; pack value as the fallback; output says which was used | `raster/fetch.py` (new small fetch), `stress.water_balance(awc_mm=…)` | WP1/WP6 | Shallow Saurashtra soils dry faster than Deccan vertisols |
| S3 | Village SPI-1 / SPI-3 (gamma fit, 1991–2020 base, CHIRPS v3) and the bucket series in `VillageBaseline` | `village_normal.py` or a sibling `village_weather.py`; `fi_platform.storage.VillageBaseline` | WP6 | Closes the WP6 gap, and gives credit and ESG the same village drought signal |
| S4 | Rabi village normal: season window and alignment from the pack (sowing-window start instead of monsoon onset); years from config, not 2019–2025 literals | `raster/village_normal.py` | WP6 | The 50 rabi test parcels by Apr 2027 need it |
| S5 | Stage-aware heat and cold rules in packs, evaluated on observed and forecast ERA5/Open-Meteo Tmax/Tmin through `fi_core.risk` (e.g. wheat Tmax at grain fill, cumin cold and humid blight weather, cotton boll-stage heat). All `draft` and cited | `fi_knowledge/data/packs/*`, `risk/generic.yaml` | WP8 | The engine has no heat or cold rule on observed weather today |
| S6 | GDD stage clock as a pack option (`stages.clock: gdd`, base temperature, GDD bands) for rabi crops; DAS remains the default | `raster/knowledge.py`, `engine.py` stage lookup | WP1 | Rabi development follows temperature; late-sown wheat otherwise reads wrong |
| S7 | RUE yield estimator: Σ(fAPAR·PAR)·RUE·HI over the observed season, values in packs; published median with the cohort or district estimate; band widens on disagreement | `raster/yield_index.py` | WP7 | A second, independent yield line; still labelled "not field-calibrated" |
| S8 | `evidence` field on every alert and stress call: `weather`, `satellite`, `satellite+weather`, `ground` | `farm_monitoring/state_updater.py`, `fi_platform.storage.Alert` | WP8 | Makes the honesty rule machine-readable for AgriBegri |
| S9 | Sentinel-1 6-day: re-check `RADAR_LAG` and the radar-cue width on 2026 kharif cache data; the sowing confidence counts looks per orbit | `raster/sowing.py`, packs | WP1 (tuning) | Uses the doubled radar repeat |
| S10 | CHIRPS v3 switch, behind a parity check on cached 2024–2026 village series (onset dates must not move by more than 3 days) | `raster/fetch.py`, `weather_analyzer._fetch_chirps` | WP8 | Licence-clean long record |
| S11 | **Approved 9 Dec.** Count canopy moisture once in the credit score. (a) Drop NDMI from the biomass index and keep today's NDVI : EVI ratio, so CVI = **0.625·NDVI + 0.375·EVI** (0.5 and 0.3 rescaled to sum to 1). Vigour then means greenness only, and moisture lives only in the stress pillar. (b) **Re-anchor the CVI scoring thresholds** (`peak/0.75`, `mean/0.55`, active canopy `> 0.30`, `performance_analyzer.py` ~487–507) on the golden fixtures, so the median parcel's vigour score stays where it is. NDMI is lower than NDVI, so dropping it raises every CVI; without re-anchoring, all parcels would gain points for no agronomic reason. (c) Compute NDMI once and expose LSWI as an alias, so `tier1_mh_v1` keeps its `LSWI_mean` input. (d) Record the per-fixture score shift in the change notes | `performance_analyzer.py`, `satellite_collector.py` | WP4 follow-up | Stops one dry spell lowering two pillars. A deliberate golden update |
| S12 | **Approved 9 Dec.** Retire the point engine and keep one monitoring engine. Plan in section 6.5 | `classification_monitoring/crop_monitoring/src/` | WP2 | One science core |
| S18 | **Approved 9 Dec.** Boundary check with sowing cohorts: per-pixel timing inside and just outside each boundary finds wrong boundaries and mixed sowing; monitoring uses the confirmed crop pixels; a corrected boundary is *suggested* for confirmation. **A shared capability** for Farm Monitoring, Classification & Monitoring and ESG (owner, 9 Dec). Section 6.6 | science in `fi_core.boundary` (shared core); records in `fi_platform.storage`; used by `farm_monitoring` (state updater, registry, verify) and `classification_monitoring` (monitoring jobs); one shared console component | WP5 + WP7 | Wrong boundaries silently corrupt every output |

### 6.3 Cluster-line additions (only after labels; Phase 3)

| # | Change | Gate |
|---|---|---|
| C1 | Gujarat crop classifier on **AlphaEarth embeddings + our seasonal features**, trained on WP9 labels and, if obtained, DCS labels | L4 on spatially blocked validation (≥ 85%) before any map ships |
| C2 | Taluka water-use context from WaPOR v3 L1 (ET anomaly vs 2018 onwards) | Context only; never per parcel |
| C3 | WOFOST/PCSE trial for cotton, groundnut and wheat as an ensemble member | Must beat the district anchor on the DES series before use |

### 6.4 What stays out

- Pest or disease **detection** from imagery, nutrient **diagnosis**, fertiliser doses, advice text.
- One merged "overall stress" score. Rupee limits.
- Any parcel value from a sensor coarser than the parcel (MODIS, SMAP, WaPOR, ERA5 cell).
- IMD gridded data in any product path, until IMD gives written permission. Free Open-Meteo and Earth Engine tiers once we are commercial.
- New ML for stress or yield before ≥ 30 labelled records per crop and zone (the existing Stage-2 rule).

### 6.5 Retiring the point engine (S12)

**Is it in use?** Checked 9 Dec 2026:
- `POST /v1/monitor` (`classification_monitoring/api.py` ~393) is a blocking, one-field call into `src.pipeline.run_monitoring`. Nothing in `frontend/app` or `frontend/proxy.ts` calls it.
- `monitoring_runner._engine()` defaults to `raster`. `MONITORING_ENGINE=point` is described in the code as "kept for shadow-mode comparison only", and only `tests/test_monitoring_runner_raster.py` sets it.
- So the point engine has no production caller. It can be retired.

**What the raster engine still borrows from it**, which must move first:

| Borrowed piece | Used by | Move to |
|---|---|---|
| `observe._weather` (village weather: CHIRPS/IMERG buffer, ERA5 buffer, POWER fill) and `observe._merge_open_meteo` | `raster/fetch.py` ~424, `common/tests/test_open_meteo.py` | `raster/weather.py` (new), same behaviour |
| `models.WeatherDay` | weather rows across the engine and tests | `raster/weather.py` |
| `weather.finalize_day` (derived VPD, ET0 and similar per day) | `engine._forecast_weather` ~964 | `raster/weather.py` |
| `library.get_prior`, `library.stage_name` | `engine.py` ~27 | Already mostly served by `fi_core.knowledge`. Route through `raster/knowledge.py`, then drop `library.py` |
| `observe.fetch_field_stacks`, `library.resolve_window` | `monitoring_runner.py` ~259 (point branch only) | Deleted with the point branch |

**Order of work:**
1. Move the four borrowed pieces into the raster package with no change in behaviour. The engine golden file and the Bhojgaon and testing-farm cache runs must be byte-identical.
2. Remove the `MONITORING_ENGINE=point` branch from `monitoring_runner.py` and its test.
3. Retire `POST /v1/monitor`. Either delete it, or answer `410 Gone` pointing to `POST /v1/farm-monitoring/runs` and `/v1/jobs/monitor`. Default: delete, because there is no caller.
4. Delete the point-engine modules: `pipeline.py`, `observe.py` (after step 1), `zones.py`, `state.py`, `stress.py`, `sowing.py`, `progress.py`, `yield_model.py`, `nitrogen.py`, `layers.py`, `synthetic.py`, `library.py`, `models.py` (after step 1), `__main__.py`, and their tests.
5. Update `crop_monitoring_framework.md`. Mark the parts the raster engine does not implement (zones split, daily state model, three-estimator yield) as "design reference, not implemented", so nobody mistakes the document for the code.

**What is lost, and what replaces it:**

| Point-engine capability | Decision |
|---|---|
| Landsat `ST_B10` and MODIS LST as sowing and heat cues | Dropped. Heat and cold come from ERA5 / Open-Meteo stage rules (S5). The LST sowing cue was a landscape hint only |
| Management-zone split (two sowing cohorts in one boundary) | **Kept and extended** into the raster boundary check (S18, §6.6). The old `src/zones.py` thresholds and non-crop rules are moved into the raster package; the module itself is deleted with the point engine |
| Daily state model (RUE biomass between looks) | Its core idea comes back as the RUE yield estimator (S7), on observed looks only |
| Three-estimator yield median | Replaced by S7 plus the district anchor |
| Nitrogen score | Covered by NDRE / CIre cohort z-scores, published as "chlorophyll lower than comparable fields" |

**Done when:** the raster engine imports nothing from the point-engine modules, all suites pass at the 27 Nov baseline counts (less the deleted tests), and the engine golden output is unchanged.

### 6.6 Boundary check with sowing cohorts (S18)

**Why (owner, 9 Dec 2026).**
- Boundaries drawn by field executives and farmers will often be wrong. Common errors: a neighbour's strip included, part of the field left out, a bund or tree line inside, a GPS shift of 5–15 m, or two blocks sown weeks apart.
- A 1-acre plot holds about 42 pixels. A boundary that is 10 m off can swap a quarter of them for another field's.
- Monitoring a wrong footprint gives wrong sowing, stage, stress and yield, with full apparent confidence.
- Once the crop canopy is clearly visible, the pixels show where the field really is. The engine should use that evidence instead of averaging it away.

**A shared capability, not one component's feature (owner, 9 Dec 2026).**
- Boundaries come into the platform from several places: registered parcels (Farm Monitoring), drawn or classified fields (Classification & Monitoring), and ESG project plots, which are registry parcels too.
- The check must work the same way for all of them. It is therefore built once, in the shared layers, following the one-way dependency rule (components → `common`).

| Layer | Where | What it holds | Depends on |
|---|---|---|---|
| **Science** | `common/packages/fi_core/src/fi_core/boundary/` (new) | Pure functions. In: per-pixel clear-look dates and NDVI, weights, radar green-up, Dynamic World labels, the inside and ring masks, and the grid transform. Out: a `BoundaryCheck` result (status, shares, shift, sub-zones) and a suggested polygon. No Earth Engine, no storage, no component imports | `numpy`, `fi_core.knowledge` (thresholds) |
| **Thresholds** | `fi_knowledge` (a `boundary:` block in the generic pack; zone packs may override) | `canopy_visible_das`, cohort gap / share / pixels, ring width, shift range and gain, cut-offs | — |
| **Pixel inputs** | Raster engine (`classification_monitoring/crop_monitoring/src/raster/`), a thin adapter that cuts the per-pixel arrays for each field from the stacks it already holds | Inside + ring pixel series per field | `fi_core.boundary` |
| **Records** | `fi_platform.storage` (new models) | `BoundaryCheck` (one per subject per run; the subject is a parcel or a job field) and `BoundaryVersion` (history: geometry, source, who confirmed, when, from which check). `Parcel` gains `boundary_version` | — |
| **Farm Monitoring** | `farm_monitoring/state_updater.py`, `registry/service.py`, `api.py` | Runs the check on every updater run. Stores it in `ParcelSeasonState.boundary_check`. Monitors `effective_pixels`. Accept / reject creates a `BoundaryVersion` and updates `Parcel.geometry` | `fi_core`, `fi_platform` |
| **Farm Monitoring onboarding** | `POST /v1/parcels/{id}/verify` | Runs the check on the **previous completed season** when a parcel is registered off-season, so a badly drawn boundary is caught on day one, not mid-season | same |
| **Classification & Monitoring** | `classification_monitoring/monitoring_runner.py` (job documents) | The same check per monitored field (drawn, delineated or classified). Results go into the job document and the field map. A suggestion can be turned into a registered parcel with its corrected boundary. For delineated fields it is also a delineation quality signal for the Cluster line | `fi_core` |
| **ESG & Carbon** | `esg_carbon/service.py` | Project plots are registry parcels, so the latest check is shown on the plot requirement matrix (a wrong boundary weakens EUDR, VM0051 and VM0047 evidence) | `fi_platform` |
| **Credit** | — | Not wired now (credit stays frozen until WP9). Later option: a `foreign_area` / `displaced` status lowers the data-confidence gate. Owner decision at that time | — |
| **Console** | `frontend/app/components/boundary/BoundaryReview.tsx` (new, shared) | One review panel (drawn boundary, pixel groups, suggestion; Accept / Reject / Ask farmer). Used by the Farm Monitoring parcel page and the Classification & Monitoring field map. Calls `/v1/*` through the Next API proxy only (console rule) | — |

**API (shared shape):**
- `GET /v1/parcels/{id}/boundary-check`: latest check and history.
- `POST /v1/parcels/{id}/boundary-check/{check_id}/accept` and `/reject` (who and why are recorded).
- `GET /v1/parcels/{id}/boundary-versions`.
- Monitoring jobs carry `boundary_check` per field in the existing job document. `POST /v1/jobs/monitor/{job_id}/fields/{field_id}/register` turns a suggested boundary into a parcel (pending confirmation).

When WP2 moves the raster engine into `fi_core`, the pixel adapter moves with it; nothing else changes.

**Rule that does not change (§4.4).**
- The Farm line never replaces a boundary by itself. The check *suggests*; a person (executive, dealer or farmer) *confirms* in the console.
- A confirmed change becomes a new **boundary version** of the same `parcel_id`, with the old one kept for audit.

**What already exists, so the cost is low:**
- The village grid is fetched with a 100 m pad (`grid.grid_for(pad_m=100)`), so pixels just outside every boundary are already in the cache. No extra Earth Engine calls.
- `phenology.detect` already works per column (per pixel), and `smooth.whittaker` is a banded solver that is cheap per pixel.
- The cohort rules from the old `src/zones.py`: a 21-day gap; each part ≥ 15% and ≥ 12 pixels; non-crop = green all year or bare all season. They move into the raster package (S12) instead of being lost.
- The registry already has a *suggested boundary → confirm* flow for pins (C5).

**Method, per parcel per run (once the crop is visible):**

1. **Gate.** Run only when the canopy is established: past peak, or DAS ≥ the pack's `canopy_visible_das` (default 45). Also require at least 4 clear looks since green-up. Otherwise `status: too_early`.
   - `field_map` parcels (≥ 30 interior pixels) get the full check.
   - `field_scalar` parcels get steps 2–4 and 6 only (no cohort split).
   - `village_context` parcels are skipped.
2. **Per-pixel timing.** Smooth each pixel inside the boundary, and in a ring up to 30 m outside it, on clear looks only. Extract green-up date, peak date and peak value. Fill radar green-up per orbit where optical is cloudy (same rule as the sowing cue). Pixels with no crop cycle are labelled `non_crop`.
3. **Crop match.** For each pixel, check whether its curve fits the declared crop's reference at the parcel's fitted timing (the existing `reference.fit_curve` / `crop_check`, used per pixel with a looser RMSE).
4. **Groups.** Cluster the inside pixels on green-up and peak date, then clean the clusters spatially (majority filter, connected parts; parts under 8 pixels merge into their neighbour). Each group is labelled:
   - `main`: the largest group matching the declared crop;
   - `second_sowing`: same crop shape, green-up ≥ 21 days from `main`, ≥ 15% and ≥ 12 pixels;
   - `other_crop`: a cycle that does not fit the declared crop;
   - `non_crop`: bund, trees, built-up, fallow (Dynamic World plus the all-year / never-green rules).
5. **Outside ring.** Ring pixels that touch the boundary, belong to the `main` timing group, and form a connected part of ≥ 8 pixels mean the field probably **extends beyond the line**.
6. **Shift test.** Move the parcel mask by ±1–2 pixels (10–20 m) in 8 directions. If one shift clearly raises the share of `main` pixels inside (by ≥ 15 points), and the reverse shift lowers it, the boundary is probably **displaced** (GPS or drawing offset). This catches the most common executive error cheaply.

**Verdict per parcel** (one primary status, plus shares):

| Status | Meaning | What monitoring does |
|---|---|---|
| `consistent` | ≥ 85% of inside crop pixels are `main`; no extension; no shift | Monitor as today |
| `mixed_sowing` | A `second_sowing` group exists | Monitor `main` as the parcel. Also publish the second group as a **sub-zone** with its own sowing, stage and stress. Never average the two |
| `foreign_area` | `other_crop` / `non_crop` pixels ≥ 15% of the inside | Monitor `main` pixels only; report the excluded share |
| `extends_beyond` | A connected `main`-like part outside the line | Monitor the inside only; suggest a boundary that includes the part |
| `displaced` | The shift test passed | Monitor the inside `main` pixels; suggest the shifted boundary |
| `mismatch` | Under 50% of crop pixels fit the declared crop | No crop-specific outputs; ask for a photo or check (wrong crop or wrong place) |
| `too_early` / `insufficient_data` | Gate not met | Monitor as today; check again next run |

**Stability.** A status other than `consistent` is published as **suggested** only when two consecutive runs agree (the same persistence rule as stress). One cloudy look cannot move a boundary.

**Outputs:**
- In `ParcelSeasonState`: `boundary_check` = {status, confidence, shares of main / second / other / non_crop / outside_extension, shift_m and direction, runs_agreeing, method_version}.
- Monitoring footprint: `effective_pixels` (the count actually used), `excluded_share`.
- Sub-zones: `zones[]` (id, kind, pixel share, sowing P10–P90, stage, stress), only when `mixed_sowing`.
- A **suggested boundary** GeoJSON: the cleaned `main` group (plus the extension or shift), simplified to the 10 m grid and kept within the pixel-budget rules.
- An alert of type `boundary_review` (not a crop alert) for the console review queue.

**Console (C5 / C9).**
- The parcel page shows the drawn boundary, a per-pixel group map and the suggested boundary side by side.
- Actions: **Accept** (new boundary version; the next run uses it), **Reject** (stored as a label: "boundary confirmed by a person"), or **Ask farmer** (photo request via the partner).
- Every decision is stored. It is ground truth for tuning the thresholds (WP9).

**Thresholds live in packs or config, not code.** These are: `canopy_visible_das`, min cohort gap, share and pixels, ring width, shift range and gain, and the `consistent` and `mismatch` cut-offs. Defaults are as above, marked `template` until tuned on reviewed cases.

**Limits, stated in the output:**
- Row-wise intercropping is below the 10 m pixel and is not detected.
- Boundary checks on plots under about 0.3 ha are coarse.
- Before canopy closure nothing can be said.
- The check never says *why* an area differs (a neighbour's crop, late resowing after failed germination, or a waterlogged patch). It says only that the area behaves differently.

**Tests:**
- Synthetic stacks for each status: two cohorts 30 days apart, a 25% foreign strip, a 15 m shift, an extension outside the line, a consistent field, and a cloudy-gap case that must stay `too_early`.
- A no-change test: a `consistent` parcel's outputs must be byte-identical to today's.
- Live: the 18 testing-farm parcels and the 50 rabi parcels, with every non-`consistent` case reviewed by eye against S2 true-colour.

**Done when:**
- Each synthetic case returns the right status (tests in `common/packages/fi_core/tests/`).
- `consistent` parcels keep identical outputs.
- The same check result appears for a parcel in Farm Monitoring and for the same polygon run as a field in a Classification & Monitoring job.
- The shared console panel shows the suggestion with accept / reject on both pages.
- An accepted boundary creates a version that the next run uses.

---

## 7. Validation plan (replaces the report's section 9)

| What | Reference | Metric | Gate |
|---|---|---|---|
| Crop type (crop check, Cluster maps) | WP9 farmer declarations + photos, blind interpreter sample (`evaluation/d1_sampling.py`), DCS subsample | Stratified accuracy with CI, area-adjusted (Olofsson 2014) | ≥ 85% on spatially blocked folds for L4 |
| Sowing date | Farmer-declared dates (WP9), confirmed by photo | Median and P90 absolute error; share inside P10–P90 | Coverage of P10–P90 ≥ 80% |
| Stage | Dated photos with stage label | Exact or ±1 stage | Report only; no gate in the pilot |
| Stress calls | Dealer or agronomist scouting on flagged and unflagged parcels (blind) | Precision and recall of `confirmed` calls | Report; tune persistence rules |
| Risk windows | ICAR/SAU pest surveillance bulletins, trap counts AgriBegri already collects | Hit rate of windows that preceded reported outbreaks | Report; never claimed as detection |
| Yield | DES district series; farmer yields (noisy, per Cole et al.); later CCE/YES-TECH where accessible | Bias and rank correlation vs district; R² on farmer records | Stage 2 calibration at ≥ 30 records per crop and zone |

**Sampling:** strata are taluka × crop × pixel class. Folds are spatially blocked by village, so neighbours never sit in both train and test. For the 50 rabi test parcels before Apr 2027, aim for at least 15 cumin, 15 wheat and 10 gram, across at least 3 talukas.

---

## 8. Order of work against the existing plan

| When | Items | Fits |
|---|---|---|
| Now to Jan 2027 | S12 step 1 (move borrowed weather and knowledge pieces; no behaviour change), S1, S4 (rabi normal), S6 (GDD option), S5 cumin / wheat / gram heat and cold rules, S11 (credit moisture fix, after the owner confirms the CVI weights) | WP1, WP2, WP4 follow-up, WP6, WP8 before the rabi test |
| Jan to Apr 2027 | S12 steps 2–5 (remove the point engine), S2 soil AWC, S3 + S13 village drought panel, S8 + S15 signal envelope, S10 CHIRPS v3 parity, HMAC webhooks (already planned) | WP2, WP6, WP8 |
| Feb to Apr 2027 | S18 boundary check, in this order: `fi_core.boundary` science and tests; the engine pixel adapter; storage models; Farm Monitoring (updater, verify, accept/reject, versions); Classification & Monitoring job output; the shared console panel; ESG display. Tuned on the testing farms and the rabi parcels | WP5, WP7, C5/C9 |
| Apr to May 2027 | S9 radar tuning on 2026 kharif cache, S7 RUE estimator, S14 WRSI/MAI, S16 exposure → impact links, cotton and groundnut heat rules, rabi validation report | Pre-pilot |
| Kharif 2027 pilot | Run, collect labels (WP9), blind scouting sample | Pilot |
| After the pilot | C1 embeddings classifier (with DCS labels once agreed with AgriBegri), C2 WaPOR context, C3 WOFOST trial, S17 flood and cyclone exposure | Phase 2–3 |
| On going commercial | Paid Open-Meteo and Earth Engine plans (section 4) | Trigger, not a date |

S12 step 1 comes first because it is a pure move with a byte-identical check. It also shrinks the code that every later change has to touch.

---

## 9. Owner decisions (9 Dec 2026)

| Question | Decision |
|---|---|
| AgriStack Digital Crop Survey labels | **Use them once agreed with AgriBegri.** No code until the access terms are known. Then: noisy labels, validated on a blind subsample before training (section 4, item 7) |
| Paid Open-Meteo and Earth Engine plans | **Not now.** We are pre-commercial, so free tiers stay. Move to paid plans at the commercial trigger in section 4 |
| IMD gridded data | **Kept out of the product** until IMD gives written permission |
| Credit moisture overlap (S11) | **Fix it.** The approach in S11 is for review. The CVI weights (0.6 / 0.4) need the owner's confirmation before code |
| Older point engine (S12) | **Retire it**, since it has no production caller (section 6.5), and put the effort into the raster engine |
| Process | The owner reviews this document and may add suggestions. Code changes start only after that review |

**The last three questions** (9 Dec 2026: the owner approved rows 1 and 2; row 3 was changed at the owner's request):

| Question | Recommendation | Why |
|---|---|---|
| Credit vigour weights (S11) | **0.625 NDVI / 0.375 EVI**, with the CVI thresholds re-anchored on the golden fixtures | Keeps today's balance between the two greenness indices, rather than inventing a new one (the earlier 0.6 / 0.4 was arbitrary). Re-anchoring stops a uniform score inflation. Only the moisture overlap changes |
| `POST /v1/monitor` | **Delete it** with the point engine (S12 step 3) | No caller: not the console, not AgriBegri (not integrated yet), no script. Only `backend/README.md` and the router docstring mention it; update both. `410 Gone` only helps when outside clients exist, and none do. Its replacements are `POST /v1/jobs/monitor` (classified fields) and `POST /v1/farm-monitoring/runs` (registered parcels) |
| Two-sowing-zone split | **Owner (9 Dec): enhance it, do not silence it.** Build it as a **boundary check with sowing cohorts** (S18, §6.6). It finds wrong boundaries (neighbour's land or bund inside, field running past the line, a GPS shift) as well as two sowing dates. It monitors the right pixels, and *suggests* a corrected boundary for a person to confirm | A wrong boundary makes every other output wrong, and executive- or farmer-drawn boundaries will often be off. Once the crop is clearly visible, the pixels themselves show where the field really is |

---

## 10. Round 2: the rewritten report (9 Dec 2026, 16:59)

The owner replaced `docs/deep-research-report.md` with a new version. It now starts from our platform and our decisions, labelling claims (a) from our report, (b) external, or (c) its own inference. That is a large improvement. But it misread several (a) facts. It also adds a hazard and drought layer, a signal schema and user personas, which are worth taking.

### 10.1 Errors in the rewritten report

| # | Rewritten report says | Correct | Source of truth |
|---|---|---|---|
| R1 | The raster engine fuses "Landsat / Sentinel-2 / **MODIS**" | S2 + Landsat 8/9 (cross-calibrated) + S1. MODIS appears only in the point engine, which is being retired | `raster/fetch.py` docstring |
| R2 | "Sentinel-1 is used to estimate soil water indices (e.g. **SWI**) … already used for drought" | No SWI anywhere in the repo. S1 VH/VV/RVI is used for sowing emergence, cloud gap-fill (≤ 30% weight) and waterlogging | grep `SWI` = none; `raster/sowing.py`, `impute.py`, `stress.py` |
| R3 | "Moisture double-counted **between point and raster engines**" | The overlap is **inside the credit score**: NDMI in the vigour CVI and LSWI (= NDMI) in water stress. Retiring the point engine is a separate item | §2 item 7, §6.2 S11 |
| R4 | "Point/Credit Engine" as one workflow | Two different things. The **point engine** is the legacy monitoring engine (`crop_monitoring/src/pipeline.py`). The **credit pipeline** is `credit_assessment/main.py`. Retiring the first does not touch the second | §6.5 |
| R5 | Owner constraint: "**use only free data**" | Free tiers **for now, while pre-commercial**; paid Open-Meteo and Earth Engine at the commercial trigger. IMD is excluded on licence grounds, not cost | §4, §9 |
| R6 | "CHIRPS / ERA5-Land **via Open-Meteo**" | CHIRPS, ERA5-Land and IMERG come straight from Earth Engine. Open-Meteo is the last weather fallback and the 16-day forecast | `raster/fetch.py`, `open_meteo.py` |
| R7 | "No in-house ML training data … models are knowledge-based only" | Trained classifiers exist (`tier1_mh_v1`, `fused_v3`) on **Marathwada** labels. There are **no Gujarat labels** yet, which is the real gap | `common/models/`, `CLAUDE.md` §2 |
| R8 | "Missing validation templates and crop polygons" | Templates exist but are header-only (no data). Registered parcels exist (18 testing farms) | `evaluation/reference/`, testing-farm harness |
| R9 | "Sentinel-2 10 m pixel covers 1 ha … fields < 0.25 ha cannot be resolved" | A 10 m pixel is **0.01 ha**, so a 1 ha field holds about 100 pixels before the inset. The limit is interior pixels, already handled by the pixel classes (`village_context` < 8 pixels or < 0.3 ha, `field_scalar` 8–29, `field_map` ≥ 30) | `CLAUDE.md` §4.18 |
| R10 | "SAR (20 m) can see smaller features" | The opposite: S1 GRD is about 20 m native with speckle, so it resolves small plots **worse** than S2. It is used for timing, not for small-plot detail | — |
| R11 | Fuse MODIS for "10 m / 8-day NDVI"; "snow mask of cloud pixels" | MODIS 250 m blends cannot give parcel values for 0.4–0.8 ha plots (§6.4 rule). "Snow mask" does not apply. Gap-fill is already per field with physical limits | `raster/impute.py` |
| R12 | Sentinel-1 **coherence** for sowing and floods (again) | GEE hosts S1 **GRD** only; coherence needs SLC processing outside GEE. Backscatter change is the GEE route | §5 |
| R13 | WaPOR "~100 m to 30 m … Asia coverage needs checking" | Checked: **L1 300 m is global** (India included, in GEE). L2 100 m covers Africa and the Near East only. L3 is selected areas | §4 item 4 |
| R14 | CHIRPS **v2** (`UCSB-CHG/CHIRPS/DAILY`) | Plan is **CHIRPS v3** (`UCSB-CHC/CHIRPS/V3/DAILY_RNL` / `DAILY_SAT`) after a parity check | §6.2 S10 |
| R15 | HLS "`HLSL30v2.0`, ~2-day" | IDs are `NASA/HLS/HLSL30/v002` and `NASA/HLS/HLSS30/v002`; **30 m**, 2–3 day. We already combine S2 (10 m) and Landsat with our own calibration, so HLS would lower resolution. Use it at most as a cross-check of the calibration | `raster/indices.py` |
| R16 | EUDR legal text "**regno 2020/852**" | 2020/852 is the EU **Taxonomy** Regulation. EUDR is **Regulation (EU) 2023/1115**, postponed by 2025/2650: it applies from **30 Dec 2026** (large and medium operators) and **30 Jun 2027** (micro and small) | EC trade notice |
| R17 | EUDR screening as a core ESG module for the pilot | EUDR covers **cattle, cocoa, coffee, oil palm, rubber, soya, wood**. Saurashtra pilot crops (cotton, groundnut, castor, cumin, wheat, gram) are **out of scope**. EUDR matters for soy (Marathwada) or for coffee and rubber clients, not for AgriBegri's pilot | Regulation 2023/1115 |
| R18 | Heatwaves "using ERA5 or gridded **IMD** where available" | IMD stays out (owner decision). ERA5-Land and Open-Meteo only | §9 |
| R19 | "No hard accuracy targets … focus on signal vs no-signal" | **Conflicts with a DECIDED rule**: maps ship only at ≥ 85% on spatially blocked validation (`CLAUDE.md` §3). Alerts can be judged on hit rate; maps cannot skip the gate | §7 |
| R20 | Nutrient flags from "slow growth + low SOC"; N₂O risk from "NDVI growth after fertiliser" | Both are diagnoses dressed as proxies. SoilGrids is 250 m (not a field value). Rejected (§6.4) | — |
| R21 | Soil organic carbon stocks "per field" from SoilGrids | 250 m modelled SOC cannot support a field claim. Use it only as village context or a screening prior. Carbon claims need sampling (VM0042-type methods) | — |
| R22 | IPCC "**AR4** default emission factors" | Use the **2019 Refinement to the 2006 IPCC Guidelines** for factors. Which GWP set applies is decided by the framework (VM0051 states its own) | `esg_carbon/`, `docs/methodologies/VM0051_v1.1.md` |
| R23 | "NASA Global Flood Monitoring" | The global SAR flood product is **Copernicus GFM** (part of GloFAS) | — |
| R24 | Farmer view shows "pest/potential" alerts and "expected yield ~20% below potential" | We publish **risk windows** (never pest presence) and a **district-anchored yield index** (no "potential" yield yet). AgriBegri writes the wording | `CLAUDE.md` §4.8, `raster/yield_index.py` |
| R25 | Planet NICFI tree maps | Coverage of India and terms for commercial use are unconfirmed. Not needed: WorldCover, Dynamic World and Hansen GFC are already used in `esg_carbon` | — |
| R26 | Broken citation artefacts (`[52†L216-L224]`, "cited by ``", "[7]") | Remove, or replace with real references | — |

### 10.2 Good ideas in the rewritten report, and where they go

| Idea | Verdict | Design item |
|---|---|---|
| Keep hazards as **separate indicators**, never one opaque drought score | **Adopt.** Matches §4.17 | S13 |
| Follow India's drought assessment structure: rainfall deviation, SPI, dry spells, then impact indicators (VCI or NDVI deviation, NDWI, soil moisture, crop sown area) | **Adopt.** Speaks the language of state drought declarations and insurers. Our village normal already is an NDVI-deviation indicator | S13 |
| WRSI / moisture adequacy from the water balance | **Adopt** once S1/S2 (stage Kc, soil AWC) land. MAI = AET/PET and WRSI come straight out of the bucket | S14 |
| A uniform **signal record**: indicator, value, unit, period, spatial support, source, confidence, method version, category | **Adopt.** It generalises S8 (evidence field) and fits `/state`, `/alerts` and `/villages/.../baseline` | S15 |
| Separate **hazard exposure** from **observed impact** ("heat > 40 °C on days 60–62" vs "NDVI fell vs cohort 5 days later") | **Adopt.** It is the honest way to link weather to crop response without claiming a cause | S16 |
| Flood / inundation after heavy rain | **Adapt.** The parcel waterlogging class exists. Add village-level S1 VV-drop change detection after a heavy-rain event, masked by JRC Global Surface Water permanent water | S17 (later) |
| Cyclones | **Adapt, later.** Coastal Saurashtra was hit by Tauktae (2021) and Biparjoy (2023). Track-based exposure flag for villages, then the S17 flood check. Data source to be decided (IMD bulletins are public warnings, not the gridded data the IMD decision covers; confirm before use) | S17 (later) |
| FIRMS caveats (false positives, missed small burns) | **Already have** in `esg_carbon/burning.py` (FIRMS + dNBR, "suspected"). Keep the caveat text | — |
| Personas (field view via partner, advisory API, FPO/insurer/lender aggregates, government/ESG dashboards) | **Adopt as framing.** Aggregates are the Cluster line and stay behind L4 and the taluka aggregation gate (R23) | — |
| Leave-villages-out tests for anomaly detection | **Adopt.** Same idea as spatially blocked folds (§7) | §7 |
| Sowing-date benchmark of about 2 weeks | **Adopt as a check**, not a gate: P10–P90 coverage stays the gate (§7) | §7 |

### 10.3 New design items

| # | Change | Where | When |
|---|---|---|---|
| S13 | **Village drought panel** in `VillageBaseline`, one value per indicator, no composite: rainfall deviation vs 1991–2020 normal, SPI-1/3 (CHIRPS v3), longest dry spell, NDVI deviation / VCI from the village normal (kharif and rabi), bucket soil water. Each indicator carries its own status (normal / watch / alert) with thresholds in a pack. Thresholds follow the national drought manual where it sets them; to be checked against the official 2020 PDF before use | `village_normal.py` / new `village_weather.py`, `fi_knowledge` (new `drought` rules) | With S3, Jan–Apr 2027 |
| S14 | **WRSI and MAI** per parcel and per village from the bucket (stage Kc, soil AWC) | `raster/stress.py` | After S1 and S2 |
| S15 | **Signal envelope** for every published number: `indicator`, `value`, `unit`, `period`, `support` (parcel / village / taluka), `source`, `knowledge_level`, `readiness`, `confidence`, `evidence`, `method_version`, `category` (condition / exposure / impact / risk_window / esg) | `fi_platform.storage` models, `farm_monitoring/api.py` | With S8, before HMAC webhooks |
| S16 | **Exposure → impact links**: when a weather exposure fires (heat, dry spell, heavy rain), check the parcel's cohort z-score over the next 2–3 clear looks; publish `impact_observed: yes / no / not_seen` on the exposure record. Never a cause | `state_updater.py`, `fi_core.risk` | Apr–May 2027 |
| S17 | **Flood and cyclone exposure** (later): village S1 change detection after heavy rain, JRC permanent-water mask; cyclone-track exposure for coastal villages. Data sources chosen in §10.6 | new `raster/flood.py`, new `cyclone.py` in `common/data_acquisition/` | After the kharif 2027 pilot starts |

### 10.4 Saurashtra-specific topics to explore (not in either report)

- **Coastal salinity ingress.** Groundwater pumping drives seawater intrusion along the Saurashtra coast. It depresses yields in a way cohort stress may read as "sub-optimal growth". A static village salinity layer, from published maps or Landsat/S2 salt-affected-land mapping, could explain persistent low cohort ranks. Research question first; no build.
- **Cyclone exposure.** See S17.
- **Groundwater-irrigated rabi.** Cumin and wheat sowing follows irrigation, not rain. The rabi sowing cues (radar tillage, optical bare → green) need checking on the 50 test parcels before trusting the rabi stage.

### 10.5 Owner answers (9 Dec 2026)

| Question | Answer |
|---|---|
| Cyclone track source for S17 | Owner asked for a recommendation. Chosen: §10.6 |
| EUDR clients | **None today.** EUDR work in `esg_carbon` is **paused**: keep the code and tests, but no new EUDR features until a client with in-scope commodities (soy, coffee, rubber, cattle, cocoa, oil palm, wood) appears. VM0051, VM0047, burning and climate risk are not affected |
| Rewritten report | **Not corrected.** `docs/deep-research-report.md` stays as outside input. **This file is the reference** for the design |

### 10.6 Cyclone data: chosen sources

**Choice:** GDACS for live and recent events; IBTrACS for the historical record. Both use the JTWC tracks, so no IMD data enters the product.

| Use | Source | Why |
|---|---|---|
| **Live exposure** (an active storm near monitored villages) | **GDACS**, the Global Disaster Alert and Coordination System of the EC Joint Research Centre and UN OCHA. REST API with no key; per-event GeoJSON track and wind buffers (39 kt and 74 kt) | Free, machine-readable, covers the North Indian Ocean, and the wind buffers map directly to "village inside the gale / storm zone". Its tracks come from forecasting agencies (JTWC for this basin), not IMD |
| **History** (village cyclone exposure over past seasons, for baselines and credit context) | **IBTrACS v04r01** (NOAA NCEI). Use the **`USA_*` columns (JTWC)**, not the `NEWDELHI_*` columns | US government data, updated about twice a week. It carries the full record back decades. Reading only the JTWC columns keeps the IMD decision clean, even though IBTrACS also republishes IMD best tracks |

**How it is used (S17):**
- The output is **exposure only**: "village inside the 74 kt wind buffer of storm X on 16–17 Jun", with the source and advisory time.
- It is never a damage claim. Impact comes from S16 (cohort z-scores after the event) and the S17 radar flood check.
- Official cyclone warnings in India are IMD's. Our records may *link* to IMD's public bulletin page for people to read, but no IMD data is fetched, stored or redistributed.

**Before building, confirm:**
1. The GDACS terms of use page allows commercial reuse (needed at the commercial trigger in §4; fine while pre-commercial).
2. GDACS lists JTWC as the source for North Indian Ocean events (spot-check Biparjoy 2023 and Tauktae 2021).
3. JTWC and IMD tracks for those two storms agree closely enough over Saurashtra to make exposure flags credible.

---

## 11. Next steps: the build plan, with the console in every step

### 11.1 The rule: no feature is done until it is visible (owner, 9 Dec 2026)

A backend improvement nobody can see is a silenced feature. So for every item in this plan:

1. **Definition of done = backend + API + console + tests.** A change counts as done only when its output appears on the right page, with its confidence, source and limits, and the page has been checked in the running console.
2. **Each phase ships a console change.** Phases with no new user-facing output (pure moves) still show *where the answer came from* (knowledge level, method version).
3. **Show refusals, not blanks.** `too_early`, `insufficient_evidence`, `village_context`, `withheld` and `not field-calibrated` are shown as states with a one-line reason. They are never empty cells.
4. **Wording rules hold in the UI:** "risk window", never "detected"; "chlorophyll lower than comparable fields", never "nitrogen deficiency"; exposure and impact are shown separately; no single merged health or drought score.
5. **Data path rule (console track):** new data reaches the console only through FastAPI `/v1/*` and the Next API proxy (`X-API-Key`, `X-Tenant`). New routes are added to `frontend/app/lib/access.ts` for the right roles.
6. **Checks per phase:** `npm run verify` passes. The page is opened in the running console for at least one `field_map` parcel, one `village_context` parcel and one parcel with a refusal state.

### 11.2 Catch-up first: built in the backend, not yet in the console

Found on 9 Dec 2026. These are already-silenced features, so they come first (phase U0).

| Backend output | Today | Where it should show |
|---|---|---|
| Village baseline (WP6: village curve vs normal, onset, cohort) | Proxied at `/api/farm-monitoring/villages/baseline`, but no page uses it | New **Village view** (C6), linked from the parcel page header and from `/clusters` |
| Sowing check (declared vs canopy date, e.g. "corrected by −22 days") | In `ParcelSeasonState`, not shown | Parcel page summary: the "Sown" tile shows the declared date, the observed date and the correction note |
| Knowledge source and readiness (`knowledge.matched_by`, `readiness` L0–L4, scopes) | Not shown | Parcel page: a small "Knowledge: national · L1 (template)" badge with a popover listing scopes and sources |
| Credit `gate_penalties` (WP4) | Not shown (C0 open item) | Credit farm dashboard score breakdown: each confidence-gate penalty with its reason |
| Village condition vs normal in monitoring jobs (`village_condition`) | In job output; check where shown | Classification & Monitoring results panel: one line per village |

**U0 status (9 Dec 2026): built; visual check pending the owner's login.**

| Item | Done |
|---|---|
| Village view | New page `/farm-monitoring/village?state=&district=&village=`. It shows the condition chip, season, knowledge badge, KPIs (farms, onset, false starts, farms in a risk window), the village-vs-normal chart (chart / table, hover), the onset note, the cohort table per crop, and your farms in the village. Linked from the parcel page ("Village season" row). The query-string route replaces the planned `/villages/[key]`, because keys contain `|` |
| Sowing check | Parcel page: declared date, "Canopy says" date with the correction, and a warning line when the date was corrected |
| Knowledge badge | Shared `components/knowledge/KnowledgeBadge.tsx`: level L0–L4 plus a popover (meaning, reason, place match, packs used, onset rule, pack version). On the parcel page, the Village view and monitoring job results |
| Credit gate penalties | `RiskScoreCard`: raw index × data confidence = score, each discount with its reason, and per plot on holdings. Backend: per-plot records now carry `gate_penalties` (`multi_farm_assessor._slim_farm_result`) |
| Village condition in jobs | Shared `components/village/VillageNormalChart.tsx` in the Classification & Monitoring results ("Village season", open by default when below normal) |
| Wording fix (rule 4) | Farm Monitoring said "Nitrogen" for the NDRE signal; it now says "Chlorophyll vs similar fields", with a not-a-nitrogen-test note |
| Login redirect | `proxy.ts` kept only the path in `callbackUrl`; it now keeps the query, so deep links such as the Village view survive login |

**Checks:**
- Backend suite at baseline: 610 passed, 1 known failure, 1 skipped. Credit tests pass.
- `npm run verify` passes, and `next build` compiles all 48 pages.
- The API was run against stored data for testing-farm parcel TG_Farm_003: every field the new UI reads is present.
- ESLint still crashes (C0, open).

**Found, not fixed (deferred to the end-of-phases pass, §11.5 D-1 to D-3):**
1. The village cohort's sowing spread uses the *declared* dates, while the parcel state uses the canopy-corrected date. In Ankireddypally the cohort says 28 Jun and the parcel says 6 Jun. The fix is for `state_updater` to build `cohort_summary` from the corrected sowing.
2. `GET /v1/villages/baseline` has no organisation scope. Cohort counts include every parcel of the tenant's run in that village. Decide under the aggregation gate (R23) before external clients use it.
3. A devtools script test (`credit_assessment/scripts/devtools/test_crop_cycle_fix.py`) is stale: `CropCycleDetector` no longer takes `min_ndvi_rise`. It is outside the configured test roots.

### 11.3 Feature → console map

| Item | Backend | API | Console (page → component) |
|---|---|---|---|
| S1 values in packs, S6 GDD clock | packs, `raster/knowledge.py` | `/state` gains `stage_clock`, `gdd_accumulated` | `/farm-monitoring/[parcelId]`: stage tile and stage timeline show the clock ("day 83" or "1,240 GDD") and the knowledge badge |
| S2 soil AWC, S14 WRSI / MAI | `raster/stress.py`, soil fetch | `/state.water`, `/timeseries` | `WeatherPanel`: "Root-zone water" KPI shows AWC and its source (soil map / pack); new WRSI line on the season axis |
| S3 + S13 village drought panel | `village_weather.py`, `VillageBaseline` | `/v1/villages/{key}/baseline` | **Village view** (new, `/farm-monitoring/villages/[key]`): one card per indicator (rain deviation, SPI-1/3, dry spell, NDVI deviation / VCI, soil water), each with its own status chip. Also a compact strip on the parcel page and on `/clusters` |
| S4 rabi village normal | `village_normal.py` | baseline | Village view and parcel page: "this season vs normal" band chart, for kharif and rabi |
| S5 heat / cold rules | packs, `fi_core.risk` | `/alerts` | `ConditionPanel` risk-window strip: heat and cold windows with stage; alert log (S15) |
| S7 RUE yield | `yield_index.py` | `/state.yield` | Yield tile: point, band, both estimators on hover, and the label "not field-calibrated" |
| S8 + S15 signal envelope | `fi_platform.storage`, `farm_monitoring/api.py` | every `/v1/*` output | A shared `SignalBadge` (source, level, confidence, evidence tier, method version) used by tiles, alerts and village cards |
| S9 radar tuning | `raster/sowing.py` | `/state.sowing.evidence` | Sowing popover: cues used (rain, optical, radar ascending / descending) with look counts |
| S10 CHIRPS v3 | `fetch.py`, `weather_analyzer.py` | `weather.source` | `WeatherPanel` subtitle shows "CHIRPS v3"; no other change |
| S11 credit moisture fix | `performance_analyzer.py` | credit assessment | `/dashboard/farm/[farm_id]`: vigour breakdown says "greenness (NDVI, EVI)", the stress pillar says "canopy water (NDMI)", and the method version is shown. The report page carries the same wording |
| S12 point-engine retirement | `crop_monitoring/src/` | `/v1/monitor` deleted | `/monitoring`: remove any point-engine option or text; README updated |
| S16 exposure → impact | `state_updater.py`, `fi_core.risk` | `/alerts` (`impact_observed`) | **Alert log** (C8, new tab on the parcel page): exposure card with the impact check under it (yes / no / not seen yet) |
| HMAC webhooks (WP8) | `farm_monitoring` | webhook deliveries | `/admin`: webhook delivery log (status, retries, `event_id`) |
| S17 flood / cyclone (later) | `raster/flood.py`, `cyclone.py` | `/alerts`, baseline | Village view hazard layer; exposure events in the alert log |
| S18 boundary check | `fi_core.boundary`, storage, updater, registry | `/boundary-check`, accept / reject, versions | Shared `components/boundary/BoundaryReview.tsx` on the parcel page and the `/monitoring` field card; status badge in the `/farm-monitoring` list; a review queue filter; boundary history; ESG plot matrix column |
| WP9 observations (later) | `POST /v1/parcels/{id}/observations` | — | Review queue (C9), shared with boundary reviews |
| C1 Gujarat classifier (later) | Cluster line | — | `/classification` and `/clusters`: an L4 badge; maps hidden until the gate passes |

### 11.4 Build sequence

Each phase ends with its own short report (what changed, tests and results, what is not verified, decisions taken by default), per `CLAUDE.md` §10.

| Phase | Backend | Console | Done when |
|---|---|---|---|
| **U0: catch-up** | None, or small API additions only | Village view (C6, first version), sowing-check display, knowledge badge, credit gate penalties, village condition line | Each item in §11.2 is visible on its page; `npm run verify` passes |
| **P1: foundations, no behaviour change** | S12 step 1 (move weather and knowledge pieces), S1 (constants into packs, parity tests) | Knowledge badge shows the scope that answered for windows, AWC and Kc | Engine golden output byte-identical; Marathwada parity passes; badge visible |
| **P2: credit moisture fix** | S11 (0.625 / 0.375, thresholds re-anchored, LSWI alias) | Credit dashboard and report wording, method version | Golden fixtures updated deliberately with the score shift recorded; console shows the new breakdown |
| **P3: rabi readiness** (before the 50 rabi parcels) | S4 rabi normal, S6 GDD clock, S5 cumin / wheat / gram heat and cold rules | Village view normal chart (rabi), stage clock display, heat and cold windows in `ConditionPanel` | A rabi test parcel shows stage, normal and heat/cold windows end to end |
| **P4: retire the point engine** | S12 steps 2–5, delete `/v1/monitor` | `/monitoring` cleaned; README | No imports from the point engine; suites at baseline less the deleted tests |
| **P5: village drought and water** | S2 soil AWC, S3 + S13 drought panel, S14 WRSI / MAI, S10 CHIRPS v3 parity | Village view indicator cards, `WeatherPanel` AWC source and WRSI | Every indicator shows with its own status and source; no composite score anywhere |
| **P6: signals, alerts, webhooks** | S8 + S15 signal envelope, S16 exposure → impact, HMAC webhooks | `SignalBadge`, alert log tab, webhook delivery log in `/admin` | A replay of a past season produces exposure cards with impact checks; webhooks are signed and logged |
| **P7: boundary check** | S18: `fi_core.boundary` → pixel adapter → storage → Farm Monitoring → Classification & Monitoring → ESG | `BoundaryReview` panel on both pages, list badge, review queue, boundary history | Synthetic cases pass; the same polygon gets the same result in both components; accept creates a version used by the next run |
| **P8: pre-pilot** | S9 radar tuning on the 2026 kharif cache, S7 RUE yield, cotton and groundnut heat rules | Sowing evidence popover, yield tile with both estimators | Rabi validation report written (§7) |
| **Pilot and after** | WP9 intake, S17, C1–C3 | Review queue, hazard layer, cluster maps behind the L4 gate | Per §7 and the L4 gate |

**Order logic:**
- U0 comes first because those features already exist and are invisible today.
- P1 is a pure move with byte-identical checks, so every later change rests on a clean base.
- P3 is due before the rabi test parcels.
- P7 can start in parallel once P1 is done, since it touches different files, but it ships after P6 so its review alerts use the signal envelope.

**P1 status (10 Dec 2026): done.**

| Item | Done |
|---|---|
| S12 step 1: move borrowed pieces | New `src/raster/weather.py` holds `WeatherDay`, `finalize_day`, `vpd_kpa` and friends, and `village_weather` (the old `observe._weather`), moved verbatim by script. The old modules re-import them, so there is one definition. The stage fallback for crops with no pack bands is now `knowledge.fallback_stage` (the old `library.py` tables, unchanged). `src/raster/` imports nothing from the point engine; a test checks this |
| S1: yield windows into packs | `yield_prior.reproductive_das` (new schema field) in the national Cotton, Soyabean, Tur, Maize and Jowar packs, with the old values. Other crops use `yield_index.DEFAULT_WINDOW` (40–110). The old `REPRODUCTIVE_WINDOW` dict is gone. Source `LEGACY-YIELD-WINDOW` is registered |
| S1: bucket AWC and Kc | New place knowledge `fi_knowledge/data/site/water_balance.yaml` (default 150 mm, Kc 0.8, `template`; state and zone overrides supported), read by `fi_core.knowledge.water_balance`. `stress.water_balance` no longer has hidden defaults. Source `LEGACY-WATER-BUCKET` is registered |
| Provenance | Each run's `knowledge` now carries `crops[c].yield_window {das, source}` (field-level: the most specific pack that sets it) and `water_balance {awc_mm, kc, source, status, scope}` |
| Console | Knowledge badge popover: "Yield window: day 60–150 · national" and "Soil-water bucket: 150 mm, Kc 0.8 · default (no local value) (template)". Weather panel: "Root-zone water … of 150 mm capacity · default value, no soil map yet" |

**Checks:**
- The engine golden output is unchanged.
- crop_monitoring: 197 passed (168 plus 29 new: independence, stage fallback vs `library.py` for every crop and tau, moved weather is one definition, windows and bucket unchanged in kharif and rabi, legacy, national and a Gujarat zone, provenance, site overrides).
- Backend 610, packages and evaluation 166: both at baseline.
- `npm run verify` passes.

**Notes for P4:**
- `tests/test_knowledge_parity.py` imports `src/library.py` to compare packs with the old tables. Freeze its expected values before `library.py` is deleted, as `test_raster_independence.py` already does.
- `test_pipeline.py` (point-engine tests) goes with the engine.

**P2 status (10 Dec 2026): done.**

| Item | Done |
|---|---|
| CVI | `performance_analyzer._extract_multi_index`: CVI = `CVI_OFFSET + CVI_SCALE × (0.625·NDVI + 0.375·EVI)` (`config.PipelineConfig.CVI_*`, `CVI_VERSION = "cvi_green_v2"`). NDMI is no longer in vigour or yield potential; canopy water reaches the score only through the stability pillar's LSWI water-stress events |
| Re-anchoring | One offset and scale (−0.0324, 0.9262) put the greenness composite on the old CVI scale, so every absolute CVI threshold keeps its meaning (peak 0.75, mean 0.55, active 0.30, arc 0.65 / 0.70, decline steps, momentum slope, yield-potential tiers, the vigour pillar's peak ÷ 0.75). This replaces re-tuning about ten thresholds one by one. Fitted on mean and spread over 93,350 clear Sentinel-2 scenes of 6,566 pseudo-parcels (5×5 px, 0.25 ha) from 114 cached village grids; r(old, greenness) = 0.996. Script and result: `credit_assessment/scripts/calibrate_cvi_green.py`, `cvi_green_v2_calibration.json` |
| Score shift (real scoring code, old vs new, same parcels) | Health median 61.1 → 61.1; shift p10 / p50 / p90 = −1.7 / 0.0 / +1.8; parcels moving more than 5 points: 0.4%; yield-potential shift −1.9 / 0.0 / +3.1; rank correlation 0.995. **Without** re-anchoring, the median rose by 4.0 points and 26.9% of parcels moved more than 5, which is why the calibration matters |
| LSWI | `satellite_collector`: `lswi = ndmi.rename("LSWI")`, the same values computed once; `tier1_mh_v1` keeps its `LSWI_mean` input |
| Version | `cvi_version` stamped in each cycle's health and yield details; report `methodology.vigour_cvi_version`. `INDEX_VERSION` stays `index_v5` (it keys stored feature snapshots) |
| Console | Score card: each pillar says what it is measured from ("Canopy greenness (NDVI, EVI)…", "Drops in greenness and in canopy water (NDMI)…"), plus "Vigour method: Greenness only (NDVI, EVI) · cvi_green_v2" (older runs: "Earlier method (vigour also included canopy water)"). Report: the same pillar descriptions and a "Vigour" methodology row |

**Checks:**
- Backend 615 passed (610 plus 5 new P2 tests), 1 known failure.
- Packages and evaluation 166, crop_monitoring 197: unchanged.
- `npm run verify` passes.
- The credit golden test is unchanged: it feeds ready-made performance outputs, so it never reaches the CVI. The real-data shift above is the score record.

**Not verified:**
- No end-to-end credit run against Earth Engine.
- The calibration data are 2026 parcels from the cached villages (Telangana, Gujarat, Punjab, Maharashtra and others), not the credit path's own three-year parcel series. The pipeline is the same, but the parcel mix differs.

**P3 status (10 Dec 2026): done (rabi readiness).**

| Item | Done |
|---|---|
| S5 heat / cold rules | New rule kinds `heat_stress_window` and `cold_stress_window` (schema, alerts, storage). Wheat: WHT-HEAT (Tmax ≥ 32 °C at heading / grain fill, 2+ days) and WHT-HEAT-SEVERE (≥ 35 °C, high). Gram: GRM-HEAT (Tmax ≥ 35 °C at flowering / pod fill) and GRM-COLD (Tmean < 15 °C at flowering, 3+ days). All `draft`, sources FPLS-2023-WHEAT-HEAT and FPLS-2019-CHICKPEA-TEMP. Cumin: CMN-FROST (screen Tmin ≤ 3 °C at flowering / fruiting) stays `template` (GEN-FROST-TMIN): the literature says frost is severe at those stages but gives no cumin threshold |
| Gujarat cumin blight | State pack retunes CMN-BLIGHT from the Gujarat field study (Tmax 29–35.5 °C, Tmin 9.6–19.7 °C, RH ≥ 60 %; `draft`, AGRIS-CUMIN-BLIGHT-GJ). The source uses morning RH and the engine has daily mean RH, so the rule fires less often than the source condition (stated in the rule). Other states keep the national template |
| S6 GDD clock | Pack option `stages.clock: gdd` with `gdd_bands`. The engine uses it when set, falling back to day bands if more than 10 % of days lack temperature. **No crop is switched yet**: published GDD needs vary by base temperature (0 / 4 / 5 °C) and variety, and no cited stage bands were found. Every parcel state now carries `phenology_clock` (GDD since sowing from the run's village Tmax / Tmin, base temperature from the pack, clock in use), ready for the comparison on the 50 rabi parcels |
| S4 rabi village normal | `village_normal.compute(season="rabi")`: window 15 Sep to May, each year aligned on the season's sowing-window start (the earliest rabi sowing month of the run's crops, from packs); offsets −30 to +180 days. Past years come from the run year (`past_years`: a kharif 2026 run still uses 2019–2025). The kharif path is unchanged |
| Console | Risk table and strip on the parcel page include heat / cold windows, labelled "Heat / Cold at a sensitive stage"; footer: "not detections or observed damage". Crop stage tile shows "N °C·d since sowing (base X °C)". Risk tile gets a heat / cold line. Knowledge badge shows the stage clock and GDD base. Village chart and Village view are season-aware ("window start" axis and "Season aligned on" KPI for rabi; onset wording for kharif) |

**Checks:**
- crop_monitoring 208 passed (197 plus 11 new): rules fire at the right stages only, the Gujarat retune merges, alert kinds flow through, the GDD clock works and falls back, no crop is on the GDD clock, the updater's GDD record is right, the rabi normal is aligned on the window with a stubbed Earth Engine, and past years follow the run year.
- Packages 166 and backend 615: at baseline.
- Two fi_core risk tests were updated deliberately. Cumin now has a third rule (CMN-FROST). "All shipped rules are templates" became "templates or sourced drafts, and a draft must cite a non-generic source".
- Engine golden output unchanged.
- `npm run verify` passes.

**Not verified / open:**
- No live rabi run yet. The first runs on the 50 rabi test parcels will be the check.
- GDD bands for wheat, gram and cumin need cited values (SAU or ICAR heat-unit studies for Gujarat varieties) before any crop switches to `clock: gdd`. Compare stage-by-GDD against farmer-reported stages on the test parcels first.
- Rules stay `draft` / `template` until an agronomist reviews them (L2).

**P4 status (10 Dec 2026): done (point engine retired).**

| Item | Done |
|---|---|
| Frozen first | Before deletion, the old `library.py` priors (18 crops) and stage tables (24 crops × 111 τ values) were frozen to `crop_monitoring/tests/golden/legacy_library_priors.json`. `test_knowledge_parity.py` and `test_raster_independence.py` read that file, so the parity checks survive the deletion |
| Runner | `monitoring_runner.py`: the point branch, `_engine()` (`MONITORING_ENGINE`), `_request`, `_score_many` and `_apply_village_peers` are gone; every monitoring job runs the raster engine. The old top-level imports of `MonitorRequest` and `run_monitoring`, which loaded the point engine even on the raster path, are gone too |
| API | `POST /v1/monitor` and its request model deleted (`classification_monitoring/api.py`); `app.py` and `backend/README.md` updated. The gateway now has `/v1/jobs/monitor…` and `/v1/farm-monitoring/runs…` only |
| Deleted | `crop_monitoring/src/`: `pipeline`, `observe`, `zones`, `state`, `stress`, `sowing`, `progress`, `yield_model`, `nitrogen`, `layers`, `synthetic`, `library`, `models`, `weather`, `__main__` (15 modules); `tests/test_pipeline.py` (21 tests); `common/scripts/knowledge/export_legacy_packs.py` (the one-off WP1.6 pack generator; rerunning it would overwrite the hand-edited packs). All recoverable from git history |
| Side effect fixed | `src/__init__.py` used to import `src.pipeline`, so every `import src.raster…` loaded the whole point engine. It is now a docstring |
| Framework doc | `crop_monitoring_framework.md` opens with a "design reference, not the code" banner listing what the raster engine does not implement (zone split, now S18; daily state model; three-estimator yield; LST cues) |
| Console | `/monitoring` results: the "Recent observations" table drops the Cover and N columns (point-engine fields, always blank for raster runs) and shows Stress, Share of field and Confirmed. The intervals CSV now has `stress_class`, `stressed_fraction` and `confirmed` in place of cover / water / biomass / nitrogen. The zones CSV fallback stays for old point-engine job results |

**Checks:**
- crop_monitoring 187 passed (208 − 21 deleted point-engine tests; one moved-weather test replaced by `test_point_engine_is_retired`).
- Packages 166 and backend 615: at baseline.
- The engine golden output is unchanged, and `npm run verify` passes.

**Not verified:** a live monitoring job through the console after the change. The code path is unchanged for raster jobs, which were already the default.

**P5 status (10 Dec 2026): done (village drought and water).**

| Item | Done |
|---|---|
| S2 soil AWC | `raster/soil.py`: AWC of 0–100 cm from OpenLandMap clay, sand and organic carbon (GEE catalog, CC-BY-SA) with the Saxton & Rawls (2006) equations (coefficients checked against the dssatR implementation); organic carbon stored × 5 g/kg, converted with factor 1.724. Village value = median over cropland (WorldCover 40), cached as `soil.json` per grid. Used only within 40–300 mm, otherwise the default stays. **HiHydroSoil was probed and rejected**: its available-water layer read about 0.20 m³/m³ at Rajkot, Beed and Hisar alike. Engine flag `soil_map`; provenance `water_balance.scope = soil_map`, status `data`. Live check (Gujarat testing-farm village, 45 % clay): **129.8 mm** |
| S3 + S13 drought panel | `raster/village_drought.py`: rain deviation vs the 1991–2020 mean, SPI-1 and SPI-3 (gamma fit, McKee 1993), longest dry spell, VCI (village normal now also reports `normal_min` / `normal_max`), soil water and MAI over 28 days. Current year and base years come from **one CHIRPS v2 pull over the same area**, cached per village and as-of date. Thresholds are in `fi_knowledge/data/drought/indicators.yaml` (draft / template, sourced), read by `fi_core.knowledge.drought_indicators` / `classify_drought`. Each indicator has its own status; no combined score. Engine flag `drought_panel`; stored on `VillageBaseline.drought`. Live check, same village to 31 Oct 2026: season rain +10 % (normal), SPI-1 −0.64 (normal), SPI-3 −1.0 (**watch**) |
| S14 water adequacy | `stress.water_balance_fluxes` (identical arithmetic to the old bucket, plus daily actual ET and crop water demand). Weather detail days gain `aet` and `demand`. `ParcelSeasonState.water`: WRSI since sowing, MAI over the last 4 weeks, and the AWC used with its source |
| S10 CHIRPS v3 | Checked and **not adopted**. Both versions are current to 31 Oct 2026, but on 8 villages × 2 kharif seasons onset moved by up to 28 days (7 of 15 within 3 days; one onset missing in v3), and the Saurashtra Jun–Sep total fell 21 %. `scripts/chirps_v3_parity.py` and `chirps_v3_parity_2026-12.json` allow a re-check later |
| Wiring | Farm Monitoring runs (`state_updater`, not the quick path) and monitoring jobs (`monitoring_runner`) switch on `soil_map` and `drought_panel`; the farm summary API includes the village `drought` |
| Console | Shared `components/village/DroughtPanel.tsx`: cards grouped as "Rainfall (exposure)" and "Crop and soil (impact)", each with value, status chip, thresholds, draft/template tag and source on hover, plus the "no combined drought score" note. Used on the Village view (new "Drought indicators" card) and in Classification & Monitoring results. Farm page: a "Village drought" row ("2 alert · 1 watch of 6 drought indicators"). Weather panel: a new **Water adequacy** KPI (WRSI since sowing, MAI last 4 weeks, coloured at the MAI bands) and "of 130 mm capacity · village soil map" |

**Checks:**
- crop_monitoring 196 passed (187 plus 9 new: soil equations and fallbacks, flux bucket equals the old bucket, MAI, SPI, dry spell, VCI, the panel keeps indicators separate, engine soil-map provenance, updater water record).
- Farm Monitoring and Classification & Monitoring 173; packages 166; backend 615: all at baseline.
- The engine golden output is unchanged; `npm run verify` passes.
- One live Earth Engine check of the soil and rain-history pulls on one village.

**Not verified / open:**
- The drought thresholds (rain deviation, dry spell, VCI, MAI bands) follow the manual's structure and the cited sources, but have not been checked against the official 2016 / 2020 manual PDF. They stay `draft`.
- Per-crop, stage-wise Kc (FAO-56) for parcel WRSI is not done: WRSI uses the village bucket's single Kc. The site file comment promised stage-wise Kc in P5, so this is moved to a later item.
- No full Farm Monitoring run with the new flags yet. The first run per village makes two extra cached Earth Engine pulls.

**P6 status (10 Dec 2026): done (signals, alerts, webhooks).**

| Item | Done |
|---|---|
| S8 evidence tier | Every alert's evidence carries `tier`. Stage × weather windows are `satellite+weather` when the stage comes from the farm's own canopy fit, otherwise `weather`. Forecast weather alerts are `weather (forecast)`. Refreshed on every run (`farm_monitoring/impact.py`) |
| S16 exposure → impact | Heat, cold, dry-spell and heavy-rain windows get `impact.impact_observed`: `yes` (a scored look in the 21 days after the window fell behind similar fields, with its date, class and NDVI z), `no`, `not_seen_yet`, `not_seen`, `pending` (forecast days) or `not_assessed` (village-context plot). Re-checked every run as clear looks arrive. Never a cause; **pest and disease windows are never checked**, so nothing reads as a detection |
| S15 signal envelope | `farm_monitoring/signals.py` + `GET /v1/parcels/{id}/signals` (`signals_v1`): sowing date (with a confidence from the P10–P90 width and the declared-date check), stage, GDD, health vs cohort (withheld for village-context plots), harvest window, yield index, WRSI / MAI (support village, AWC evidence soil map or default), every village drought indicator (support village; exposure or impact), and every alert (category risk window / exposure, tier, impact). Each record has indicator, value, unit, period, support, category, status, confidence, evidence, source, knowledge level, method version and note. Built from stored records only |
| Webhooks (WP8) | `farm_monitoring/webhooks.py`: HMAC-SHA256 over "timestamp.body" (`X-FI-Signature`, `X-FI-Timestamp`, `X-FI-Event-Id` = `alert_id`). Idempotent per (webhook, event); 3 attempts per dispatch with backoff, pending afterwards, `failed` after 6. A new webhook receives only alerts created after it. HTTPS only; private and loopback addresses refused (localhost http only with `FI_WEBHOOK_ALLOW_HTTP=1`). The updater dispatches the alerts each run created; `POST /v1/webhooks/dispatch` retries pending ones. Routes: `GET/POST /v1/webhooks` (secret returned once), `DELETE /v1/webhooks/{id}`, `POST …/{id}/test` (signed ping), `GET …/deliveries`. Storage: `WebhookSubscription` and `WebhookDelivery` on Mongo and Supabase (migration `0003_webhooks.sql`, RLS on) |
| Console | Farm page: **Alert log** (every alert with kind, window, stage, severity, evidence badge, "After the weather" impact chip, webhook sent date; note "not detections, no cause"), and **"As published to partners"**, the signal envelope as a table with a provenance `SignalBadge` per value (loaded on open). Admin: **Webhooks** section (add endpoint, secret shown once, send test, turn off) and **Delivery log** (status filter, attempts, last answer, "Retry pending now"). Proxy `/api/admin/webhooks/*` (Super Admin only, checked twice); the Farm Monitoring proxy allows `signals` |

**Checks:**
- Farm Monitoring tests plus 9 new: signature round trip, URL rules (including a real gap the test caught: `https://127.0.0.1` had been allowed), retry-then-deliver, never resent, failed after 6, no history replay, all six impact states, tiers, the envelope fields, village-context health withheld, and the endpoints showing the secret once.
- Backend 624, packages 166, crop_monitoring 196: at baseline.
- `npm run verify` and `next build` (48 pages, new route) pass.
- One storage test pinned the exact Mongo collection list; it was updated deliberately (+ `webhooks`, `webhook_deliveries`).

**Not verified / open:**
- No delivery to a real endpoint yet (needs a partner URL or a request bin).
- Dispatch runs at the end of each update run and on demand; there is no separate retry scheduler yet (EventBridge later).
- The URL check does not resolve DNS, so a public hostname pointing to a private address would pass. Acceptable for Super-Admin-only registration; resolve-and-check before partners can self-register.
- Secrets are stored readable in the database (needed for signing). Tables have RLS, and only the backend's owner connection reads them.

**P7 status (10 Dec 2026): done (boundary check, shared by every component).**

| Item | Done |
|---|---|
| Science (`fi_core.boundary`) | `check(dates, ndvi, inside, ring, …)` on per-pixel phenology (green-up date, peak, amplitude). Otsu split of the field's pixels into sowing cohorts; connected groups by `scipy.ndimage`; ring pixels compared with the field. Statuses: consistent, mixed_sowing, foreign_area, extends_beyond, displaced, mismatch, too_early, insufficient_data, not_assessed (village-context plots). Priority mismatch > displaced > extends_beyond > foreign_area > mixed_sowing. Thresholds in `fi_knowledge/data/boundary/check.yaml` (template, TEMPLATE-BOUNDARY-CHECK), never in code |
| Engine adapter | `raster/boundary_adapter.py`: padded window per field; the outside ring starts beyond every pixel the line touches and excludes other fields' pixels (edge pixels are part crop; without this every correct field read "extends beyond"). Groups and the suggested outline vectorised to GeoJSON (EPSG:4326). Engine flag `boundary_check` adds `records[].boundary_check` |
| Storage | `BoundaryCheck` (stable `check_id`, `review_stage` none / provisional / suggested, decision fields) and `BoundaryVersion`; Mongo and Supabase (`0004_boundary_checks.sql`, RLS on). `Parcel.boundary_version`, `ParcelSeasonState.boundary` |
| Farm Monitoring | The updater runs the check every run. One run makes a finding *provisional*; two agreeing runs make it *suggested* and put it in the review queue. A rejected finding is not re-queued for that boundary; a new version starts fresh. Decisions: **accept** writes a new boundary version (v1 kept as history) and re-runs verify; **reject** and **ask farmer** only record. Routes: `GET /v1/parcels/{id}/boundary-check`, `POST …/boundary-check/{check_id}/{accept,reject,ask-farmer}`, `GET …/boundary-versions`, `GET /v1/farm-monitoring/boundary-reviews`. Nothing changes a boundary without a person |
| Classification & Monitoring | Monitoring jobs run the same check (`monitoring_runner`, `boundary_check=True`); group outlines are dropped from job documents, and suggested outlines are trimmed if a document gets too large |
| ESG | `esg_carbon/service.py` adds each plot's latest boundary status to the plot rows |
| Console | Shared `components/boundary/` (`BoundaryReview` panel with Leaflet map: current line, sowing groups in Okabe-Ito colours, suggested line dashed; status chip; colours in `boundaryStyle.ts` so the server never loads Leaflet). Farm Monitoring: status chip in the parcel header, **Boundary check** card with accept / reject / ask farmer and the version history, list badges, and a banner linking the review queue. Monitoring results: a boundary section in each field card. ESG project page: a boundary chip under the plot name when the check found a problem |

**Checks:**
- `fi_core` boundary: 10 new tests, including a noisy, cloudy field that must stay consistent (false-positive guard).
- Engine adapter: the synthetic village returns only `consistent` / `mismatch`; a regression assertion covers the ring fix.
- Farm Monitoring review flow: 5 new tests (two agreeing runs needed and a rejection respected; accept makes a new version, reject changes nothing; accept without a suggestion needs a drawn line; endpoints and queue respect tenants; ESG plot rows carry the status).
- Backend 629 (+1 known failure), packages and evaluation 175 (+1 known failure), crop_monitoring 197: all at baseline plus the new tests.
- `tsc`, `npm run verify` and `next build` (48 pages) pass.

**Not verified / open:**
- No live run on real parcels yet; thresholds are template values to tune on the testing farms and rabi parcels (P8 validation report).
- A registration-time check (before the season's first canopy) is deferred: the check needs green-up, so new plots read `too_early` until then.
- "Register this field" from a monitoring job's field card is not built; job findings are shown, not reviewed.
- Pixels inside a wrong boundary are not excluded automatically; the only fix is a person accepting a new boundary.
- Visual check of the new panels is left to the owner (no login session here).

**P8 status (10 Dec 2026): done (pre-pilot), with one design deviation for the owner to confirm.** Full numbers: `docs/validation/p8-test-farms-2026-12.md`.

| Item | Done |
|---|---|
| S9 radar sowing cue | Checked on the 2026 kharif cache. Each field gets one radar look every **12 days**, not 6: nearly every grid sits under one track. On Rajula groundnut (records the canopy agrees with), first-look dating ran +9.5 days late. For located runs the cue is now dated at the middle of the gap before the first canopy look, and its spread grows with the gap (`sowing.radar_cue_sigma`). That gives +3.5 days of bias and a 3.5-day satellite-only error, with all records inside P10–P90. The crop lags are unchanged. The legacy no-location path is unchanged, so the golden file holds. Every field now records `sowing_evidence`: rain onset, each cue with its implied date and spread, the satellite-only estimate, and radar looks and emergence per orbit track |
| S7 radiation-use yield | `yield_index.rue_estimate`: Σ fAPAR·PAR·RUE·W × harvest index. fAPAR = 1.27·NDVI − 0.19 (Bégué et al. 1996). W is the CASA water scalar from the village bucket (1 for fields with irrigation evidence). RUE, harvest index and product (cotton lint, groundnut pods) come from the pack physiology block; both values sit inside the published ranges (sources registered). Future days use the reference curve and the band widens with the share still to come. **Deviation:** on the test farms the line ran 1.9–2.6× each crop's national average, which makes it the attainable yield rather than an expected harvest. It is therefore published as `kind: attainable` and kept out of the published median (`RUE_IN_PUBLISHED_MEDIAN = False`) until Stage 2 calibration on 30 or more farm yields per crop and zone |
| S5 kharif heat rules | `CTN-HEAT` (Tmax ≥ 36 °C for 3+ days, squaring to boll development), `CTN-HEAT-SEVERE` (≥ 40 °C), `GNT-HEAT` (≥ 35 °C for 2+ days at flowering and pod fill), `GNT-HEAT-SEVERE`. All `draft`, cited (Oosterhuis & Snider; Prasad et al. 1999). On 2026 weather: one window over the whole season (Rajula groundnut, 8–14 Oct) |
| Farm Monitoring | The state keeps `sowing_model.evidence` and the yield's `radiation_use` / `combined`. Signals: the sowing record carries `cues` (with radar looks per track), and there is a new `yield_attainable_radiation_use` signal (category `potential`, product, band) |
| Console | Shared `components/sowing/SowingEvidence` (popover: onset, cues with dates and spread, outliers struck through, satellite-only estimate, a per-track radar table with looks and emergence, gap text) and `components/yield/YieldEstimators` (both lines; hover text with the RUE inputs). Parcel page: "Satellite: Sowing cues" row; the yield tile adds an "Attainable … t/ha" line, with both estimators on hover. Monitoring field cards: cues under Sowing and the estimator table under Yield. The attainable line is never shown as the yield value |
| Validation report | `docs/validation/p8-test-farms-2026-12.md` and `scripts/sowing_yield_check.py` (radar lag error, satellite-only error and P10–P90 coverage, RUE against the national average). **The rabi report proper is not written:** the §7 rabi sample (15 cumin, 15 wheat, 10 gram) is not registered yet; the same script produces it once it is |

**Checks:**
- crop_monitoring 210: 197 plus 13 new tests (radar spread and gap midpoint, per-track evidence, fAPAR, RUE scaling with water and harvest index, in-season forecast band, harvest cut-off, attainable line kept out of the median, pack values in range, kharif heat rules, the check script). The legacy golden file is unchanged; only the new `sowing_evidence` key is popped.
- Farm Monitoring 93 (+2).
- Backend 631, packages and evaluation 175: each at baseline plus only its known failure.
- `tsc`, `npm run verify` and `next build` (48 pages) pass.
- Test farms: re-run twice from cache (no Earth Engine calls), plus a boundary-check pass.

**Not verified / open:**
- Every figure rests on 4 fields per crop. Cotton and rice records disagree with the canopy by weeks.
- No yield was checked against a field record.
- The maize radar bias moved to −6 days with the midpoint dating (3 fields).
- Visual check of the new popover and tile is left to the owner.

### 11.5 Deferred fixes: one pass after the last phase (owner, 10 Dec 2026)

Issues found during the phases are listed here and **fixed together once all phases are done**, not inside the phase that found them. Each phase adds what it finds.

| # | Found in | Issue | Fix |
|---|---|---|---|
| D-1 | U0 | Village cohort sowing spread uses declared dates; parcel state uses the canopy-corrected date (Ankireddypally: 28 Jun vs 6 Jun) | `state_updater`: build `cohort_summary` from the corrected sowing; regression test |
| D-2 | U0 | `GET /v1/villages/baseline` has no organisation scope; cohort counts span the tenant's run | Scope or aggregate under the R23 gate; decide with the owner |
| D-3 | U0 | Stale devtools test `credit_assessment/scripts/devtools/test_crop_cycle_fix.py` (`min_ndvi_rise` removed) | Update or delete the script |
| D-4 | U0 (known, C0) | ESLint crashes (`brace-expansion ^5` override breaks `minimatch@3`), so new code is not linted | Scope the override; then lint everything changed in the phases |
| D-5 | P6 | Webhook URL check does not resolve DNS (a public name could point to a private address) | Resolve and check every A / AAAA record at registration and at send time, before partner self-registration |
| D-6 | P8 | Boundary check on the 17 test fields: `extends_beyond` 8, `mixed_sowing` 3 (all Rajula groundnut). On 10 m pixels a same-crop neighbour sown within days matches the "same field continues" rule, so the review queue would fill with these | Report an extension only when the drawn area falls short of the recorded area, or when the outside match is clearly closer than typical neighbour-to-neighbour similarity; otherwise show "same crop on adjoining land" as information. Check the 3 mixed-sowing fields against imagery and the farmers. Re-run the boundary pass (`p8` report §5) |

**Status of the pass, 10 Dec 2026: D-1 to D-6 done.**

| # | What was done | Decision taken by default (owner to confirm) |
|---|---|---|
| D-1 | `cohort_summary` uses each parcel's state `sowing_p50` (canopy-corrected) before the declared date. Regression test in `farm_monitoring/tests/test_deferred_fixes.py` | None |
| D-2 | Baselines store member rows (organisation, owner, crop, sowing, stage, stress). `/v1/villages/*` now needs a read scope; cohort counts and spreads are rebuilt from the rows the caller may see (`Scope.sees`). `cohort_scope` reports all, yours or withheld. Older baselines without member rows withhold the cohort from restricted callers. The member rows never leave the API. Console: "Your farms monitored", and a note when withheld | Scoped by organisation. Village context (onset, drought, village condition, weather) stays visible to every client, as public-data context |
| D-3 | Deleted the stale devtools script; its intent is covered by two existing tests | Delete rather than update |
| D-4 | `frontend/package.json` override scoped: `minimatch@3` keeps `brace-expansion ^1.1.12`. ESLint runs. Files from the phases lint clean | Older owner files with uncommitted edits (92 findings repo-wide, mostly `set-state-in-effect`) are left for the owner |
| D-5 | Webhook URLs resolve every A/AAAA record; all must be global addresses. Checked at registration and at every send. The send connects to the checked IP (no DNS rebinding) and follows no redirects | None |
| D-6 | `fi_core.boundary` v2: an outside patch is "the same field continues" only if at least `extend_min_share` (15%) of the field, green-up within the field's own spread (at least `extend_min_gap_days`, 3), and correlation at least the field's lower quartile. Otherwise it is drawn as `adjoining_same_crop` (information). Test farms: `extends_beyond` 8 → 2 (`p8` report §5.1) | Criterion (b) only: the test fields carry no recorded area, so the area-shortfall test is not used. The 2 cotton extensions and 3 Rajula mixed-sowing fields go to the owner for an imagery and farmer check |

Suites after the pass: backend 639 passed (known `test_fused_features` failure), packages + evaluation 177 passed (known `test_reference_templates_are_header_only`), crop_monitoring 210 passed; `tsc`, `npm run verify` and `next build` pass. Visual check of the console changes is left to the owner.

**Clean-up pass, 14 Dec 2026 (owner: "correct everything, then check all").**

- The two long-standing test failures are fixed:
  - `test_fused_features`: the test asserted the dropped relative-to-floor features (fused_v4). It now asserts the absolute levels the live `fused_v3` bundle uses. `_to_relative` is left in place, unused.
  - `test_reference_templates_are_header_only`: the `district_yields` template now matches the owner's header (`state` and `note` added). Both columns are optional when a table is loaded.
- ESLint across the console: 89 problems → 0.
  - Real fixes: the self-scheduling `poll` in classification and monitoring; a misnamed `use…` function; a mutated running total in `charts.tsx`; 20 props copied into refs during render (now synced in a layout effect); `any` types in the AgriStack sandbox; unused names and `prefer-const`.
  - 17 effects that copied or reset state now compute it while rendering. Lists, loading and errors are keyed by their query, and resets happen while rendering.
  - 14 effects that sync with the server or browser storage keep their effect, each with a one-line `eslint-disable` that says why.
  - Config: a leading `_` marks an intentionally unused name.
- Console additions: lat, lng search on the drawing map (register farm, new area); boundary check and alert log side by side on wide screens.
- Suites: backend 640 passed, packages + evaluation 178 passed, crop_monitoring 210 passed, no failures; `tsc`, `npm run verify`, `next build` and `eslint .` pass. Not yet clicked through in a signed-in browser.

### 11.6 Before starting a phase

- Read the modules the phase touches end to end, with their tests and docs (`CLAUDE.md` §10).
- Do not touch the owner's uncommitted changes. Do not commit or push unless asked.
- Run the three test suites at the start, record the baseline, and run them again at the end.
- For console work, open the page in the running app. A passing type check alone is not enough.

---

## Sources

**Cyclone data:**
- [GDACS](https://www.gdacs.org/)
- [GDACS API client notes (OCHA)](https://ocha-lens.readthedocs.io/en/latest/_sources/datasets/gdacs.md.txt)
- [IBTrACS (NOAA NCEI)](https://www.ncei.noaa.gov/products/international-best-track-archive)
- [IBTrACS updated twice weekly](https://www.ncei.noaa.gov/news/tropical-cyclone-database-updated-twice-weekly)
- [IBTrACS v04r01 column documentation](https://ncei.noaa.gov/sites/g/files/anmtlf171/files/2024-06/IBTrACS%20v04r01%20column%20documentation.pdf)

**Round 2 additions:**
- [EUDR postponed to 30 Dec 2026 (European Commission)](https://trade.ec.europa.eu/access-to-markets/en/news/delay-until-december-2026-and-other-developments-implementation-eudr-regulation)
- [EUDR second postponement (Mongabay)](https://news.mongabay.com/short-article/2026/01/eudr-antideforestation-law-officially-delayed-for-second-year-in-a-row/)
- [How drought is measured and declared in India (India Water Portal)](https://www.indiawaterportal.org/climate-change/disasters/faq-how-is-drought-in-india-measured-declared-and-managed)
- [Manual for Drought Management 2016](https://www.preventionweb.net/publication/manual-drought-management-2016)
- [India drought management (SAARC SDMC, Gujarat)](https://saarc-sdmc.gujarat.gov.in/sites/default/files/India-Drought-Management.pdf)
- [HLS S30 in GEE](https://developers.google.com/earth-engine/datasets/catalog/NASA_HLS_HLSS30_v002)
- [HLS L30 in GEE](https://developers.google.com/earth-engine/datasets/catalog/NASA_HLS_HLSL30_v002)
- [Saurashtra seawater intrusion study](https://www.researchsquare.com/article/rs-10115562/v1)
- [ICAR article on Saurashtra saline soils](https://epubs.icar.org.in/index.php/JISCAR/article/download/89000/36428/228261)
- [MOSDAC report on Cyclone Tauktae](https://mosdac.gov.in/filebrowser/download/963)
- [Mongabay on cyclones and Saurashtra salt](https://india.mongabay.com/2024/03/uncertain-weather-makes-that-pinch-of-salt-dearer/)

**Sensors:**
- [Sentinel-2A → 2C transfer of duty, 21 Jan 2025](https://sentinels.copernicus.eu/-/copernicus-sentinel-2-mission-update-transfer-of-duty-from-sentinel-2a-to-sentinel-2c-on-21-january-2025)
- [Sentinel-2A extended operations](https://www.copernicus.eu/en/news/news/observer-sentinel-2a-extending-operations-meet-user-needs)
- [CESBIO on three Sentinel-2 satellites](https://www.cesbio.cnrs.fr/multitemp/?p=26787)
- [S1C/S1D final orbital configuration (6-day repeat restored)](https://sentinels.copernicus.eu/-/sentinel-1c/1d-final-orbital-configuration-achieved)
- [Sentinel-1D launch](https://www.esa.int/ESA_Multimedia/Images/2025/11/Sentinel-1D_takes_to_the_skies)
- [Sentinel-1 orbital reconfiguration dates](https://dataspace.copernicus.eu/node/3949)

**Rainfall and water data:**
- [CHIRPS v3 (CHC)](https://www.chc.ucsb.edu/node/497)
- [CHIRPS v3 daily RNL in GEE](https://developers.google.com/earth-engine/datasets/catalog/UCSB-CHC_CHIRPS_V3_DAILY_RNL)
- [IMD rainfall in GEE (non-commercial note)](https://developers.google.com/earth-engine/datasets/catalog/IMD_RAINFALL)
- [IMD Pune gridded rainfall](https://imdpune.gov.in/cmpg/Griddata/Rainfall_25_NetCDF.html)
- [WaPOR data levels (FAO)](https://www.fao.org/in-action/remote-sensing-for-water-productivity/wapor-data/en)
- [WaPOR v3 in GEE](https://developers.google.com/earth-engine/datasets/catalog/FAO_WAPOR_3_L1_I_D)

**Satellite embeddings:**
- [Satellite Embedding dataset](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_SATELLITE_EMBEDDING_V1_ANNUAL)
- [Satellite Embedding tutorial](https://developers.google.com/earth-engine/tutorials/community/satellite-embedding-01-introduction)
- [AlphaEarth paper](https://arxiv.org/abs/2507.22291)
- [AlphaEarth GCS licence (CC-BY 4.0)](https://developers.google.com/earth-engine/guides/aef_on_gcs_readme)
- [IEEE Spectrum on AlphaEarth](https://spectrum.ieee.org/google-deepmind-alphaearth-foundations-ai)

**India programmes:**
- [Gujarat DCS rabi 2024-25](https://deshgujarat.com/2024/12/15/gujarat-govt-starts-digital-crop-survey-for-rabi-season-2024-25/)
- [Gujarat kharif 2026 DCS](https://www.newkerala.com/news/a/gujarat-begin-45-day-digital-crop-survey-covering-over-924.htm)
- [PIB on DCS kharif 2025](https://pib.gov.in/PressReleasePage.aspx?PRID=2225978)
- [YES-TECH (ICRISAT summary)](https://issca.icrisat.org/template/assets/pdf/49_Yield%20Estimation%20using%20Technology%20YES-TECH.pdf)
- [PIB on YES-TECH weight](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2089250)
- [Down To Earth on YES-TECH](https://www.downtoearth.org.in/amp/story/agriculture/can-technology-make-indias-crop-insurance-payouts-more-accurate)
- [Krishi-DSS launch](https://yourstory.com/2024/08/govt-launches-satellite-based-farm-decision-support-system)

**Yield:**
- [Cole et al., J. Dev. Econ. 2025 (Gujarat cotton)](https://ideas.repec.org/a/eee/deveco/v176y2025ics0304387825000148.html)
- [ESA: Sentinels for sustainable cotton](https://sentinel.esa.int/web/success-stories/-/sentinels-for-sustainable-cotton)
- [WOFOST introduction (WUR)](https://wur.nl/en/show/A-gentle-introduction-to-WOFOST.htm)
- [PCSE](https://github.com/ajwdewit/pcse)

**Methods already in code** (cited in module docstrings): Atzberger & Eilers 2011; Chen et al. 2004; Jönsson & Eklundh 2004 (TIMESAT); Sakamoto et al. 2005; Beck et al. 2006; Olofsson et al. 2014; Key & Benson (dNBR).
