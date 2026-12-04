-- ESG & Carbon (DMRV): projects and evidence (28 Nov 2026).
-- Applied automatically at start-up as well (CREATE ... IF NOT EXISTS); kept here for the record.
CREATE TABLE IF NOT EXISTS esg_projects (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE esg_projects ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS esg_projects_tenant_org ON esg_projects ((doc->>'tenant'), (doc->>'org_id'));

CREATE TABLE IF NOT EXISTS esg_evidence (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE esg_evidence ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS esg_evidence_project ON esg_evidence ((doc->>'project_id'), (doc->>'framework'), (doc->>'parcel_id'), (doc->>'check'));
