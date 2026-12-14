"""Storage interface (WP3): same behaviour on every backend, no driver outside the adapter."""
from __future__ import annotations

import os
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from fi_platform.storage import (Alert, Conflict, GroundTruth, Lgd, Observation, Parcel,
                                 ParcelSeasonState, memory_storage, mongo_storage, storage_from_env)
from fi_platform.storage.collection import matches, sort_docs

PACKAGES = Path(__file__).resolve().parents[2]
SQUARE = {"type": "Polygon", "coordinates": [[[70.8, 22.3], [70.801, 22.3], [70.801, 22.301], [70.8, 22.3]]]}
RAJKOT = Lgd(state="Gujarat", district="Rajkot", taluka="Gondal", village="Bandra")


# ------------------------------------------------------------------ fake pymongo database
class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, keys):
        self._docs = sort_docs(self._docs, keys)
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def __iter__(self):
        return iter([dict(d) for d in self._docs])


class _FakeCol:
    """Just enough of pymongo.collection.Collection, including unique indexes."""

    def __init__(self):
        self.docs, self.unique = {}, []

    def create_index(self, keys, unique=False, partialFilterExpression=None, name=None):
        if unique:
            self.unique.append(([k for k, _ in keys], partialFilterExpression or {}))
        return name

    def _check_unique(self, doc):
        from pymongo.errors import DuplicateKeyError

        for keys, partial in self.unique:
            if any(not isinstance(doc.get(k.split(".")[0]), str) for k, c in partial.items()):
                continue
            key = tuple(doc.get(k) for k in keys)
            if any(o["_id"] != doc["_id"] and tuple(o.get(k) for k in keys) == key for o in self.docs.values()):
                raise DuplicateKeyError("E11000 duplicate key", 11000)

    def find_one(self, f):
        d = self.docs.get(f["_id"])
        return dict(d) if d else None

    def replace_one(self, f, doc, upsert=False):
        self._check_unique(doc)
        self.docs[f["_id"]] = dict(doc)

    def insert_one(self, doc):
        from pymongo.errors import DuplicateKeyError

        if doc["_id"] in self.docs:
            raise DuplicateKeyError("E11000 duplicate key", 11000)
        self._check_unique(doc)
        self.docs[doc["_id"]] = dict(doc)

    def update_one(self, f, update):
        d = self.docs.get(f["_id"])
        if d:
            d.update(update["$set"])
        return SimpleNamespace(matched_count=1 if d else 0)

    def find(self, f):
        return _Cursor([d for d in self.docs.values() if matches(d, f)])


class _FakeDb(dict):
    def __missing__(self, name):
        self[name] = _FakeCol()
        return self[name]


def _live_mongo():
    uri = os.environ.get("FI_TEST_MONGODB_URI")          # explicit opt-in; never the app database
    if not uri:
        return None
    from fi_platform.storage.mongo import connect

    return connect(uri, f"fi_platform_test_{uuid.uuid4().hex[:8]}")


BACKENDS = (["memory", "mongo_adapter"] + (["mongo_live"] if os.environ.get("FI_TEST_MONGODB_URI") else [])
            + (["postgres_live"] if os.environ.get("FI_TEST_DATABASE_URL") else []))


def _live_postgres():
    """A throwaway schema on FI_TEST_DATABASE_URL (e.g. a Supabase test project); dropped after."""
    from fi_platform.storage.postgres import connect

    conn = connect(os.environ["FI_TEST_DATABASE_URL"])
    schema = f"fi_platform_test_{uuid.uuid4().hex[:8]}"
    conn.cursor().execute(f"CREATE SCHEMA {schema}")
    conn.cursor().execute(f"SET search_path TO {schema}")
    return conn, schema


@pytest.fixture(params=BACKENDS)
def store(request):
    if request.param == "memory":
        yield memory_storage()
    elif request.param == "mongo_adapter":
        yield mongo_storage(_FakeDb())
    elif request.param == "postgres_live":
        from fi_platform.storage import postgres_storage

        conn, schema = _live_postgres()
        yield postgres_storage(conn)
        conn.cursor().execute(f"DROP SCHEMA {schema} CASCADE")
        conn.close()
    else:
        db = _live_mongo()
        yield mongo_storage(db)
        db.client.drop_database(db.name)


