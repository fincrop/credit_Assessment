# ESG & Carbon DMRV in Zucarto: Phases 1 and 2

**Last updated:** 28 Nov 2026
**Who this is for:**
- **The owner:** parts 1–6 cover what it does and how to use it.
- **Anyone maintaining the code:** parts 7–12.

**Where it lives:**
- **Console:** sidebar › ESG & Carbon DMRV (`/esg`).
- **Frameworks:** EUDR, VM0051, VM0047 and climate-risk exposure for lenders.
- **Backend:** `backend/esg_carbon/`.
- **Checklists:** `backend/common/packages/fi_knowledge/src/fi_knowledge/data/esg/`.
- **Methodology summaries:** `docs/methodologies/`.

**The one rule:**
- Zucarto **prepares evidence** for the client's team and an independent reviewer (the VVB, the "validation/verification body").
- It never certifies, never verifies, never decides that a product is deforestation-free or legal, and **never issues or states credits**.
- Every number it calculates is labelled indicative.

---

## Contents

1. [What we decided](#1-what-we-decided)
2. [What was built, at a glance](#2-what-was-built-at-a-glance)
3. [The frameworks](#3-the-frameworks)
4. [The automatic checks](#4-the-automatic-checks)
5. [The calculators](#5-the-calculators)
6. [How to use it, step by step](#6-how-to-use-it-step-by-step)
7. [Architecture](#7-architecture)
8. [Data model](#8-data-model)
9. [API](#9-api)
10. [Access rules](#10-access-rules)
11. [Tests and live checks](#11-tests-and-live-checks)
12. [Values to confirm, limits and what comes next](#12-values-to-confirm-limits-and-what-comes-next)

---

## 1. What we decided

| Decision (owner, 28 Nov 2026) | Choice |
|---|---|
| First product | **EU Deforestation Regulation (EUDR) check** plus the ESG project foundation |
| Carbon methodologies | **Both** Verra **VM0051** (improved rice management) and **VM0047** (afforestation, reforestation and revegetation) |
| Buyers | **All of them:** Bank / NBFC (climate risk), agribusiness (EUDR, BRSR supplier chain), carbon developers |
| AI provider | **Groq** (as in the owner's earlier Carbon_Credits_MRV project). Only methodology and ESG text is sent to it, never farmer personal data |
| Build approach | Phases 1 and 2 and the other ESG products as **one integrated design**, not separate apps |

**Inputs reviewed before building:**
- the "DMRV Compliance Copilot" blueprint (`backend/ESG_CarbonDMRV/*.docx`);
- the owner's red-team review of that blueprint;
- the separate Carbon_Credits_MRV project.

From the separate project we take **calculation ideas only, after its own audit's critical fixes**:
- buffer cap 25% → 35%;
- leakage floor 2% → 3%.

We do **not** take its "Nexus" module, its separate login, its job stack, or its credential files.

---

## 2. What was built, at a glance

| Piece | Phase | What it gives you |
|---|---|---|
| **ESG projects** | 1 | A project is a set of registered farms checked against one or more frameworks, for a period and an organisation |
| **Evidence register** | 1 | Every check result, document and field record stored with its sources, limits and review status. Re-running a check replaces the old result but keeps the history |
| **Requirement checklists** | 1 (EUDR), 2 (VM0051, VM0047) | Each requirement with its article or section reference, "satellite can show: yes / partly / no", and the task to do when satellites can't show it |
| **EUDR checks** | 1 | Plot location, deforestation-free since 31 Dec 2020, production period |
| **Downloads** | 1 | Evidence register (CSV), full evidence pack (JSON), plot geolocation (GeoJSON, 6 decimals) |
| **Review** | 1 | Set a status on any evidence ("Needs field check", "Accepted by team", "Submitted", external decisions recorded) with a note. A status on any requirement |
| **Carbon checks** | 2 | Land-use history, woody cover, rice seasons and flooding (radar), stocking-index time series (Landsat) |
| **Calculators** | 2 | VM0051 methane estimate (QA3) with every factor shown. VM0047 performance-benchmark maths |
| **Methodology summaries** | 2 | `docs/methodologies/VM0051_v1.1.md`, `docs/methodologies/VM0047_v1.1.md` |

---

## 3. The frameworks

Frameworks are **data, not code**. Each is one YAML file in `fi_knowledge/data/esg/`. Adding a framework means adding a file and, where needed, a check.

All three are marked **draft** until a methodology or legal specialist checks them against the official text. Texts are short paraphrases with a reference, never copied.

### 3.1 EUDR: EU Deforestation Regulation (`eudr.yaml`)

- **Source:** Regulation (EU) 2023/1115 as amended by 2025/2650.
- **Application:** from **30 Dec 2026** for large and medium operators, and 30 Jun 2027 for micro and small ones outside timber. The Commission confirmed in May 2026 that there is no further delay.
- **Cut-off date:** 31 Dec 2020.
- **Commodities:** cattle, cocoa, coffee, oil palm, rubber, soya, wood.

| Requirement | Article | Satellite | Automatic check |
|---|---|---|---|
| EUDR-GEO Geolocation of every plot | 9(1)(d) | yes | `geolocation` |
| EUDR-DF Deforestation-free since 31 Dec 2020 | 3(a), 2(13) | partly | `deforestation_free` |
| EUDR-PERIOD Production date or period | 9(1)(e) | partly | `production_period` |
| EUDR-COUNTRY Country and region | 9(1)(c) | yes | `geolocation` |
| EUDR-PRODUCT Product and quantity | 9(1)(a)-(b) | no | (documents) |
| EUDR-SUPPLY Suppliers and customers | 9(1)(f)-(g) | no | (documents) |
| EUDR-LEGAL Legal production | 3(b), 2(40), 9(1)(h) | no | (land records, permits) |
| EUDR-RISK Risk assessment | 10 | partly | (team) |
| EUDR-MITIGATE Risk mitigation | 11 | partly | (field / audit) |
| EUDR-DDS Due-diligence statement | 4(2), 33 | no | (operator files it) |

### 3.2 VM0051 v1.1: improved rice management (`vm0051.yaml`)

- Active since 14 Jul 2026. The summary is in `docs/methodologies/VM0051_v1.1.md`.
- **16 requirements:**

| Requirements | Covered by |
|---|---|
| Main activity (AWD, single drainage or direct seeding); same rice seasons per year; exclusions; look-back baseline; season length | `rice_water_regime` |
| No native-ecosystem clearing in 10 years | `land_history` |
| Area per unit | `geolocation` |
| 5% quantity rule, controlled irrigation, legal and regulatory surplus, barrier/investment analysis, common practice (20% or less), QA3 estimate, training, monitoring plan | Field tasks and documents |
| Residue burning, baseline and project | `residue_burning` |

- The file also holds the **QA3 factors** with their IPCC source tables (see [section 5.1](#51-vm0051-methane-estimate-qa3)).

### 3.3 VM0047 v1.1: trees (`vm0047.yaml`)

- Active since 14 May 2025. The summary is in `docs/methodologies/VM0047_v1.1.md`.
- **15 requirements:**

| Requirements | Covered by |
|---|---|
| Approach per area; woody cover under 10% (census-based) | `woody_eligibility` |
| Not managed forest in 10 years; site preparation did not clear | `land_history` |
| Continuous cropping; stocking index | `stocking_index` |
| Performance benchmark | `performance_benchmark` (control plots, matching, PB) |
| Start date, t = 0 stocks, census of planting units, regulatory surplus, investment analysis, common practice (under 15%), leakage, field biomass plots | Field tasks and documents |

**How the area-based credit works** (Eq. 32, confirmed from the PDF):
- The project's measured carbon gain is multiplied by **(1 − PB)**.
- **PB = control slope ÷ project slope** when the difference is significant (|Z| ≥ 1.96).
- **PB = 1** (nothing credited) when the difference is not significant.
- **PB = 0** when the control slope is not significant or is negative.

### 3.4 Climate-risk exposure for lenders (`climate_risk.yaml`)

- **Context:** RBI climate finance and climate-risk management directions, 28 Nov 2025.
- These rows are the platform's own working checklist around physical risk, **not the text of the directions**. They carry no section numbers until someone maps them.

| Requirement | Satellite | Check |
|---|---|---|
| CR-LOCATE Borrower farms located | yes | `geolocation` |
| CR-PHYSICAL Hazard exposure per farm | yes | `climate_exposure` |
| CR-PORTFOLIO Concentration by district | yes | `climate_portfolio` |
| CR-MITIGANT Irrigation, insurance, diversification | partly | (records) |
| CR-SCENARIO Forward-looking scenarios | no | (scenario analysis) |
| CR-GOVERN Board policy, credit-risk integration | no | (documents) |
| CR-DISCLOSE Disclosure inputs | partly | (evidence pack export) |

---

## 4. The automatic checks

Each check runs over **all plots of a project in one Earth Engine request**, then stores **one evidence item per plot**. Every item carries:

| Field | What it holds |
|---|---|
| **verdict** | Plain-language outcome |
| **risk** | low / review / high / unknown |
| **status** | Starting review status; the software never sets "Accepted" |
| **result** | The numbers behind the verdict |
| **provenance** | Datasets, versions, resolution, method, thresholds, run time |
| **limitation** | In plain words, what it cannot show |

Plots recorded only as a pin are listed as "not assessed: draw or confirm the boundary".

| Check | Used by | Data | Verdicts (risk) | Main limits |
|---|---|---|---|---|
| `geolocation` | EUDR, VM0051 | Field Registry geometry | complete (low) · needs a polygon above 4 ha (high) · missing (high) | Checks the geometry only, not who farms the plot. Coordinates are exported with 6 decimals |
| `production_period` | EUDR | Declared sowing and harvest; Farm Monitoring harvest window | declared (low) · partial (review) · missing (high) | Declared dates are a statement; satellite windows are estimates |
| `deforestation_free` | EUDR | **JRC Global Forest Cover 2020** (10 m, the EU's reference map; newest version found, V3 then V2 then V1) and **Hansen/UMD Global Forest Change** (30 m; 2025 v1.13, then 2024, then 2023) | no forest at cut-off (low) · forest at cut-off (review, field check) · tree loss after cut-off (review, specialist) · loss of forest after cut-off (high, field check) · not assessed | Can miss small forest patches, maps coffee, rubber or orchards as forest, and misses loss smaller than one 30 m pixel |
| `land_history` | VM0051 (no clearing in 10 years), VM0047 (no forest in 10 years) | JRC forest 2020, Hansen tree cover 2000 (30% canopy or more), Hansen loss since the look-back start | no clearing (low) · forest in look-back (review) · clearing in look-back (high) | Maps don't show land designation ("managed forest"), can map orchards as forest, and miss very small clearing |
| `woody_eligibility` | VM0047 | **ESA WorldCover** v200 (10 m, 2021) tree and shrub classes | census-eligible, under 10% woody (low) · area-based only, 10% or more (review) | Scattered farm trees and young plantings can be under-mapped; the census is the record |
| `rice_water_regime` | VM0051 | **Sentinel-1** GRD radar, VV and VH, field mean per scene, from 3 years before the start until now | rice detected: review if dry periods aren't observable, low if the revisit is 4 days or less · no rice signal (high) · not assessed (fewer than 10 looks) | Not a methane or water-depth measurement. At 6–12 days apart it **cannot see AWD dry periods** (VM0051 Appendix 4 cites 2–4 days), so it asks for the farmer logbook and water tube. It doesn't separate irrigated from rainfed or deep-water rice |
| `residue_burning` | VM0051 (VM51-BURN) | **Sentinel-2** burn ratio (NBR), NDVI and water index (MNDWI), field mean per clear look (20 m); **NASA FIRMS** fire detections within 1 km; from 3 years before the start until now | burning detected: a scar with a fire after the start (high) · possible burning: a scar without a fire, or a fire nearby (review) · no burning seen (low) · no crop seen: the field never reaches NDVI 0.4, so check the boundary · not assessed (fewer than 8 clear looks) | Cloud can hide short-lived scars; FIRMS pixels (about 1 km) are bigger than smallholder fields, so a nearby fire may be a neighbour's |
| `climate_exposure` | Climate risk | **CHIRPS** daily rain 1991 onwards (5 km), **ERA5-Land** daily maximum temperature (9 km), **JRC Global Surface Water** (30 m) | exposure low / medium / high (index 0–100) | History, not forecast or credit score; gridded rain smooths extremes; irrigation and insurance change real impact |
| `climate_portfolio` | Climate risk (project level) | The per-farm results | summarised: farms and area by level, district table, leading hazard | Same limits as the farm results |
| `performance_benchmark` | VM0047 (project level) | Landsat stocking index for 30 project cells and 400 donor-pool cells; RESOLVE biomes; FAO GAUL states | benchmark computed · control match failed · matched, awaiting years · not assessed | See [section 5.3](#53-vm0047-control-plots-and-the-real-benchmark-performance_benchmark-check); tenure, incentive and AFOLU layers not applied |
| `stocking_index` | VM0047 | **Landsat 5/7/8/9** Collection 2 surface reflectance, cloud and shadow masked, **median NDVI January–April** each year, start − 10 to now | series ready (low) · series partial: a required time point is missing (review) · not assessed (fewer than 3 years) | NDVI saturates in dense canopy and reacts to crops and weeds as well as trees; relative change only, never a carbon stock |

### 4.1 How the rice check works

**Flooding:** the field mean is VV below **−15 dB** or VH below **−22 dB**.
- Open water reflects the radar away, so transplanted or flooded rice reads very low.
- These are field-mean values; single 10 m water pixels go much lower.

**A season is counted when:**
1. a flooded spell ends (that's "establishment");
2. VH then **rises by at least 4 dB within 25–110 days** (the canopy growing);
3. after the peak, a **3 dB drop** marks the harvest estimate.

**Season length:**
- Any length above **170 days** is not reported, because a following rabi crop hides the harvest.

**Reported:**
- seasons per calendar year, and whether that number stays the same each year (VM0051 condition 6);
- establishment, peak and harvest estimates, and the season length (VM0051's `Lt`);
- the radar revisit (median and largest gap).

**AWD dry periods:** only treated as observable when the median gap is **4 days or less**.

### 4.2 How the burn check works

A **burn scar** is counted when all of these hold:
- the field's NBR falls by at least **0.15** from the **median of its looks in the previous 30 days**;
- that earlier level looked like crop or residue (**NBR 0.05 or more**);
- the new value is **below 0.10**, with **NDVI below 0.35** (bare or stubble);
- the scar is **still there at the next look within 15 days**, unless a fire detection backs it up. One-image dips are ignored.

**Flooding is not burning:** a drop to standing water (MNDWI above 0) is counted separately as flooding, so transplanting floods are not reported as burns.

**Confirmation:** a scar is "confirmed" when a FIRMS fire falls between the two looks (±3 days).

**Baseline and project:** events are split by the project start date. VM0051 can only credit avoided burning where the baseline shows burning, and burning after the start is flagged high for a field check.

### 4.3 How climate exposure is scored

| Hazard (weight) | Metric | Medium from | High from |
|---|---|---|---|
| Drought (35%) | Share of June–September monsoons below **80%** of the farm's own 1991–2020 mean (IMD "deficient"). The CV is also reported | 0.15 | 0.30 |
| Heat (25%) | Days a year at **40 °C** or more, last 10 years; change from the decade before | 10 | 30 |
| Heavy rain (20%) | Days a year with **64.5 mm** or more, 1991 onwards (a lower bound, since gridded rain smooths extremes) | 1 | 3 |
| Flood / waterlogging (20%) | Surface-water occurrence on the farm since 1984, % | 5 | 25 |

**Scoring:**
- **Per hazard:** 0–40 below the medium threshold, 40–70 between medium and high, 70–100 above, interpolated.
- **Index:** the weighted mean. Low under 35, medium under 60, high from 60.
- Every hazard at medium or high is listed as a reason code.

**Portfolio roll-up:**
- farms and area by level, and the share of area at high exposure;
- a district table sorted by mean index;
- how many farms have each hazard at medium or higher.

Climate grids are coarser than farms, so neighbouring farms share most numbers.

### 4.4 Stocking-index time points

VM0047 Appendix 1 needs stocking-index values at three historic times:
- one between t = −10 and −8;
- one between −8 and −1;
- t = 0.

The check reports which are present, the trend before the project, and the trend since the start.

---

## 5. The calculators

Both live in `backend/esg_carbon/calc.py`. They return the inputs, every factor, each step, and the note "Indicative estimate … Not a credit figure".

### 5.1 VM0051 methane estimate (QA3)

Equations 6–8, 29 and 31, per quantification unit (a group of fields, or one row per plot):

```
EF  = EFc × SFw × SFp × SFo                (kg CH4/ha/day)
SFo = (1 + Σ rate × CFOA) ^ 0.59            (organic amendments; baseline straw 5 t/ha)
E   = EF × Lt × 10⁻³ × GWP_CH4              (t CO2e/ha)
reduction = (E_baseline − E_project) × area
```

| Factor | Value used | Source |
|---|---|---|
| EFc (continuously flooded, no amendments) | South Asia **0.85**; global **1.19**; or a country-specific value with its source | IPCC 2019 Table 5.11 |
| SFw (water regime in season) | continuous 1.00 · single drainage **0.71** · multiple drainage / AWD **0.55** | IPCC 2019 Table 5.12, quoted in VM0051 §9.1 |
| SFp (pre-season) | not flooded under 180 days **1.00** · over 180 days **0.89** | IPCC 2019 Table 5.13, quoted in VM0051 §9.1 |
| CFOA (organic amendment) | straw under 30 days 1.00 · straw over 30 days **0.19** · compost 0.17 · farmyard manure 0.21 · green manure 0.45 | IPCC 2019 Table 5.14 |
| GWP of CH4 | default **28** (IPCC AR5); the user can change it | The VCS Standard in force decides |
| Uncertainty | **15%** for QA3 projects of 60,000 t CO2e a year or less | VM0051 §8.5 |

**Above 60,000 t a year:**
- No net figure is shown.
- Country-specific factors and the Eq. 38 uncertainty deduction are required.

**Only soil methane is estimated.** N2O, fossil fuel, liming, burning and leakage are not included yet.

On a rice project page: **Methane reduction estimate** → **One row per plot** → set the regimes, days and straw → **Calculate** → **Save as evidence** (it is stored against VM51-QA3).

### 5.2 VM0047 performance benchmark

From Appendix 1:

| Function | Equation | What it does |
|---|---|---|
| `idw_weights` | A1 | Control-plot weights, inverse of distance, summing to 1 |
| `wls_slope` | A5/A6 | Weighted trend of the stocking index, with its standard error and p-value |
| `performance_benchmark` | A7, A8 | Z-test, PB and the creditable share (1 − PB) |
| `removals_with_pb` | 32 | ΔC × (1 − PB) × (1 − uncertainty) − leakage − project emissions |

API: `POST /v1/esg/calc/vm0047-benchmark` with the control and project series.

### 5.3 VM0047 control plots and the real benchmark (`performance_benchmark` check)

Added later on 28 Nov 2026 (Phase 2). It runs with **Run checks** on any VM0047 project and stores **one result for the whole project** (not per plot) against VM47-PB. File: `backend/esg_carbon/benchmark.py`.

**Steps, following Appendix 1:**

| Step | What happens | Setting |
|---|---|---|
| 1. Project plots | **30 random 30 m cells** (one Landsat pixel each) inside the project's plot boundaries | `N_PROJECT = 30` |
| 2. Donor pool | Area within **100 km** of the project centre, in the **same biome** (RESOLVE Ecoregions 2017) and the **same state** (FAO GAUL 2015 level 1), outside the project (60 m margin). **400 random candidate cells** | `RADIUS_KM`, `N_CANDIDATES` |
| 2. Stocking index | Every cell's January–April Landsat NDVI for each year from start − 10 to now, all cells in one Earth Engine request | Same index as the `stocking_index` check |
| 2. Matching | Covariates: SI mean in t−10..−8, mean in t−8..−1, and SI at t0, standardized. Each project cell takes its **k = 3** nearest candidates **without reuse**, weighted by 1/distance (Eq. A1) | `K_START = 3` |
| 3. Match quality | Standardized difference of means **≤ 0.25** for all three covariates (Eq. A2). If not, k is lowered to 2, then 1; each attempt is recorded | `MAX_SDM = 0.25` |
| 4–5. Trends | Weighted least-squares slopes of SI from t = 0 for controls and project. A matched set counts in a year only if the project cell and all its controls have a value then (Eqs. A3–A6) | |
| 6. Benchmark | Z-test (A7), PB (A8), creditable share = 1 − PB (Eq. 32) | |

**Possible results:**

| Verdict | Meaning |
|---|---|
| **Benchmark computed** | Shows PB, the creditable share, Z, slopes, and a chart of project vs matched controls |
| **Control match failed** | Needs a specialist; the fix is to widen the pool by 100 km or review the covariates |
| **Matched, awaiting years** | Valid match, but no annual value after the start yet |
| **Not assessed** | E.g. Earth Engine was not reachable |

Fewer than 30 project cells (VM0047's minimum) is flagged.

**Recorded so a VVB can repeat it:** every matched set (project cell and control coordinates and weights), the SDM values, the k attempts, the random seed, and the donor-pool context (biome, ecoregion, state, radius).

**What it does not apply yet** (reported in the result's limits, never assumed):
- land tenure classes;
- tree-planting incentive programmes;
- registered AFOLU project areas;
- **official** jurisdiction maps (VM0047 asks for government sources; GAUL is an open global layer).

The project team must review these.

**Live check (28 Nov 2026), two cropland squares near Beed, start 2022:**
- **Sampling:** 30 project cells; candidates from the *Deccan thorn scrub forests* ecoregion (Deserts & Xeric Shrublands biome), Maharashtra.
- **Match:** valid at k = 3, with SDM 0.018 / 0.026 / 0.066.
- **Slopes:** project +0.0125 per year, controls +0.0090 per year; Z = 0.74, not significant.
- **Result:** PB = 1, **0% creditable**. That is the correct answer for unplanted cropland that behaves like its surroundings.
- **Time:** about 95 seconds.

---

## 6. How to use it, step by step

1. **Register the farms** in Farm Monitoring (draw, upload or import from AgriStack). ESG checks run on those boundaries.
2. **ESG & Carbon DMRV › New project:**
   - give it a name;
   - tick the frameworks (EUDR, VM0051, VM0047; several are allowed);
   - choose the commodity and the period. **For carbon projects, the period start is the project start date**, and the look-back windows are counted from it;
   - select the farms.
3. On the project page, choose the framework tab and press **Run checks**. The page shows progress and updates itself.
4. **Read the results:**
   - the **map** is coloured by plot risk;
   - the **plot table** is highest risk first; open a plot for its sources, limits, charts (stocking index, rice seasons) and review controls;
   - the **requirement checklist** shows satellite capability, status, coverage ("2/3 plots checked"), and what to do.
5. **Fill the gaps:** open a requirement, **Record evidence** (document, field visit or record, with a reference and an optional plot), and set the team status.
6. **Review:** set evidence statuses (e.g. "Needs field check" → after the visit, "Accepted by team"). Record external reviewer decisions as they arrive.
7. **Rice projects:** use the **methane reduction estimate** and save it as evidence.
8. **Download:** the evidence register (CSV), the evidence pack (JSON), and plot geolocation (GeoJSON) for the operator's due-diligence statement.

**Who can do this:**
- Super Admin, Bank / NBFC, Agribusiness and ESG / Carbon logins.
- An **organisation head** sees all the organisation's projects; a **field executive** sees their own.
- Another organisation's farms can't be added to a project (see `docs/organizationsetup.md`).

---

## 7. Architecture

```
Console (Next.js)                       Gateway (FastAPI, behind the service key)
/esg, /esg/[projectId]   ── /api/esg/* proxy ──>  /v1/esg/*   (esg_carbon/api.py)
  adds X-Scope-Org / X-Scope-User / X-Actor           │
  (organisation scope; never set by a browser)        ├─ service.py     run_checks · requirement_matrix · pack
                                                      ├─ frameworks.py  reads fi_knowledge/data/esg/*.yaml
                                                      ├─ checks.py      geolocation · production_period · deforestation
                                                      ├─ landcover.py   land_history · woody_eligibility
                                                      ├─ rice.py        Sentinel-1 rice seasons
                                                      ├─ stocking.py    Landsat stocking index
                                                      └─ calc.py        VM0051 QA3 · VM0047 benchmark maths
                                                      │
                     fi_platform.storage (Supabase Postgres) ── esg_projects, esg_evidence, parcels, parcel_state
                     Earth Engine (same service account as the rest of the platform)
```

**How the pieces fit:**
- **One project, several frameworks.** The same farms can carry an EUDR statement and a VM0047 programme; checks shared by two frameworks run in each.
- **A new framework** is a YAML checklist plus any new check it names. The check is added in one place (`service._run_one` and `ORDER`).
- **Data sources are injectable** (`service.Providers`, the API's `get_providers`), so tests never call Earth Engine and another data source can be swapped in later.
- **Shared organisation scope:** `common/request_scope.py` (moved out of Farm Monitoring) gives both components the same organisation scope and the same storage connection.
- **Background runs:** check runs use FastAPI background tasks with progress kept in memory. The results themselves are stored; a server restart only forgets the progress display.

---

## 8. Data model

Two new collections, defined in `fi_platform.storage`. They work on Supabase, Mongo or in memory, and the tables are created automatically at start-up. The migration is `backend/farm_monitoring/supabase/migrations/0002_esg_carbon.sql`.

**`esg_projects` (`EsgProject`):**

| Field | Meaning |
|---|---|
| `project_id` | Project ID |
| `tenant`, `org_id`, `created_by` | Who owns it (organisation rule) |
| `name` | Project name |
| `frameworks[]` | e.g. eudr, vm0051, vm0047 |
| `parcel_ids[]` | The farms in the project |
| `commodity`, `country` | What is produced, and where |
| `period_start`, `period_end` | Period; the start is the project start date for carbon projects |
| `status` | active or archived |
| `notes` | Free text |
| `requirement_status{}` | The team's status and note per requirement |
| `created_at`, `updated_at` | Timestamps |

**`esg_evidence` (`EvidenceItem`):**

| Field | Meaning |
|---|---|
| `evidence_id`, `project_id`, `parcel_id`, `framework` | What it belongs to |
| `check` | Which check produced it (empty for uploads) |
| `requirement_ids[]` | Requirements it supports |
| `kind` | rs_check / record / document / field / calculation |
| `title`, `verdict`, `result{}` | The outcome; `result.risk` holds low / review / high / unknown |
| `provenance{}` | Sources, method, thresholds, run time |
| `limitation` | What it cannot show |
| `status` | One of 12 statuses (below) |
| `created_by`, `reviewed_by`, `reviewed_at`, `review_note` | Who made it and who reviewed it |
| `superseded` | True once a newer run of the same check replaces it |

**The 12 evidence statuses** (from the DMRV blueprint):
- not assessed · missing · available, not reviewed · quality checked · sufficient (internal)
- insufficient · needs field check · needs specialist · accepted by team
- submitted for review · accepted by external reviewer · rejected by external reviewer

The external decisions are only ever *recorded*, never set by the software.

---

## 9. API

All routes are under `/v1/esg`, behind the service key. The console reaches them through `/api/esg/*`, which adds the organisation scope.

| Method and path | Purpose |
|---|---|
| `GET /frameworks`, `GET /frameworks/{id}` | Checklists (with QA3 parameters for VM0051) |
| `GET /projects`, `POST /projects` | List (scoped) and create |
| `GET /projects/{id}`, `PATCH /projects/{id}` | Detail with per-framework checklist and plot rows; edit name, farms, frameworks, period, archive |
| `POST /projects/{id}/checks` `{framework}` | Run that framework's checks in the background; returns a `run_id` |
| `GET /runs/{run_id}` | Run progress |
| `GET` / `POST /projects/{id}/evidence` | List (filter by framework, plot); record a document, field visit, record or calculation |
| `PATCH /evidence/{id}` `{status, note}` | Review |
| `PATCH /projects/{id}/requirements/{req}` `{status, note}` | The team's status: open / in progress / accepted / not applicable |
| `GET /projects/{id}/pack?framework=&format=json\|csv\|geojson` | Evidence pack, register, geolocation |
| `POST /calc/vm0051` | QA3 methane estimate |
| `POST /calc/vm0047-benchmark` | Benchmark maths from series |

---

## 10. Access rules

| Role | Opens ESG & Carbon? | Notes |
|---|---|---|
| Super Admin | Yes | Sees every client's projects |
| Bank / NBFC | Yes | For climate risk and EUDR |
| Agribusiness | Yes | For EUDR and BRSR |
| ESG / Carbon | Yes | Also gets **Farm Monitoring**, to register project farms |
| Cluster-level user, Farmer | No | |

- Inside a client, the organisation rule applies to projects, evidence and runs. It is enforced in the backend.

---

## 11. Tests and live checks

### 11.1 Automated tests (28 Nov 2026)

| Suite | Result |
|---|---|
| Whole backend (`pytest` in `backend/`) | **591 passed**, 1 skipped. The one failure, `test_fused_features`, was already failing before this work |
| `esg_carbon/tests/test_esg_eudr.py` | 11 tests: EUDR checklist; the six forest-screen verdict cases; the 4 ha polygon rule; Earth Engine failure → "not assessed"; checks → evidence → checklist → plot rows → pack, CSV and GeoJSON (6 decimals); re-runs supersede; organisation scope through the full request path; recorded evidence and review |
| `esg_carbon/tests/test_esg_carbon.py` | 23 tests: climate checklist, hazard scoring and reason codes, portfolio roll-up by district; burn scar with fire split by period, a fire nearby without a scar, harvest alone is not a burn, flooding is not a burn; control matching without reuse, match-quality failure and the k fallback, PB = 0 / 1 from synthetic donor pools, "matched, awaiting years"; VM0051 and VM0047 checklists name real checks; rice detection (two seasons a year, season length, sparse revisit never claims AWD, no rice when dry); land-history and woody-cover verdicts; stocking-index trends and time points; VM0051 QA3 **matches a hand calculation**; benchmark (weights, PB = 0 / 1 / ratio, Eq. 32); VM0051 and VM0047 project runs; calculator endpoints |
| `fi_platform` storage tests | Include ESG project scoping and re-run superseding |
| `npm run smoke` (frontend) | Access rules: ESG for bank, agribusiness and esg roles; not for cluster users or farmers |
| Type check and production build | Pass (47 pages) |

### 11.2 Live checks on Earth Engine

Small test squares, 28 Nov 2026:

| Check | Place | Result |
|---|---|---|
| Deforestation | Nagarhole National Park | 100% forest at cut-off → "forest at cut-off" |
| Deforestation | Beed cropland | No forest → low risk |
| Land history | Nagarhole / Beed | forest in look-back / no clearing |
| Woody cover | Nagarhole / Beed | 100% woody → area-based only / 0% → census-eligible |
| Rice radar | Krishna delta paddy | Rice detected in **2023, 2024 and 2025** (one kharif season each): established Aug–Sep, canopy peak Nov–Dec, harvest left blank because a rabi crop follows |
| Rice radar | Beed | No rice signal |
| Stocking index | Beed square | 13 years of January–April Landsat NDVI (2014–2026), with the trend before and after the start |
| Residue burning | Six squares near Sangrur, Punjab, Aug 2023 – Jan 2025 | Two non-crop squares set aside ("no crop seen"). The four paddy–wheat fields show scars in **early November** (paddy residue) and **mid-April** (wheat residue), the two Punjab burning seasons. November scars confirmed by FIRMS fires on the same days (e.g. 5, 6 and 12 Nov 2023; 10 and 15 Nov 2024) |
| Residue burning | Beed | No burning seen |
| Climate exposure | Beed / Kodagu / Sangrur / Krishna delta | Beed low (26; 22 days ≥40 °C, +2.8 vs previous decade); Kodagu low (33; very heavy rain, 15 days a year); Sangrur **medium** (47; drought variability CV 0.48, 26 hot days); Krishna low (19) |
| Performance benchmark | Two Beed cropland squares, start 2022 | 30 cells matched (k = 3, valid); Z = 0.74; PB = 1, 0% creditable (unplanted cropland behaves like its controls) |

**Corrections these live runs led to:**
- The forest maps' newest versions are used first. The newest forest map is stored as a single image, not a collection, and is now handled.
- Landsat dates are kept through the processing step.
- The rice flooding threshold was loosened from VV −17 to **VV −15 or VH −22** after inspecting real values: the Krishna crop was missed at −17.
- Seasons over 170 days are not reported as a length.
- **Climate data:** sampling at the grids' own 5–11 km scale left tiny farm polygons empty. They are now sampled at 100 m, which reads the cell the farm sits in.
- **Burn check:** the first version compared one image with the next. On a non-crop square it reported single-image blips as scars, and it treated transplanting floods as scars. It now uses the median of earlier looks, requires the scar to persist, excludes water, and sets aside non-crop fields.

---

## 12. Values to confirm, limits and what comes next

### 12.1 Values to confirm

| Item | Current value | Why it needs a check |
|---|---|---|
| GWP of CH4 | Defaults to 28 (IPCC AR5) | Use the value in the VCS Standard in force |
| IPCC Tier 1 EFc | South Asia 0.85 / global 1.19 | Typed from the 2019 Refinement; check against Table 5.11. Projects above 60,000 t a year need country-specific values |
| CFOA factors | As listed in 5.1 | Check against Table 5.14 |
| Deforestation screen thresholds | 10% forest share; loss of 0.05 ha **and** 2% of the plot | Screening settings, not regulatory values |
| Rice radar thresholds | VV −15 / VH −22 dB flood; +4 dB growth; −3 dB harvest; season ≤ 170 days | From rice radar literature plus one live check; calibrate with labelled fields |
| Stocking-index window | January–April | Change it for regions with a different dry season |
| All three checklists | Marked draft | Need specialist review against the official texts |

### 12.2 Known limits

- **Global maps have known errors** (tree crops mapped as forest, small patches missed). Flagged plots need records, older imagery or a field visit.
- **Sentinel-1 cannot prove AWD dry periods** at its revisit. Farmer logbooks and water-tube readings are the evidence.
- **The JRC 2020 forest map** is marked deprecated in Earth Engine without a named successor. The newest version found is used; check the JRC catalogue occasionally.
- **No file uploads yet:** evidence records hold a reference (link, document number).
- **Check-run progress is kept in memory:** a server restart forgets the progress display, but not the results.
- **The methodology PDFs** in `backend/ESG_CarbonDMRV/methodologies/` are for internal reference; don't redistribute them.

### 12.3 What comes next (Phase 2, continuing)

1. ~~VM0047 control plots and the real benchmark~~: **done**, see [section 5.3](#53-vm0047-control-plots-and-the-real-benchmark-performance_benchmark-check). Still to come for it: load official state, ecoregion, tenure and incentive layers when the client provides them; automatic 100 km pool widening.
2. ~~Straw-burning detection~~: **done** (`residue_burning`, `backend/esg_carbon/burning.py`; see [section 4.2](#42-how-the-burn-check-works)).
3. ~~Climate-risk exposure for lenders~~: **done** (`climate_exposure`, `climate_portfolio`, `backend/esg_carbon/climate.py`; see [section 4.3](#43-how-climate-exposure-is-scored)). Still to do: bring credit-assessment farmers' plots into projects directly, and forward scenarios.
4. **BRSR supplier-chain summary** for listed agribusiness.
5. **Groq copilot:** answers grounded in these checklists with section citations, and draft monitoring-plan sections. Human approval is required, and no farmer personal data is sent.
6. **Evidence file uploads** to the Supabase bucket.
