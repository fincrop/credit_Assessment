# Backend

One FastAPI gateway (`app.py`) serves four components. Shared code lives in `common/`.

```
backend/
  app.py                 FastAPI gateway: CORS, health, mounts every component router
  sitepaths.py           import roots: backend/ (component packages) + backend/common (shared core)
  Dockerfile             API image (build context = repo root, see /.dockerignore and /render.yaml)
  requirements.txt  environment.yml  pytest.ini  .env (local, git-ignored)  secrets/ (git-ignored)

  common/                SHARED CORE, imported by module name (config, utils, ...)
    config.py              pipeline configuration (PipelineConfig)
    mongodb_helper.py      MongoDB access (primary store)
    service_runtime.py     gateway runtime: Mongo client, service key, CORS
    monitoring_package.py  where each component's code and data live
    data_acquisition/      Earth Engine collector, weather, polygon footprint
    crop_analysis/         crop detection, cycles, field delineation, land-cover gate, classifier models
    utils/                 geometry, parcel viability, encoding, geo context
    models/                crop-classifier bundles
    packages/              fi_core (science + knowledge resolver), fi_knowledge (packs), fi_platform (storage)
    scripts/knowledge/     KrishiKosh discovery, pack export
    tests/

  agristack/             1. AGRISTACK CONNECT
    lambda/                Mumbai Lambda: Token / Seek / KDSS proxy and webhooks -> Mongo

  credit_assessment/     2. CREDIT ASSESSMENT
    api.py                 /v1/jobs/assess  /v1/assess  /v1/report/{farmer_id}  /v1/jobs/health
    main.py                SatelliteBasedCreditPipeline
    worker.py              Mongo job-queue worker (python -m credit_assessment.worker)
    job_runner.py  report_payload.py  serialization.py
    assessment/            risk index engine, multi-farm, cohorts, evidence
    analysis/              performance, land utilisation, crop verification
    ai_integration/        narrative, SHAP, translation
    scripts/devtools/  tests/

  classification_monitoring/   3. CLASSIFICATION & MONITORING
    api.py                 /v1/jobs/classify  /v1/jobs/monitor  /v1/monitor
    classification/        area classifier, cadastral alignment
    classification_runner.py  classification_export.py  monitoring_runner.py  monitoring_export.py
    crop_monitoring/       raster monitoring engine (imported as `src.raster...`; own tests)
    classification_model/  offline trainer (not in the image)
    evaluation/            accuracy harness + official district yields
    scripts/delete_runs.py delete chosen classification / monitoring runs from MongoDB
    tests/

  farm_monitoring/       4. FARM MONITORING (new monitoring line)
    api.py                 /v1/parcels (register, list, confirm, verify, rasters)  /v1/farm-monitoring/storage
    registry/              Field Registry service, Earth Engine checks, plot_key backfill
    archive.py             per-parcel GeoTIFF archive per timestamp
    supabase/migrations/   SQL schema for the Supabase SQL editor (the API also creates it)
    tests/
```

## Storage

| Data | Store |
|------|-------|
| Farmers, credit jobs and assessments, classification and monitoring jobs | MongoDB (`MONGODB_URI`), the primary store |
| Farm Monitoring records: parcels, state, observations, alerts, ground truth, GeoTIFF index | Supabase Postgres (`DATABASE_URL`); falls back to MongoDB when unset |
| Farm Monitoring GeoTIFFs, one per parcel, product and timestamp | Supabase Storage bucket (`SUPABASE_URL`, `SUPABASE_KEY`, `STORAGE_BUCKET`); falls back to `farm_monitoring/archive/` when unset |
| Raw satellite and weather cache (raster engine, delineation, classifier series) | Disk (`classification_monitoring/crop_monitoring/cache`, or `CROP_CACHE_ROOT`), mirrored to the bucket under `cache/` by `common/cache_sync.py`: restored before use, uploaded after each job. Off without the bucket, or with `FI_CACHE_SYNC=off` |
| Monitoring job maps (PNG overlays, COGs, products.json) | Disk, plus the bucket under `outputs/monitoring/<job_id>/`; restored when an old job's map is opened after a restart |
| Credit satellite and weather cache | MongoDB `satellite_stats_cache` and `weather_power_cache` (expiring) |

**Weather sources.** Monitoring uses Earth Engine CHIRPS, ERA5-Land and IMERG, then NASA POWER, then **Open-Meteo** (`common/data_acquisition/open_meteo.py`); each fills only what the one before left empty. Credit uses POWER, then Open-Meteo. Open-Meteo's archive API serves days more than 5 days old and its forecast API the recent and coming days. The 16-day forecast is used only for risk windows and forecast alerts. Open-Meteo settings live in `common/config.py` (`OPEN_METEO_*`); the free API is used for now.

Seed the bucket once from a machine that already has a cache (from `backend/`): `python -m common.cache_sync status`, then `python -m common.cache_sync push-all`.

`SUPABASE_KEY` is the service-role key. It belongs in `backend/.env` and the API host only, never in the frontend. Create the bucket as **private**. Downloads go through signed URLs or the API.

## Run and test

```bash
cd backend
../.conda/python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
../.conda/python.exe -m pytest -q                      # common + the four components
../.conda/python.exe -m pytest -q common/packages      # fi_* packages (Supabase adapter included)
```
