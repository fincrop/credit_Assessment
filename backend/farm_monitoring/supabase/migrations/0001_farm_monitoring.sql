-- Farm Monitoring schema for Supabase (Postgres). Generated from
-- fi_platform.storage.postgres.SCHEMA_SQL; the API runs the same statements on first use
-- (idempotent), so running this file in the Supabase SQL editor is optional.
-- farm_monitoring/tests/test_farm_archive.py keeps the two identical.

CREATE TABLE IF NOT EXISTS parcels (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE parcels ENABLE ROW LEVEL SECURITY;

CREATE UNIQUE INDEX IF NOT EXISTS parcels_tenant_external_ref ON parcels ((doc->>'tenant'), (doc->>'external_ref')) WHERE jsonb_typeof(doc->'external_ref') = 'string';

CREATE INDEX IF NOT EXISTS parcels_lgd_place ON parcels ((doc#>>'{lgd,state}'), (doc#>>'{lgd,district}'), (doc#>>'{lgd,village}'));

CREATE INDEX IF NOT EXISTS parcels_tenant_status ON parcels ((doc->>'tenant'), (doc->>'status'));

CREATE TABLE IF NOT EXISTS parcel_state (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE parcel_state ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS parcel_state_season_asof ON parcel_state ((doc->>'parcel_id'), (doc->>'season'), (doc->'year'), (doc->>'as_of'));

CREATE TABLE IF NOT EXISTS parcel_observations (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE parcel_observations ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS parcel_observations_kind ON parcel_observations ((doc->>'parcel_id'), (doc->>'kind'));

CREATE INDEX IF NOT EXISTS parcel_observations_review ON parcel_observations ((doc->>'review_status'), (doc->>'reported_at'));

CREATE TABLE IF NOT EXISTS alerts (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE alerts ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS alerts_parcel_expires ON alerts ((doc->>'parcel_id'), (doc->>'expires'));

CREATE INDEX IF NOT EXISTS alerts_delivery ON alerts ((doc->>'delivered_at'), (doc->>'created_at'));

CREATE TABLE IF NOT EXISTS ground_truth (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE ground_truth ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS ground_truth_season_year ON ground_truth ((doc->>'season'), (doc->'year'));

CREATE TABLE IF NOT EXISTS parcel_rasters (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE parcel_rasters ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS parcel_rasters_product_date ON parcel_rasters ((doc->>'parcel_id'), (doc->>'product'), (doc->>'observed_on'));

CREATE TABLE IF NOT EXISTS village_baselines (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE village_baselines ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS village_baselines_season_asof ON village_baselines ((doc->>'village_key'), (doc->>'season'), (doc->'year'), (doc->>'as_of'));
