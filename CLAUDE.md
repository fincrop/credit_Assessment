<!-- Project brief for Claude sessions. Source copy: C:/Users/gopik/Documents/Mann Deshi/agribegri/FARM_INTELLIGENCE_HANDOFF_BRIEF.md (24 Nov 2026). Do not commit or push until IP (G1) is cleared. -->

# Farm Intelligence API: handoff brief for the build session

**As of:** 24 Nov 2026 (revised the same day for the pan-India design: sections 2, 4.14–4.18, WP1, 9, 10; revised 26 Nov 2026 for location-driven knowledge and GEE-only imagery: 4.11, 4.14, WP1, 9; and for the operator-console track: 8; and for the component layout and Supabase storage: 4.10, 4.15, 5, 8, 9, 10)
**Owner:** Gopikrishna (founder and builder)
**Read this first.** It replaces guesswork about scope, focus region, decisions already taken and build order. Where it conflicts with your own assumptions, this brief wins. Only the owner can change a decision marked **DECIDED**.

---

## 0. How to use this brief

1. Read sections 1–4 before touching code. They give the *why*, the *where* and the *decisions*.
2. Use section 5 (code map) and section 6 (confirmed defects) to find your way in the repo.
3. Work the packages in section 8, in order. Each one has acceptance criteria.
4. Section 9 lists open decisions, each with a default you should use so you are never blocked.
5. Follow section 10 (working rules) at all times.

**Repo:** `C:/Users/gopik/Downloads/agri_credit_pipeline` (git remote `github.com/fincrop/credit_Assessment`)

**Business and requirements pack:** `C:/Users/gopik/Documents/Mann Deshi/agribegri/`

**Architecture notes:** "Farm Intelligence API — Full-Scale Architecture Notes". This brief summarises them and supersedes them where newer code findings are included (section 6).

**Pan-India architecture doc (24 Nov 2026, supersedes the notes on structure):** https://claude.ai/artifact/98X3hRUskEWx56BD7EyMtL. It has four tabs: Architecture, Methods (12 processing steps), Data structures (models and API contracts) and Build steps (WP1–WP9 checklists). The Build steps tab is the working checklist. This brief stays the authority for decisions and guardrails.

---

## 1. What we are building and why

- **The company.** We are building an independent **Farm Intelligence API** company. It sells satellite and agronomic intelligence as APIs. It is *not* a consulting project, and it is *not* a fork of AgriBegri's tech.
- **Anchor customer: AgriBegri.** AgriBegri TradeLink, Rajkot, is an agri e-commerce company with 500K+ app downloads, 6,500+ SKUs and a dealer network called "Kendra".
  - It wants to **consume APIs** for its **Farmer Plus** subscription and for four revenue streams.
  - It explicitly does **not** want to build a geospatial stack, train models or run satellite pipelines.
- **Who owns what.**
  - The **API supplies signals and evidence**: field state, crop, stage, stress, risk, alerts, aggregates.
  - **AgriBegri owns the farmer conversation**: advice wording, product recommendations with CIB&RC label checks, WhatsApp, voice agent (Sarvam), outbound calls, Crop Doctor photo diagnosis, renewal and e-commerce.
  - Do not build those.
- **The moat.** It is *not* the models. It is a **verified, season-by-season record per parcel** for Saurashtra smallholders, plus the feedback loop:
  - farmer labels (declared crop, sowing date, photos, yield) → Gujarat training data;
  - loan repayments → a calibrated risk index.
  - Every design choice should strengthen that loop.
- **IP guardrail.**
  - Whether the former employer has any claim on this repo is **not yet cleared** (G1).
  - Local development is fine. **Do not push, publish, or share code or repo contents externally** until the owner says so.

---

## 2. Coverage and first deployment (DECIDED, revised 24 Nov 2026)

**The platform is designed for all of India.** Nothing about a region, crop or season may live in code. It lives in the **Knowledge Library** (`fi_knowledge`), keyed by crop × agro-climatic zone × season × establishment × water regime. Each value carries a citation and a status. Every crop-dependent output reports a **readiness level** (L0 none → L1 inherited/template → L2 literature-sourced and reviewed → L3 label-calibrated → L4 passes blocked validation at 85% or more). Expanding to a new state means adding packs, collecting labels and passing validation, not writing new code.

**Saurashtra is the first deployment, not a design limit.** The table below describes that deployment.

| Item | Value |
|---|---|
| First deployment | **Gujarat, Saurashtra.** Pilot in **Rajkot district** first, 2–3 districts by end of the pilot, 1–2 talukas for the first farmers |
| Kharif crops (Jun–Nov) | **Cotton (primary)**, **groundnut**, castor |
| Rabi crops (Nov–Mar) | **Cumin**, wheat, chickpea (gram) |
| Mandis | Rajkot, Gondal, Unjha (cumin) |
| Projection | Local UTM zone per village grid (`raster/grid.utm_epsg`). India spans UTM 42N–47N, and Rajkot falls in 42N (EPSG:32642). Never hard-code a zone |
| Typical plot | 1–2 acres (0.4–0.8 ha), about 40–80 Sentinel-2 pixels before the inset. Many plots are near the 10 m limit |
| Pilot | **Kharif 2027 (May–Nov 2027).** 1,000 Farmer Plus members, 20–30 Kendra dealers, one partner NBFC for lending |
| Advisory cadence | Field checked **every 5 days** for 22 advisory weeks per season |
| Kharif cotton stage calendar (from AgriBegri model) | Join/pre-sowing May–Jun · sowing Jun–Jul · vegetative Jul–Aug · flowering Sep · harvest Oct–Dec · sale from Oct |
| Pest thresholds AgriBegri uses (ICAR-CICR) | Whitefly 8–10 adults/leaf · jassid 2 nymphs/leaf · pink bollworm 8 moths/trap/night for 3 nights |

