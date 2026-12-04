"""The API image can import the gateway, every component, the raster engine and the Knowledge Library (D5).

No Docker here: the test rebuilds the image layout from the Dockerfile's own
COPY lines in a temp folder and imports from there in a clean interpreter.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import monitoring_package as mp

REPO = Path(__file__).resolve().parents[3]              # common/tests -> common -> backend -> repo
BACKEND = REPO / "backend"
DOCKERFILE = BACKEND / "Dockerfile"


def _copies() -> tuple[str, list[tuple[str, str]]]:
    workdir, copies = "/", []
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if parts[:1] == ["WORKDIR"]:
            workdir = parts[1]
        elif parts[:1] == ["COPY"] and len(parts) == 3:
            src, dest = parts[1], parts[2]
            if not dest.startswith("/"):
                dest = workdir if dest in (".", "./") else f"{workdir}/{dest}"
            if (REPO / src).is_file() and dest == workdir:
                dest = f"{workdir}/{Path(src).name}"
            copies.append((src, dest))
    return workdir, copies


def _allowed() -> list[str]:
    lines = (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
    return [ln[1:] for ln in lines if ln.startswith("!") and "*" not in ln]


def test_every_copied_path_is_sent_in_the_build_context():
    _, copies = _copies()
    allowed = _allowed()
    for src, _ in copies:
        assert (REPO / src).exists(), src
        assert any(src == a or src.startswith(a + "/") for a in allowed), f"{src} is ignored by .dockerignore"


def test_secrets_stay_out_of_the_build_context():
    text = (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
    rules = [ln for ln in text if ln and not ln.startswith("#")]
    assert rules[0] == "*"                                   # deny by default
    assert "**/.env" in rules and "**/.env.*" in rules
    assert "**/gee_service_account.json" in rules and "backend/secrets" in rules


def _ignore(_dir, names):
    return [n for n in names if n in ("__pycache__", ".pytest_cache", "outputs", "cache", "tests", ".env")
            or n.endswith((".pyc", ".egg-info", ".joblib", ".ckpt"))]


def test_image_layout_imports_the_engine_and_knowledge(tmp_path):
    workdir, copies = _copies()
    root = tmp_path / "img"
    for src, dest in copies:
        target = root / dest.lstrip("/")
        source = REPO / src
        if source.is_dir():
            shutil.copytree(source, target, ignore=_ignore, dirs_exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    cwd = root / workdir.lstrip("/")
    pkgs = cwd / "common" / "packages"
    probe = f"""
import sys
# PYTHONPATH of the image: /app/backend and /app/backend/common, plus the installed packages
sys.path[:0] = [{str(cwd)!r}, {str(cwd / "common")!r}] + [str(p) for p in {[str(pkgs / n / 'src') for n in ('fi_core', 'fi_knowledge', 'fi_platform')]!r}]
import app as gateway
paths = {{getattr(r, "path", "") for r in gateway.app.routes}}
for p in ("/v1/jobs/assess", "/v1/report/{{farmer_id}}", "/v1/jobs/classify", "/v1/jobs/monitor", "/v1/parcels",
          "/v1/esg/projects"):
    assert p in paths, (p, sorted(paths))
from classification_monitoring import monitoring_runner as mr
mr._monitoring_package()
from src.raster import engine, knowledge as kn
import fi_core, fi_knowledge, fi_platform.storage
for mod in (engine, fi_core, fi_knowledge, fi_platform.storage):
    assert mod.__file__.startswith({str(root)!r}), mod.__file__
assert mr.district_yields_table().exists()
kb = kn.EngineKnowledge("kharif", None, {{"state": "Gujarat", "district": "Rajkot"}})
assert kb.zone_id == "GJ-north-saurashtra", kb.zone_id
assert "Cotton" in kb.curves()
print("ok")
"""
    env = {k: v for k, v in os.environ.items()
           if k not in (mp.MONITORING_ROOT_ENV, mp.REPO_ROOT_ENV, mp.BACKEND_ROOT_ENV, "DISTRICT_YIELDS_PATH",
                        "PYTHONPATH", "MONGODB_URI")}
    out = subprocess.run([sys.executable, "-c", probe], cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0 and out.stdout.strip().endswith("ok"), out.stderr[-3000:]


def test_env_overrides_the_monitoring_root(monkeypatch, tmp_path):
    monkeypatch.delenv(mp.MONITORING_ROOT_ENV, raising=False)
    monkeypatch.delenv(mp.REPO_ROOT_ENV, raising=False)
    monkeypatch.delenv(mp.BACKEND_ROOT_ENV, raising=False)
    assert mp.monitoring_root() == BACKEND / "classification_monitoring" / "crop_monitoring"
    monkeypatch.setenv(mp.REPO_ROOT_ENV, str(tmp_path))
    assert mp.monitoring_root() == tmp_path / "backend" / "classification_monitoring" / "crop_monitoring"
    monkeypatch.setenv(mp.MONITORING_ROOT_ENV, str(tmp_path / "mon"))
    assert mp.ensure_importable() == tmp_path / "mon" and str(tmp_path / "mon") in sys.path
    sys.path.remove(str(tmp_path / "mon"))
