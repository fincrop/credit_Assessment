# Farm Intelligence API (FastAPI gateway + all backend components) for Linux (Render, Fly, etc.)
# Geospatial stack matches environment.yml via Conda; pip pins from requirements.txt.
# Build context: the repo root (see render.yaml); /.dockerignore sends only what the API needs.
# The image keeps the backend layout under /app/backend:
#   app.py sitepaths.py  common/  credit_assessment/  classification_monitoring/  farm_monitoring/

FROM continuumio/miniconda3:latest

WORKDIR /app/backend

# Conda env (Python 3.11 + GDAL / rasterio / geopandas)
COPY backend/environment.yml .
RUN conda env create -f environment.yml && conda clean -afy

ENV PATH=/opt/conda/envs/agri_credit/bin:$PATH
ENV PYTHONUNBUFFERED=1
# Import roots: component packages (backend/) and the shared core (backend/common)
ENV PYTHONPATH=/app/backend:/app/backend/common

# Python deps (pinned) + API stack
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --no-compile -r requirements.txt

# Field-boundary model (crop_analysis/ftw_model.py): CPU-only torch (the default
# wheel pulls CUDA, several GB) + the CC-BY FTW checkpoint. Delineation still
# runs without them, on satellite edges and FTW Global outlines only.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 \
 && pip install --no-cache-dir segmentation-models-pytorch==0.5.0
ENV FTW_MODEL_PATH=/opt/ftw/3_Class_CCBY_FTW_Pretrained.ckpt
ENV FTW_CACHE_DIR=/tmp/ftw_global
RUN mkdir -p /opt/ftw && python -c "import urllib.request; urllib.request.urlretrieve('https://github.com/fieldsoftheworld/ftw-baselines/releases/download/v1/3_Class_CCBY_FTW_Pretrained.ckpt', '/opt/ftw/3_Class_CCBY_FTW_Pretrained.ckpt')"

# Shared science core + Knowledge Library + platform storage (Mongo and Supabase/Postgres)
COPY backend/common/packages/fi_knowledge /app/backend/common/packages/fi_knowledge
COPY backend/common/packages/fi_core /app/backend/common/packages/fi_core
COPY backend/common/packages/fi_platform /app/backend/common/packages/fi_platform
RUN pip install --no-cache-dir /app/backend/common/packages/fi_knowledge /app/backend/common/packages/fi_core "/app/backend/common/packages/fi_platform[mongo,supabase]"

# Classification and monitoring: raster engine (imported as `src.raster...`) and official yields
COPY backend/classification_monitoring/crop_monitoring/src /app/backend/classification_monitoring/crop_monitoring/src
COPY backend/classification_monitoring/crop_monitoring/reference /app/backend/classification_monitoring/crop_monitoring/reference
COPY backend/classification_monitoring/evaluation/reference/district_yields.csv /app/backend/classification_monitoring/evaluation/reference/district_yields.csv

# Application code: gateway, shared core (+ model bundles in common/models), components
COPY backend/app.py .
COPY backend/sitepaths.py .
COPY backend/common /app/backend/common
COPY backend/credit_assessment /app/backend/credit_assessment
COPY backend/classification_monitoring/classification /app/backend/classification_monitoring/classification
COPY backend/classification_monitoring/__init__.py /app/backend/classification_monitoring/__init__.py
COPY backend/classification_monitoring/api.py /app/backend/classification_monitoring/api.py
COPY backend/classification_monitoring/classification_runner.py /app/backend/classification_monitoring/classification_runner.py
COPY backend/classification_monitoring/classification_export.py /app/backend/classification_monitoring/classification_export.py
COPY backend/classification_monitoring/monitoring_runner.py /app/backend/classification_monitoring/monitoring_runner.py
COPY backend/classification_monitoring/monitoring_export.py /app/backend/classification_monitoring/monitoring_export.py
COPY backend/farm_monitoring /app/backend/farm_monitoring
COPY backend/esg_carbon /app/backend/esg_carbon

# Render injects PORT (often 10000); bind 0.0.0.0 so the port scan succeeds.
EXPOSE 10000
CMD ["sh", "-c", "echo \"Listening on 0.0.0.0:${PORT:-8000}\" && exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