**Important:** current models and tests are **Maharashtra-centric** (Marathwada cotton and soybean; Dhaswadi, Bhojgaon and other MH villages). Nothing in the repo is trained or validated for Saurashtra. Castor and cumin are missing everywhere. Chickpea exists only as "Gram", and wheat has no reference curve. Never assume an MH result transfers to Gujarat, or any zone's result to another zone. Marathwada becomes the first *data* pack (today's hard-coded values moved into `fi_knowledge`), and its outputs must stay byte-identical when that move happens.

---

## 3. What AgriBegri needs (summary)

Full detail lives in the architecture notes (§3) and in the source files listed in section 11. Each need is marked **Ours** (we build it) or **Theirs** (AgriBegri builds it on top of our signals).

**Farm level: this is where revenue starts, so build first**

| # | Need | Ours / Theirs | Base in repo |
|---|---|---|---|
| R1 | Pin/draw → validated parcel, `parcel_id` | Ours | `parcel_viability`, `land_cover_gate`, `GeometryUtils.validate_farm_geometry`, `plot_key` |
| R2 | Crop, sowing date, current stage per field | Ours | Raster engine sowing posterior / stage / harvest window; `crop_verification` |
| R3 | 5-day field health vs village peers | Ours | Raster engine cohort stress, `village_normal`, per-date COGs |
| R4 | Stage × weather pest/disease **risk windows** (never pest detection) | Ours | Weather analytics + stage |
| R5 | Advice rules, CIB&RC checks, dose per acre | Theirs (licensable module later) | — |
| R6 | Crop Doctor photo diagnosis | Theirs (we give field context) | — |
| R7 | Harvest window + mandi prices | Ours for data, theirs for advice | Harvest window; Agmarknet not yet |
| R8–R9 | Season ₹ report, renewal score | Theirs (we give the season summary) | — |
| R10 | Credit risk index 0–100 + reason codes | Ours, **built** | Entire credit pipeline |
| R11 | In-season loan monitoring | Ours | Falls out of R3 + alerts |
| R12 | Claim evidence before/after within 72 h | Ours (later) | Per-date COGs |
| R13–R14 | FPO member maps, demo plot vs neighbours | Ours (later) | Cohort stress |
| R15 | COD/RTO risk | Theirs | — |

**Cluster level: build after one season of Gujarat labels**

| # | Need | Base in repo |
|---|---|---|
| R16–R23 | Taluka crop area and progress, hotspots, demand forecast, outlook, mandi arrivals, dealer catchment maps, village baselines, lender portfolio | `area_classifier`, `cluster_summary`, `evaluation/area.py`, `village_normal` |

**Platform**

| # | Need |
|---|---|
| R23 | Consent registry + aggregation gate. Third-party farm data needs per-farmer consent; brand and commodity outputs leave only as **taluka totals** |
| R24 | Audit trail: model version, extractor version, input snapshot URI, request ID |

**Hard rules from the AgriBegri pack**

- Maps ship to customers only at **85% or higher accuracy on spatially blocked validation**.
- The risk engine returns **no rupee limit** until it is calibrated on pilot repayments.
- Data stays in India (AWS ap-south-1).

---

## 4. Architecture decisions already taken (DECIDED)

1. **Two product lines, one science core.** We split *orchestration*, not science.
   - The **Farm line** works per parcel / per farmer.
   - The **Cluster line** works per village / taluka / district.
   - Both use the same masking, smoothing, phenology, classifiers, weather and risk code, which is packaged as `fi-core`.
   - Do not fork or duplicate science modules.
2. **The Farm line comes first.** It earns AgriBegri revenue in kharif 2027 and collects the Gujarat labels the Cluster line needs. Cluster products wait for labels.
3. **One Field Registry, one `parcel_id`.**
   - Every parcel gets one ID, whatever its source: farmer pin/draw, dealer mapping, AgriStack land record, cadastral, or delineation.
   - Today's `plot_key` (in `farm_info.farms[]`) gets promoted to this ID.
   - Delineated fields are matched to registered parcels at IoU ≥ 0.3 (as `evaluation/d3_client.py` already does).
4. **The Farm line never auto-delineates boundaries.**
   - The boundary comes from the farmer, the dealer, AgriStack or cadastral data.
   - Delineation (median IoU about 0.39) may only *suggest* a boundary around a pin for a human to confirm.
5. **The Farm line's per-parcel state is built on the raster monitoring engine** (`backend/classification_monitoring/crop_monitoring/src/raster/engine.py`), not the credit pipeline.
   - `VillageRequest.fields` accepts any polygons. Pass a village's **registered parcels** as the fields.
   - The engine already masks the true polygon (interior pixels) and fetches S2/Landsat/S1 once per village grid, which is the "batched by village" extraction.
   - It already takes farmer sowing dates and gives sowing p10–p90, stage, harvest window, cohort stress, a `low_resolution` flag, and CHIRPS/ERA5/IMERG/POWER weather.
6. **The credit pipeline stays as the R10 engine and the onboarding verify check.**
   - Viability → land-cover gate → cycles → crop verification together act as `POST /parcels/{id}/verify`.
   - Later it reads parcel history from the state store instead of re-fetching 3 years.
7. **Small-plot rule.**
   - Parcels under about 0.3 ha (configurable), or flagged `low_resolution` / MARGINAL, are **village-context only**. They get stage and weather alerts from the village baseline plus photo checks, but no parcel health score.
   - `parcel_viability.py` becomes the shared gate.
