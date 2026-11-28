"""Where each component's code and data live, in a checkout or the API image.

Layout (repo and image alike; the image is rooted at ``/app``)::

    backend/
      common/                               shared core (this file)
      classification_monitoring/
        crop_monitoring/                    raster monitoring engine (``import src.raster...``)
        classification_model/               offline trainer (``src/``), not in the image
        evaluation/reference/               official district yields and templates
      credit_assessment/  farm_monitoring/  agristack/

Environment overrides for any other layout:
``FI_BACKEND_ROOT`` (the ``backend`` folder), ``CROP_MONITORING_ROOT``
(the monitoring engine) and ``FI_REPO_ROOT`` (the folder holding ``backend``).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

MONITORING_ROOT_ENV = "CROP_MONITORING_ROOT"
REPO_ROOT_ENV = "FI_REPO_ROOT"
BACKEND_ROOT_ENV = "FI_BACKEND_ROOT"

_COMMON = Path(__file__).resolve().parent            # .../backend/common


def backend_root() -> Path:
    env = os.environ.get(BACKEND_ROOT_ENV)
    if env:
        return Path(env)
    repo = os.environ.get(REPO_ROOT_ENV)
    if repo:
        return Path(repo) / "backend"
    return _COMMON.parent


def repo_root() -> Path:
    env = os.environ.get(REPO_ROOT_ENV)
    return Path(env) if env else backend_root().parent


def classification_monitoring_root() -> Path:
    return backend_root() / "classification_monitoring"


def monitoring_root() -> Path:
    env = os.environ.get(MONITORING_ROOT_ENV)
    return Path(env) if env else classification_monitoring_root() / "crop_monitoring"


def classification_model_root() -> Path:
    return classification_monitoring_root() / "classification_model"


def evaluation_root() -> Path:
    return classification_monitoring_root() / "evaluation"


def ensure_importable() -> Path:
    """Put the monitoring engine on sys.path so ``import src.raster...`` works. Returns its root."""
    root = monitoring_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root
