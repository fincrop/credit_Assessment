"""API gateway: one FastAPI service mounting the component routers.

    common                     /health/live, /health, /
    credit_assessment          /v1/jobs/assess, /v1/assess, /v1/report, /v1/jobs/health
    classification_monitoring  /v1/jobs/classify, /v1/jobs/monitor, /v1/monitor
    farm_monitoring            /v1/parcels...

Run locally from backend/:
  uvicorn app:app --host 0.0.0.0 --port 8000 --reload

Render sets PORT; Docker CMD uses $PORT.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Dict
import os

import sitepaths  # noqa: F401  (backend/ and backend/common on sys.path)

sitepaths.load_env()

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

import service_runtime as rt  # noqa: E402
from classification_monitoring.api import router as classification_monitoring_router  # noqa: E402
from credit_assessment import api as credit_api  # noqa: E402
from farm_monitoring.api import routes as farm_monitoring_router  # noqa: E402
from esg_carbon.api import router as esg_carbon_router  # noqa: E402
from service_runtime import verify_service_key  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    rt.open_mongo()
    await credit_api.startup()
    yield
    await credit_api.shutdown()
    rt.close_mongo()


app = FastAPI(
    title="Farm Intelligence API",
    description=(
        "AgriStack-linked credit assessment, crop classification and monitoring, "
        "and farm-level monitoring (Field Registry)."
    ),
    version="5.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=rt.cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health/live")
async def health_live() -> Dict[str, str]:
    """Fast liveness probe — no Mongo or pipeline work (use before enqueue)."""
    return {"status": "ok"}


@app.get("/health")
async def health() -> Dict[str, Any]:
    use_mdb = os.environ.get("USE_MONGODB", "true").strip().lower() in ("1", "true", "yes")
    reaped = await credit_api.reap_for_health()
    return {
        "status": "ok",
        **credit_api.health_fields(),
        "mongodb": use_mdb and rt.mongo() is not None,
        "stuck_running_reaped": reaped,
        "components": ["credit_assessment", "classification_monitoring", "farm_monitoring"],
    }


# Alias for load balancers that probe /
@app.get("/")
async def root() -> Dict[str, str]:
    return {"service": "farm-intelligence-api", "docs": "/docs"}


app.include_router(credit_api.router)
app.include_router(classification_monitoring_router)
# Field Registry (WP5): POST /v1/parcels and friends, behind the same service key.
app.include_router(farm_monitoring_router, dependencies=[Depends(verify_service_key)])
# ESG & Carbon (DMRV): projects, framework checks, evidence and packs, behind the same key.
app.include_router(esg_carbon_router, dependencies=[Depends(verify_service_key)])