8. **Alerts are risk windows, not detections.** Stage × weather × ICAR thresholds produce typed alert events with a severity. Never claim a pest was seen from satellite. `classification_monitoring/crop_monitoring/.../stress.py` deliberately never names pests; keep it that way.
9. **API shape.** These are the target endpoints; full table in architecture notes §5.
   - `POST /v1/parcels`
   - `POST /v1/parcels/{id}/verify`
   - `GET /v1/parcels/{id}/state`
   - `GET /v1/parcels/{id}/timeseries`
   - `GET /v1/parcels/{id}/alerts` + webhook `alert.created`
   - `POST /v1/parcels/{id}/observations`
   - `POST /v1/farmers/{id}/assessments` (async, idempotency key)
   - `GET /v1/farmers/{id}/report?lang=gu`
   - Later: `/v1/regions/{level}/{lgd}/...` and `/v1/villages/{lgd}/baseline`
10. **Target stack.**
    - AWS ap-south-1, RDS PostgreSQL + PostGIS, S3 (with Object Lock for evidence), SQS (3 lanes: farm-interactive, farm-scheduled, cluster-batch), EventBridge 5-day scheduler, ECS workers.
    - Multi-tenant API edge: hashed scoped keys, consent check, aggregation gate, metering, HMAC webhooks.
    - **Until then:** build behind a **storage interface (repository pattern)** that runs on Mongo now and can switch to PostGIS later without touching callers.
    - **Supabase for Farm Monitoring (owner decision, 26 Nov 2026).**
      - MongoDB stays the primary store for AgriStack, credit, and the classification and monitoring jobs.
      - Farm Monitoring records live in Supabase Postgres (`DATABASE_URL`): parcels, state, observations, alerts, ground truth and the GeoTIFF index. The backend is `fi_platform.storage.postgres`, one JSONB table per collection, and it is used whenever `DATABASE_URL` is set.
      - Every monitored timestamp's GeoTIFFs go to a private Supabase Storage bucket (`SUPABASE_URL`, `SUPABASE_KEY`, `STORAGE_BUCKET`), through `fi_platform.blobs` and `farm_monitoring/archive.py`.
      - Without those variables, Farm Monitoring falls back to Mongo and a local folder. The service-role key stays on the server.
      - The raw satellite and weather cache and the monitoring job maps are mirrored to the same bucket (`common/cache_sync.py`): `cache/…` is restored before use and uploaded after each job; `outputs/monitoring/<job_id>/` is restored when an old map is opened. A wiped server disk therefore re-downloads nothing. Turn it off with `FI_CACHE_SYNC=off`. Seed it with `python -m common.cache_sync push-all`.
11. **Imagery.** Google Earth Engine only (owner decision, 26 Nov 2026). The STAC (Planetary Computer) path in `satellite_collector.py` is disabled and kept commented for reference; `SATELLITE_PROVIDER` other than `gee` is refused, and a failed Earth Engine start raises instead of falling back.
12. **Geography key.** LGD codes (village → taluka → district) are the shared key with AgriBegri. Every parcel is LGD-tagged.
13. **The Next.js app is the Zucarto console (owner decision, 28 Nov 2026; replaces "internal operator console only").** It is client-facing, with three products (Credit Assessment, Farm Monitoring, Cluster Analysis) plus ESG & Carbon DMRV. AgriStack is a feature inside Credit and Farm Monitoring, not a product.
    - Logins are role-based: Super Admin, Bank/NBFC, Agribusiness, ESG/Carbon, Cluster-level user, Farmer. `frontend/app/lib/access.ts` is the single table for the sidebar and for the page/API guard in `frontend/proxy.ts`; set `users.role` in Mongo.
    - A client login sees every farmer and farm of its own client; no per-farmer consent step inside a client.
    - Design mockups: https://claude.ai/artifact/7M69qYSXQDy5aMsPAjc4on
14. **Knowledge Library, location-driven with zone refinements (24 Nov 2026, revised 26 Nov 2026).**
    - **Any location must work with no region-specific setup.** A job passes its state / district / taluka; the resolver uses the most specific knowledge that exists. A place with no pack gets national knowledge plus generic rules (agronomic onset, season-length curves, generic pest/disease weather rules), never another region's values. Accuracy target is about 75–80%, and results must never be drastic.
    - Zone and state packs are optional refinements, not prerequisites. NARP zones stay the refinement key. The fallback chain is taluka override → NARP zone → state → agro-climatic region → national → generic/crop-type template, and every output reports which level answered.
    - A job with no location runs on national knowledge. Marathwada values are used only by the legacy no-location engine path, kept for byte-identical parity.
    - Science code reads crop knowledge only through `fi_core.knowledge.resolve()`, never from files or module constants.
    - Sources: KrishiKosh (`krishikosh.egranth.ac.in`, DSpace search API), SAU package-of-practices, ICAR-CRIDA contingency plans, DES. We store parameters with citations, never copied text. An agronomist review is needed to reach L2.
