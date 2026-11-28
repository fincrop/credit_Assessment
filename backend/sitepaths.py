"""Import roots for every backend entry point (API, worker, scripts, tests).

``backend/`` holds the component packages (``credit_assessment``,
``classification_monitoring``, ``farm_monitoring``); ``backend/common`` holds the
shared core, imported by its own module names (``config``, ``utils``,
``crop_analysis``, ``data_acquisition``, ``mongodb_helper``). Importing this
module puts both on ``sys.path``; the Docker image sets ``PYTHONPATH`` to the
same two folders.
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent
COMMON_ROOT = BACKEND_ROOT / "common"

for _p in (str(COMMON_ROOT), str(BACKEND_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


# These belong to this project only: when backend/.env sets them they win over a
# machine-wide variable of the same name (e.g. another project's DATABASE_URL).
PROJECT_KEYS = ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_KEY", "STORAGE_BUCKET")


def load_env() -> None:
    """Load ``backend/.env``. Other variables already set are kept; ``PROJECT_KEYS`` from the file win."""
    try:
        from dotenv import dotenv_values, load_dotenv
    except ImportError:
        return
    path = BACKEND_ROOT / ".env"
    load_dotenv(path)
    if path.is_file():
        import os

        for key, value in dotenv_values(path).items():
            if key in PROJECT_KEYS and value:
                os.environ[key] = value