def _parcel(**kw):
    return Parcel(geometry=SQUARE, lgd=RAJKOT, area_ha=0.6, **kw)


# ------------------------------------------------------------------ parcels
def test_parcel_round_trip_keeps_created_at_and_bumps_updated(store):
    p = store.parcels.put(_parcel(external_ref="AB-1", declared_crop="Cotton", declared_sowing=date(2027, 6, 20)))
    assert p.parcel_id.startswith("pcl_")
    got = store.parcels.get(p.parcel_id)
    assert got == p and got.declared_sowing == date(2027, 6, 20) and got.lgd.district == "Rajkot"
    fresh = _parcel(parcel_id=p.parcel_id, external_ref="AB-1", declared_crop="Groundnut",
                    created_at=datetime(2030, 1, 1, tzinfo=timezone.utc))          # a replace from a new request
    again = store.parcels.put(fresh)
    assert again.created_at == p.created_at and again.updated_at >= p.updated_at
    assert store.parcels.get(p.parcel_id).declared_crop == "Groundnut"


def test_external_ref_is_unique_per_tenant(store):
    a = store.parcels.put(_parcel(external_ref="AB-1"))
    assert store.parcels.by_external_ref("default", "AB-1").parcel_id == a.parcel_id
    with pytest.raises(Conflict):
        store.parcels.put(_parcel(external_ref="AB-1"))
    store.parcels.put(_parcel(external_ref="AB-1", tenant="other"))       # another tenant may reuse it
    store.parcels.put(_parcel())
    store.parcels.put(_parcel())                                          # no ref: never a conflict


def test_parcels_by_place_and_retire(store):
    a = store.parcels.put(_parcel())
    store.parcels.put(Parcel(geometry=SQUARE, lgd=Lgd(state="Gujarat", district="Rajkot", village="Other")))
    store.parcels.put(Parcel(geometry=SQUARE, lgd=Lgd(state="Maharashtra", district="Beed")))
    assert len(store.parcels.in_place({"state": "Gujarat", "district": "Rajkot"})) == 2
    assert [p.parcel_id for p in store.parcels.in_place(RAJKOT)] == [a.parcel_id]
    assert store.parcels.retire(a.parcel_id)
    assert store.parcels.in_place(RAJKOT) == [] and len(store.parcels.in_place(RAJKOT, active_only=False)) == 1
    with pytest.raises(ValueError):
        store.parcels.in_place({})


def test_parcel_geometry_and_boundary_rules():
    feature = {"type": "Feature", "properties": {"x": 1}, "geometry": SQUARE}
    assert Parcel(geometry=feature).geometry == SQUARE                    # bare GeoJSON geometry stored
    with pytest.raises(ValidationError):
        Parcel(geometry={"type": "LineString", "coordinates": [[0, 0], [1, 1]]})
    with pytest.raises(ValidationError):                                  # decision 4.4: never auto-confirmed
        Parcel(geometry=SQUARE, source="delineation_suggested")
    Parcel(geometry=SQUARE, source="delineation_suggested", boundary_confirmed=False)


# ------------------------------------------------------------------ season state
def _state(as_of, **kw):
    return ParcelSeasonState(parcel_id="pcl_1", season="kharif", year=2027, as_of=as_of, run_id=f"r{as_of}", **kw)


def test_state_latest_history_and_rerun_replaces(store):
    store.states.put(_state(date(2027, 8, 1), stage="vegetative"))
    store.states.put(_state(date(2027, 8, 6), stage="vegetative", health_percentile=40))
    store.states.put(_state(date(2027, 8, 6), stage="flowering", health_percentile=55))   # rerun same date
    hist = store.states.history("pcl_1", "kharif", 2027)
    assert [s.as_of for s in hist] == [date(2027, 8, 1), date(2027, 8, 6)]
    latest = store.states.latest("pcl_1", "kharif", 2027)
    assert latest.stage == "flowering" and latest.run_id == "r2027-08-06"
    assert store.states.latest("pcl_1", "rabi", 2027) is None