15. **Repo layout: one repo, one folder per component (owner decision, 26 Nov 2026; replaces the packages/apps plan).** No long-lived git branches.
    - `backend/common/` is the shared core. It is imported by module name (`config`, `utils`, `crop_analysis`, `data_acquisition`, `mongodb_helper`, `service_runtime`) and holds `packages/fi_core` (science), `packages/fi_knowledge` (data) and `packages/fi_platform` (storage, blobs).
    - `backend/agristack/` (Lambda proxy), `backend/credit_assessment/`, `backend/classification_monitoring/` (with `crop_monitoring/`, `classification_model/`, `evaluation/`) and `backend/farm_monitoring/` (the Farm line) are packages imported as `credit_assessment.…` and so on.
    - `backend/app.py` is the single FastAPI gateway; each component has its own `api.py` router.
    - `backend/sitepaths.py` puts `backend/` and `backend/common` on `sys.path`. The image sets the same `PYTHONPATH`, and `backend/pytest.ini` does the same for tests.
    - The frontend uses one route group per component, `frontend/app/(agristack|credit-assessment|classification-monitoring|farm-monitoring)/`, with private `_components/` and `_lib/`. URLs are unchanged.

    Dependencies point one way: components → `common` (and `fi_*`). Components never import each other, except that the gateway imports all four, and a few established reuses: Farm Monitoring reuses credit's plot keys and viability, and the console reuses the classification map components.
16. **Method reuse.** The owner designed the earlier Elai crop-monitoring pipeline (see `docs/`). Its *methods* may be reused, each traced to the published literature. Its *code* is not copy-pasted; we write new code for this architecture.
17. **Three reference frames for health:**
    - village cohort (primary);
    - absolute pack reference plus village multi-year normal;
    - intra-field (`field_map` parcels only).

    They are published separately and never merged into one score.
18. **Pixel-budget classes** replace the single 0.3 ha rule:
    - `village_context`: under 0.3 ha, under 8 interior pixels, or MARGINAL. No parcel health score.
    - `field_scalar`: 8–29 interior pixels.
    - `field_map`: 30 or more interior pixels; intra-field map allowed.

---

## 5. Code map: what exists and where

Paths are relative to `backend/` unless they say otherwise. The component layout dates from 26 Nov 2026; module names are unchanged, and only their folders moved.

| Area | Path | Unit | Notes |
|---|---|---|---|
| API gateway | `app.py` + `{credit_assessment,classification_monitoring,farm_monitoring}/api.py`, `common/service_runtime.py` | — | One FastAPI app. Run `uvicorn app:app` from `backend/` |
| Credit pipeline orchestrator | `credit_assessment/main.py` (`assess_farmer`) | parcel | Viability → satellite → land-cover gate → cycles → crop context → weather → performance → risk index → AI → persist |
| Multi-plot farmer | `credit_assessment/assessment/multi_farm_assessor.py`, `farmer_aggregator.py` | farmer (≤12 plots) | Sequential per plot; tenure × area-weighted aggregate |
| Risk index | `credit_assessment/assessment/risk_index_engine.py` | parcel/farmer | Land use 30, vigour 25, stability 20, weather 25; confidence gate 0.6–1.0; LOW ≥70, MEDIUM ≥50, HIGH ≥30. Gate penalties: marginal 0.92, land-cover flag 0.85, substituted 0.85, floor 0.70 |
| Viability / land cover | `common/utils/parcel_viability.py`, `common/crop_analysis/land_cover_gate.py` | parcel | Shared by credit and the Field Registry |
| Satellite collector | `common/data_acquisition/satellite_collector.py`, `footprint.py` | parcel | GEE only; reductions over the inset polygon (D1 fixed) |
| Weather | `common/data_acquisition/weather_analyzer.py` | parcel | POWER only in the credit path |
| Cycles / phenology | `common/crop_analysis/crop_cycle_detector.py`, `crop_calendar.py` | parcel | Shared |
| Crop verification | `credit_assessment/analysis/crop_verification.py` | parcel | Declared vs observed |
| Classifiers | `common/models/` (tier1_mh_v1 = credit default), `classification_monitoring/classification_model/models/` (fused_v3 = AOI default) | — | No Saurashtra data; `region_guard.py` will abstain |
| AOI classification | `classification_monitoring/classification/area_classifier.py`, `classification_monitoring/classification_runner.py` | village/AOI | Cluster line |
| Delineation | `common/crop_analysis/field_delineation.py`, `ftw_model.py`; `classification_monitoring/classification/cadastral_align.py` | AOI | Cluster line, plus the registry assist |
| **Raster monitoring engine** | `classification_monitoring/crop_monitoring/src/raster/engine.py` (`VillageRequest`) | village grid, per-field records | **Base for the Parcel State Updater** |
| Monitoring runner | `classification_monitoring/monitoring_runner.py` | job | Stores results in the `monitoring_jobs` blob + `monitoring_parcels` |
| Field Registry | `farm_monitoring/registry/` (`service.py`, `satellite.py`, `backfill.py`), `farm_monitoring/api.py` | parcel | WP5 |
| GeoTIFF archive | `farm_monitoring/archive.py`, `common/packages/fi_platform/src/fi_platform/blobs.py` | parcel × timestamp | Supabase bucket + `parcel_rasters` index |
| Storage interface | `common/packages/fi_platform/src/fi_platform/storage/` (`mongo.py`, `postgres.py`) | — | Supabase Postgres when `DATABASE_URL` is set, else Mongo |
| Peer cohorts | `common/utils/peer_benchmark.py`, `credit_assessment/assessment/cohort_builder.py` | cross-farm | Cold in practice (D4) |
| AI layer | `credit_assessment/ai_integration/` | parcel/farmer | Credit only |
| Jobs | `credit_assessment/job_runner.py`, `credit_assessment/worker.py` | — | BackgroundTasks + Mongo `jobs` + a single asyncio lock; 45-min reaper |
| Mongo storage | `common/mongodb_helper.py` (DB `agristack`) | — | `farm_info`, `credit_assessments`, `assessment_evidence`, `score_history`, `feature_store`, `cohort_stats`, caches, jobs |
| AgriStack | `agristack/lambda/`, `frontend/app/(agristack)/_lib/ingestAgriStack.ts` | farmer | Writes `farm_info.farms[]` |
| Validation | `classification_monitoring/evaluation/` | village | Reference templates mostly empty |
| Deploy | `render.yaml` (repo root), `Dockerfile`, `/.dockerignore` | — | Build context is the repo root; `common/tests/test_image_layout.py` checks the image layout |
| Console | `frontend/app/(…)/` route groups; `frontend/README.md` | — | `/farm-monitoring` is the Farm Monitoring page |
| Repo docs | `README.md`, `frontend/README.md`, `docs/archive/credit_assessment/BACKEND-ARCHITECTURE-v5.md`, `docs/archive/credit_assessment/INTEGRATION-AND-STATUS.md`, `classification_monitoring/crop_monitoring/crop_monitoring_framework.md` | — | Read the one relevant to each package |

