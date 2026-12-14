-- Boundary checks (S18, 10 Dec 2026): pixel-level checks per parcel and run, and each parcel's
-- boundary history. Applied automatically at start-up as well; kept here for the record.
CREATE TABLE IF NOT EXISTS boundary_checks (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE boundary_checks ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS boundary_checks_subject ON boundary_checks ((doc->>'subject_id'), (doc->>'as_of'));

CREATE INDEX IF NOT EXISTS boundary_checks_review ON boundary_checks ((doc->>'tenant'), (doc->>'review_stage'), (doc->>'decision'));

CREATE TABLE IF NOT EXISTS boundary_versions (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE boundary_versions ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS boundary_versions_parcel ON boundary_versions ((doc->>'parcel_id'), (doc->'version'));