def test_village_context_parcels_get_no_health_score():
    with pytest.raises(ValidationError):
        _state(date(2027, 8, 1), pixel_class="village_context", health_percentile=50)
    _state(date(2027, 8, 1), pixel_class="village_context", low_resolution=True)


# ------------------------------------------------------------------ observations
def test_observation_review_queue(store):
    a = store.observations.add(Observation(parcel_id="pcl_1", kind="declared_crop", value={"crop": "Cotton"},
                                           observed_on=date(2027, 6, 25)))
    store.observations.add(Observation(parcel_id="pcl_1", kind="sowing_date", value={"date": "2027-06-20"},
                                       observed_on=date(2027, 6, 25)))
    with pytest.raises(Conflict):
        store.observations.add(a)
    assert len(store.observations.pending()) == 2
    assert store.observations.review(a.observation_id, "accepted", "qa@console")
    assert [o.kind for o in store.observations.pending()] == ["sowing_date"]
    assert store.observations.for_parcel("pcl_1", kind="declared_crop")[0].reviewed_by == "qa@console"
    with pytest.raises(ValueError):
        store.observations.review(a.observation_id, "pending", "x")


# ------------------------------------------------------------------ alerts
def _alert(starts, expires, **kw):
    return Alert(parcel_id="pcl_1", type="pest_risk_window", severity="moderate", starts=starts, expires=expires,
                 rule_id="CTN-WHITEFLY", agent="whitefly", evidence={"mean_rh_pct": 62.0}, **kw)


def test_alerts_are_idempotent_and_filter_by_activity(store):
    a = _alert(date(2027, 8, 1), date(2027, 8, 10))
    assert store.alerts.add(a) is True
    assert store.alerts.add(_alert(date(2027, 8, 1), date(2027, 8, 12))) is False   # same event_id
    store.alerts.add(_alert(date(2027, 9, 1), date(2027, 9, 5)))
    assert len(store.alerts.for_parcel("pcl_1")) == 2
    assert [x.alert_id for x in store.alerts.for_parcel("pcl_1", active_on=date(2027, 8, 10))] == [a.alert_id]
    assert store.alerts.for_parcel("pcl_1", active_on=date(2027, 8, 20)) == []
    assert len(store.alerts.undelivered()) == 2
    when = datetime(2027, 8, 2, tzinfo=timezone.utc)
    assert store.alerts.mark_delivered(a.alert_id, when)
    assert len(store.alerts.undelivered()) == 1 and store.alerts.get(a.alert_id).delivered_at == when
    assert store.alerts.get(a.alert_id).evidence == {"mean_rh_pct": 62.0}


def test_alert_rules():
    with pytest.raises(ValidationError):
        _alert(date(2027, 8, 10), date(2027, 8, 1))
    with pytest.raises(ValidationError):
        Alert(parcel_id="p", type="pest_detected", severity="high", starts=date(2027, 8, 1), expires=date(2027, 8, 2))


# ------------------------------------------------------------------ ground truth
def test_ground_truth_one_per_parcel_season(store):
    store.ground_truth.put(GroundTruth(parcel_id="pcl_1", season="kharif", year=2027, crop="Cotton"))
    store.ground_truth.put(GroundTruth(parcel_id="pcl_1", season="kharif", year=2027, crop="Groundnut",
                                       observation_ids=("obs_a",)))
    store.ground_truth.put(GroundTruth(parcel_id="pcl_2", season="kharif", year=2027, crop="Cotton"))
    season = store.ground_truth.for_season("kharif", 2027)
    assert [(g.parcel_id, g.crop) for g in season] == [("pcl_1", "Groundnut"), ("pcl_2", "Cotton")]
    assert store.ground_truth.for_parcel("pcl_1")[0].observation_ids == ("obs_a",)


# ------------------------------------------------------------------ backend wiring
def test_mongo_documents_use_string_ids_and_json_values():
    db = _FakeDb()
    s = mongo_storage(db)
    p = s.parcels.put(_parcel(declared_sowing=date(2027, 6, 20)))
    doc = db["parcels"].docs[p.parcel_id]
    assert doc["_id"] == p.parcel_id and doc["declared_sowing"] == "2027-06-20"
    assert doc["geometry"]["type"] == "Polygon"
    assert set(db) == {"parcels", "parcel_state", "parcel_observations", "alerts", "ground_truth",
                       "parcel_rasters", "village_baselines", "esg_projects", "esg_evidence",
                       "webhooks", "webhook_deliveries",                       # WP8 (P6)
                       "boundary_checks", "boundary_versions"}                 # S18 (P7)