---

## 6. Confirmed defects and facts (verified against code, Nov 2026)

| ID | Finding | Where | Why it matters |
|---|---|---|---|
| D1 | GEE reductions use the parcel's **bounding box**, not the polygon | `satellite_collector.py:566` (`ee.Geometry.Rectangle(bbox)`); `reduceRegion(geometry=aoi)` at ~714 and ~1129 | Small, irregular Saurashtra plots pull in neighbouring fields. Must fix before any Farm line or credit use in Gujarat |
| D2 | `viability_gate_penalty` (×0.85 for MARGINAL) is defined but never applied | `assessment/parcel_viability.py:174` | Marginal parcels score with full confidence |
| D3 | `confidence_gate_penalty` is imported but never used | `land_cover_gate.py:593`, `main.py:77` | Doubtful land cover scores with full confidence |
| D4 | Peer cohorts are cold: `cohort_key` crop family is always NA; `cohort_builder` only runs from a devtools script | `utils/peer_benchmark.py`, `assessment/cohort_builder.py` | Vigour is effectively absolute, not relative to peers |
| D5 | `Crop_Monitoring/` is outside the Docker build context, so monitoring may not run in the deployed image | `render.yaml`, Dockerfile | Fixed by packaging `fi-core` (WP2) |
| D6 | `API_SERVICE_KEY` is commented out in `render.yaml`, so the API is open by default | `render.yaml`, `api/app.py:69,290` | Must be closed before any external use |
| D7 | The ML classifier is on by default, contrary to the v5 doc's "challenger only" | `config.py` `crop_classification_enabled()`, `MultiFarmAssessor` | Keep crop labels as soft context; make Gujarat abstain cleanly |
| D8 | Each plot re-fetches 3 years unless cached, plots run sequentially, and one farmer runs at a time (lock) | `main.py`, `api/app.py` | Cost and throughput; solved by the state store + queues later |
| F1 | The raster engine accepts arbitrary polygons and masks the true footprint | `backend/classification_monitoring/crop_monitoring/src/raster/engine.py` | It is the right base for per-parcel state (decision 4.5) |
| F2 | Gujarati is mostly a parameter: Sarvam map has `gu-IN` | `ai_integration/sarvam_translator.py` | WP is small |
| F3 | The working tree has **uncommitted changes** from the owner (engine.py, fetch.py, monitoring_runner.py, field_delineation.py, replay_store.py, district_yields.csv, frontend clusters, and others) | `git status` | Do not overwrite, revert or reformat them. Build on top of them. On 26 Nov 2026 the files moved into the component layout with `git mv`, contents unchanged; a backup of every modified and untracked file sits in the session scratchpad |

---

## 7. Guardrails: what NOT to do

- Don't start with AWS, PostGIS migration or infrastructure. The storage interface comes first, on Mongo.
- Don't build cluster products (acreage, hotspots, demand, outlook) for a zone before that zone has labels and passes L4.
- Don't build advice text, voice, WhatsApp, Crop Doctor, renewal scoring or e-commerce features. Those are AgriBegri's.
- Don't produce rupee credit limits, and don't quote accuracy numbers that weren't measured on blocked validation.
- Don't auto-delineate farmer boundaries in the Farm line.
- Don't duplicate science code between the lines. Move it, and import it.
- Don't rewrite the credit pipeline. Fix D1–D3, then leave it alone until WP9.
- Don't extend Maharashtra-specific work (MH villages, Marathwada retrains) unless a package needs it as a test fixture. Never put region-specific constants in code; put them in a pack.
- Don't touch the owner's uncommitted changes. Don't commit or push unless asked.

---

## 8. Build plan: Phase 0–1 work packages (in order)

Target: by **end of Apr 2027**, 50 rabi test parcels in Saurashtra flow end-to-end and alerts reach a webhook receiver. Kharif 2027 pilot starts in May.

**WP1 — Knowledge Library + first packs (G12, revised 24 Nov 2026).** Everything in every zone depends on this. Full checklist: the Build steps tab of the architecture doc.
- Create `packages/fi_core` (`fi_core.knowledge`: schema, aliases, zone table, resolver with fallback chain, readiness, content-hash version) and `packages/fi_knowledge` (data).
- Port today's hard-coded knowledge into packs: `crop_calendar.CALENDAR`, `library.py` priors and stage tables, `reference.DEFAULT_CURVES` and `crop_reference_curves.json`, the cotton `_harvest_window`, the sowing lags, `GROUPS`, `SEASON_START` and the onset rule. This becomes the national and Marathwada packs, and a parity test proves the values are identical.
- Route the raster engine through `ResolvedPack`. `engine.py` has owner edits, so wait for the owner's commit or OK.
- Onset rule: generic agronomic onset (Sivakumar 1988, soft calendar prior) for any place; zone packs may override it, including north-east-monsoon zones. Add a rabi path (rabi groups, calendar prior).
- Generic fallbacks so any location works: curves derived from season length, crop naming from the village's own declared crops, generic pest/disease weather rules. *(Done 26 Nov 2026.)*
- Saurashtra packs are optional refinements: cotton, groundnut, castor (kharif); cumin, wheat, chickpea (rabi). Every value is cited and `draft` until an agronomist reviews it. A missing pack must never block a run.
- KrishiKosh discovery script. Add Castor and Cumin plus the chickpea alias on the credit side.
- Rajkot rows in `evaluation/reference/district_yields.csv` only when sourced from DES. Append; never overwrite or estimate.
- Pest-risk windows as rule data in packs (`risk_rules`, plus `fi_knowledge/data/risk/generic.yaml` for any crop). *(Done 26 Nov 2026, all `template` status.)*
- *Done when:* a cotton or groundnut parcel near Rajkot, or in any unmapped district, gets a sensible stage and harvest window, Marathwada output is byte-identical to today's, and tests cover each new crop.

**WP2 — `fi-core` packaging (G2).**
- Make the shared science importable as a package: masking, smoothing, phenology, classifiers, weather, the raster engine internals, the risk engine.
- Remove the repo-root `parents[3]` import of `Crop_Monitoring`, and bring it into the Docker build context (fixes D5).
- *Done when:* the existing tests pass, and the API image can import the raster engine.

**WP3 — Storage interface.**
- Add a repository layer with explicit models for Parcel, ParcelSeasonState, Observation, Alert and GroundTruth.
- Implement it on Mongo now (new collections, e.g. `parcels`, `parcel_state`, `parcel_observations`, `alerts`, `ground_truth`). Keep it PostGIS-ready: geometry stored as GeoJSON, and IDs are strings.
- *Done when:* no new feature code calls `pymongo` directly.

**WP4 — Credit footprint and gate fixes (D1–D3).**
- Use the polygon (inset if needed) instead of the bbox for every `reduceRegion` in the parcel path.
- Apply `viability_gate_penalty` and `confidence_gate_penalty` in the risk confidence gate.
- *Done when:* golden tests are updated deliberately and a regression test covers each fix. Record the score shift on existing fixtures in the PR notes.

**WP5 — Field Registry + `POST /v1/parcels` (G7).**
- Promote `plot_key` to `parcel_id`, and backfill it from `farm_info.farms[]`.
- Implement `POST /v1/parcels` with:
  - input: geometry or pin + area, `external_ref`, optional declared crop and sowing date;
  - processing: viability + land-cover gate, LGD tagging (village/taluka/district), small-plot class;
  - output: `parcel_id` + verdicts.
- Pin-only input returns a *suggested* boundary that needs confirmation, using delineation as an assist.
- *Done when:* it is idempotent on `external_ref`, and tests cover a rejected parcel, a marginal one and a viable one.

**Status, 27 Nov 2026:**
- **WP6:** a first cut is done. `VillageBaseline` is written by every updater run and served at `GET /v1/villages/{key}/baseline` and `/v1/villages/baseline?state=&district=&village=`. It does not yet carry village weather.
- **WP7:** done. See `farm_monitoring/state_updater.py`, the `--as-of` command line, `POST /v1/farm-monitoring/runs`, `/state` and `/timeseries`.
- **WP8:** the engine's risk windows are stored as alerts, at `GET /v1/parcels/{id}/alerts`.
  - **Open-Meteo (G15), added 27 Nov 2026:** `common/data_acquisition/open_meteo.py`, using the archive API for dates more than 5 days old and the forecast API with `past_days` / `forecast_days` (≤16) for the rest; `timezone=auto`, `wind_speed_unit=kmh`.
  - It is the last weather fallback after CHIRPS / ERA5 / IMERG / POWER in the monitoring engine (`observe._merge_open_meteo`) and after POWER in credit (`WeatherAnalyzer._fetch_open_meteo`).
  - Forecast days feed only risk windows (`VillageRequest.forecast_days`; runs about today use 16 days) and forecast alerts: heavy rain ≥64.5 mm, heat ≥40 °C, and dry spells of ≥10 days under 2.5 mm, in June–September and before maturity only.
  - Settings are in `config.PipelineConfig.OPEN_METEO_*`, not `.env`. The free API is used for now (non-commercial terms); a paid key goes in `OPEN_METEO_API_KEY` there.
  - HMAC webhooks are still to do.
- **Live check:** Bhojgaon field 750 (cotton, Beed), run at 15 Aug and 1 Oct 2026, restored its cache from the bucket after a wipe, archived 74 GeoTIFFs, produced the baseline (near normal over 2019–2025) and 4 pest risk windows.
- **Cotton stages fixed, 27 Nov 2026.** The old tau bands used the NDVI curve's 269-day season, so 83 days after sowing read as "vegetative".
  - Stages now come from the pack's `stages.das_bands`, scaled by the field's fitted stretch: emergence, vegetative, squaring, flowering, boll_development, boll_opening. Then comes `picking` from the first expected pick to the end of the window, then `harvested`.
  - The pick schedule (`knowledge.pick_schedule`) runs first pick, then every `pick_interval_days` (25), up to `max_picks` (4), inside the zone's window. Each pick is marked done / due / upcoming. Picks are expected dates; they are not observed.
  - The crop check for multi-pick crops stops at `stages.check_until_das` (120), counted from the fitted sowing, so late senescence no longer relabels cotton.
  - Stress treats canopy decline as expected from boll opening.
  - Cotton risk rules and the generic rules use the new stage names.
  - The engine golden file was updated deliberately; only cotton stages, picks and crop-check errors changed.
  - Values are sourced from `ICAR-CICR-CALENDAR` and are `draft` until an agronomist reviews them.