def test_storage_from_env(monkeypatch):
    monkeypatch.setenv("FI_STORAGE", "memory")
    assert storage_from_env().backend == "memory"
    monkeypatch.delenv("FI_STORAGE")
    monkeypatch.delenv("MONGODB_URI", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        storage_from_env()
    from fi_platform.storage import resolve_backend

    monkeypatch.setenv("MONGODB_URI", "mongodb://example")
    assert resolve_backend() == "mongo"
    monkeypatch.setenv("DATABASE_URL", "postgresql://example")       # Supabase wins for Farm Monitoring
    assert resolve_backend() == "supabase"
    monkeypatch.setenv("FI_STORAGE", "mongo")
    assert resolve_backend() == "mongo"
    monkeypatch.setenv("FI_STORAGE", "oracle")
    with pytest.raises(RuntimeError):
        resolve_backend()


def test_unsupported_filters_are_refused():
    with pytest.raises(ValueError):
        memory_storage().parcels._many({"x": {"$regex": "a"}})


def test_no_database_driver_outside_the_adapter():
    """WP3 done-when: no new feature code calls a database driver directly (Mongo or Supabase/Postgres)."""
    driver = re.compile(r"^\s*(import|from)\s+(pymongo|bson|motor|psycopg|sqlalchemy)\b", re.M)
    allowed = {PACKAGES / "fi_platform" / "src" / "fi_platform" / "storage" / name
               for name in ("mongo.py", "postgres.py")}
    offenders = [str(f.relative_to(PACKAGES)) for f in PACKAGES.glob("*/src/**/*.py")
                 if f not in allowed and driver.search(f.read_text(encoding="utf-8"))]
    assert offenders == []


def test_esg_evidence_reruns_supersede_and_keep_history():
    from fi_platform.storage import EsgProject, EvidenceItem, memory_storage

    store = memory_storage()
    pr = store.esg_projects.put(EsgProject(name="Coffee estates", frameworks=["eudr"], parcel_ids=["p1"], org_id="o1"))
    assert [p.project_id for p in store.esg_projects.for_tenant("default", org_id="o1")] == [pr.project_id]
    assert store.esg_projects.for_tenant("default", org_id="o2") == []
    first = store.esg_evidence.add_check(EvidenceItem(project_id=pr.project_id, parcel_id="p1", framework="eudr",
                                                      check="deforestation_free", title="run 1", verdict="loss_after_cutoff"))
    second = store.esg_evidence.add_check(EvidenceItem(project_id=pr.project_id, parcel_id="p1", framework="eudr",
                                                       check="deforestation_free", title="run 2", verdict="no_forest_at_cutoff"))
    live = store.esg_evidence.for_project(pr.project_id)
    assert [e.evidence_id for e in live] == [second.evidence_id]
    assert len(store.esg_evidence.for_project(pr.project_id, include_superseded=True)) == 2
    assert store.esg_evidence.get(first.evidence_id).superseded is True
    assert store.esg_evidence.review(second.evidence_id, "accepted_by_team", "head@x.in", "checked on site")
    assert store.esg_evidence.get(second.evidence_id).status == "accepted_by_team"


def test_find_can_return_only_some_fields():
    from fi_platform.storage.collection import MemoryCollection, project

    doc = {"raster_id": "r1", "product": "ndvi", "meta": {"stats": {"mean": 0.5}, "note": "long text"}, "sha256": "x"}
    assert project(doc, ("raster_id", "meta.stats", "meta.missing")) == {"raster_id": "r1", "meta": {"stats": {"mean": 0.5}}}
    col = MemoryCollection()
    col.upsert("r1", doc)
    assert col.find({"product": "ndvi"}, fields=("product", "meta.note")) == [{"product": "ndvi", "meta": {"note": "long text"}}]