- **Live check on Supabase (27 Nov):** test parcel `test:bhojgaon:750`.
  - 1 Oct: flowering. 27 Nov: picking, with picks 1–2 done and 3–4 on 8 Dec and 29 Dec; stress healthy.
  - 6 risk windows; re-estimated windows update the stored alert (`store_alerts`) instead of duplicating.
  - 140 GeoTIFFs; Supabase tables have row-level security on.
- **Environment:** a user-level Windows `DATABASE_URL` (another project) shadowed `.env`. `sitepaths.load_env` now lets `backend/.env` win for `DATABASE_URL` / `SUPABASE_*` / `STORAGE_BUCKET`.

**WP6 — Village Baseline builder (G14).**
- Per LGD village and season, publish cohort curves, the village normal (`village_normal`) and village weather as a stored product.
- *Done when:* `GET /v1/villages/{lgd}/baseline` returns it.

**WP7 — Parcel State Updater (G9).**
- Group registered parcels by village and run the raster engine with them as `fields`, passing farmer sowing dates as `sowing_records`.
- Write one `ParcelSeasonState` per parcel per run: crop (declared and observed), sowing p10/p50/p90, stage, days to next stage, health percentile vs village, stress class, harvest window, `low_resolution`, model and extractor versions.
- Apply the small-plot rule: village-context only.
- Add a scheduler entry point for the 5-day sweep. Use a CLI or cron now; it becomes EventBridge later.
- Add `GET /v1/parcels/{id}/state` and `/timeseries`.
- Archive every run's per-parcel GeoTIFFs with `farm_monitoring.archive.archive_engine_products` (Supabase bucket), together with crop and stage at that date.
- *Done when:* a second run updates the state incrementally without re-fetching cached imagery.

**WP8 — Alert Engine (G10).**
- Rules over ParcelSeasonState + weather forecast + crop-stage risk windows (WP1 data) produce typed alerts, for cotton and groundnut first.
  - Alert types: `stage_change`, `pest_risk_window`, `heavy_rain`, `heat`, `dry_spell`, `stress_detected`.
  - Each alert carries severity, evidence and an expiry.
- Deliver through HMAC-signed `alert.created` webhooks, with retries and idempotency on `event_id`.
- Weather forecast: add Open-Meteo (G15) and validate ERA5/CHIRPS.
- *Done when:* replaying the 2025 kharif weather over test parcels produces a plausible alert log.

**WP9 — Ground-truth intake (G11).**
- `POST /v1/parcels/{id}/observations` accepts a declared crop, sowing date, photo reference, yield or loss report.
- Add a review queue view in the operator console.
- *Done when:* the labels can be exported in the training-data format `classification_monitoring/classification_model/src/ingest.py` expects.

**Operator-console track (added 26 Nov 2026).** The Next.js app (`frontend/`) stays the internal console (4.13): QA, review, demos. No customer UI. Each item ships with the backend WP it belongs to.
- *State on 26 Nov 2026:*
  - **Builds:** `npm run verify` (smoke, report contract, `tsc`) passes. ESLint crashes because the `brace-expansion ^5` override breaks `minimatch@3`.
  - **Data access:** Next API routes call the FastAPI service through `PIPELINE_API_URL` with `X-API-Key`. They also read `farm_info` and the job collections in Mongo directly.
  - **Pages:** farmer intake, AgriStack, credit dashboard and report, classification, monitoring (drawn field or classified fields), clusters.
  - **New backend work:** reason codes render by message, so the WP4 codes already show. Nothing in the console uses parcels (WP5) yet.
- *Rule:* the console reaches the new parcel, state and alert data only through the FastAPI `/v1/*` routes, through a Next API proxy that adds `X-API-Key` and `X-Tenant`. It never reads those collections in Mongo directly. The storage interface (WP3) stays the only writer.
- **C0 (now, small):**
  - Fix ESLint by scoping the `brace-expansion` override so `minimatch@3` keeps v1.
  - Set `PIPELINE_API_SERVICE_KEY` wherever the API sets `API_SERVICE_KEY`.
  - Show `gate_penalties` (WP4) in the credit score breakdown.
- **C5 (with WP5): Parcels page.** *Mostly done 26 Nov 2026: `/farm-monitoring` lists, registers (draw, upload or pin), confirms and verifies parcels, and browses the GeoTIFF archive, through the `/api/farm-monitoring/*` proxy. Still to do: preview the suggested outline before confirming, and a "register this farmer's plots" button.*
  - List, register, confirm and verify parcels, reusing the Leaflet and Geoman map.
  - Badges for status, pixel class and verdicts.
  - A pin flow that shows the suggested outline and needs an explicit confirm.
  - A "register this farmer's plots" action on the farmer farms page.
  - Backend needs: `GET /v1/parcels` (filters for tenant, status and village). Map tenant from the console account.
- **C6 (with WP6): Village baseline view.** Cohort curves, village normal and weather for an LGD village. It sits beside the clusters page.
- **C7 (with WP7): Parcel state.**
  - The monitoring page gains "registered parcels" as a source, next to drawn and classified fields.
  - Parcel detail shows `/state` and `/timeseries`.
  - `village_context` parcels show village context only, with no health score.
- **C8 (with WP8): Alerts.** An alert log per parcel and village, plus a webhook delivery log. Wording is "risk window", never "detected".
- **C9 (with WP9):** the review queue already listed under WP9.

**Later (Phase 2, during the pilot):**
- The credit pipeline reads from the state store (G16).
- `lang=gu` reports (G18).
- Multi-tenant keys, consent and metering (G4, G24).
- OpenAPI docs and a sandbox tenant (G25).

**Phase 3:**
- Gujarat retrain (G13), risk calibration (G17), claims (G19), cluster products (G20–G23).

---

## 9. Open decisions, with defaults so you are never blocked

| Decision | Owner | Default to use now |
|---|---|---|
| Mongo → PostGIS: one step, or run both? | Owner | **DECIDED 26 Nov 2026:** run both. Mongo stays primary; Farm Monitoring uses Supabase Postgres (`fi_platform.storage.postgres`) and the Supabase bucket for GeoTIFFs. Add a PostGIS geometry column from `doc->'geometry'` when spatial queries are needed |
| AWS account / ap-south-1 setup | Owner | Not needed for WP1–WP9. Keep everything runnable locally |
| Join AgriBegri vs independent company | Owner | Independent company. Affects licensing, not code |
| Who builds the advice-rule pack | Owner + AgriBegri | AgriBegri. We expose risk windows as data |
| GEE → STAC switch timing | Owner | **DECIDED 26 Nov 2026:** GEE only; the STAC path is commented out, not maintained |
| Lending model (own book vs partner NBFC) | AgriBegri | Engine outputs an index and reasons only, either way |
| Zone key granularity | Owner | **DECIDED 26 Nov 2026:** location-driven; no region-specific config is required. NARP zones are optional refinements with state → national → generic fallback. Marathwada is a provisional region-level grouping until mapped to NARP zones |
| Who signs off packs to L2 | Owner + AgriBegri | One named agronomist per zone; AgriBegri's agronomy team for Saurashtra |
| Second deployment zone | Owner | Marathwada cotton and soybean (labels and curves already exist) |
| LGD village boundary source | Owner | Use what `farm_info` / AgriStack carry; key zones by district name + state until LGD codes are loaded |

If anything else blocks you, pick the option that keeps the Farm line moving and keeps science shared, then note the choice for the owner.

---

## 10. Working rules

- **Python:** use the repo's `.conda` interpreter (3.11). Do not use the system Python 3.13. Put the env's DLL folder on PATH first, or numpy linear algebra crashes (Windows 0xc06d007f / exit 127):
  - bash, from `backend/`: `export PATH="$PWD/../.conda/Library/bin:$PATH"`, then:
    - `../.conda/python.exe -m pytest -q` for the gateway and all four components (`pytest.ini` sets the roots);
    - `../.conda/python.exe -m pytest -q common/packages classification_monitoring/evaluation/tests`;
    - `(cd classification_monitoring/crop_monitoring && ../../../.conda/python.exe -m pytest -q tests)`.
  - PowerShell: `$env:PATH = "$PWD\.conda\Library\bin;$PWD\.conda;$env:PATH"`
  - Baseline on 27 Nov 2026: backend 532 passed, 1 failed, 1 skipped; `fi_*` packages 74/74; crop_monitoring 150/150; evaluation 83 passed, 1 failed, 2 skipped. The two known failures are `test_fused_features` (VH level) and `test_reference_templates_are_header_only` (owner's new `state` column). The skip needs `httpx`.
- **Before you refactor any module, read it end to end**, along with its tests and the repo doc that describes it.
- Put tests in the component's own `tests/` (`backend/{common,credit_assessment,classification_monitoring,farm_monitoring}/tests/`, `crop_monitoring/tests/`, `evaluation/tests/`, `common/packages/*/tests/`). Every package adds tests.
- Never print or commit secrets (`backend/.env`, `backend/secrets/gee_service_account.json`, `SUPABASE_KEY`, `DATABASE_URL`).
- Earth Engine calls cost money and time. Use the existing replay caches (`replay_store.py`, `classification_monitoring/crop_monitoring/cache`), and mock GEE in unit tests.
- Keep outputs honest: carry confidence and refusal states (`INSUFFICIENT_DATA`, `low_resolution`, abstain) through to the API rather than guessing.
- After each package, give the owner a short report covering what changed, the tests run with their results, what is not verified, and any decision you took by default.

---

## 11. Reference index

**Business and requirements** (`C:/Users/gopik/Documents/Mann Deshi/agribegri/`):

- `farmers_model.docx`: Farmer Plus features, channels, advice-engine rules, pilot metrics. Mostly embedded images.
- `AgriBegri_Direct_Revenue_Models_v2.docx`: revenue streams S1–S4, the Farm Graph, the data gate.
- `AgriBegri_AI_Geospatial_Strategy.docx`: vision, Crop Doctor 2.0, the Kendra network, the lending engine.
- `AgriBegri_Plus_Cost_Model_1000_Farmers.xlsx`: about ₹520 per farmer per season run cost at 1,000 farmers, falling to ₹180 at 10,000. Stack assumptions: AWS, RDS PostGIS, GEE Limited, GPT-5.4 nano / GPT-5 mini, Sarvam voice.
- `AgriBegri_Solutions_vs_Competitors.xlsx`, `AgriBegri_Competitor_Analysis.xlsx`: market context. Notably, no private satellite service maps cotton acreage for Gujarat.
- `Interview_Prep.md`: API requirements AgriBegri's CTO expects (async `POST /assessments`, idempotency, audit trail, ap-south-1).

**Architecture:** "Farm Intelligence API — Full-Scale Architecture Notes". Sections:
- §2 current state
- §3 requirements R1–R24
- §4 farm/cluster split
- §5 target architecture, API, data model
- §6 integrations
- §7 gap register G1–G26
- §8 roadmap, NFRs, risks
