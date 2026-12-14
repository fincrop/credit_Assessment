-- Webhooks (WP8, 10 Dec 2026): client subscriptions and the delivery log for signed alert.created events.
-- Applied automatically at start-up as well (CREATE ... IF NOT EXISTS); kept here for the record.
CREATE TABLE IF NOT EXISTS webhooks (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE webhooks ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS webhooks_tenant ON webhooks ((doc->>'tenant'), (doc->>'active'));

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id text PRIMARY KEY,
    doc jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE webhook_deliveries ENABLE ROW LEVEL SECURITY;

CREATE INDEX IF NOT EXISTS webhook_deliveries_tenant ON webhook_deliveries ((doc->>'tenant'), (doc->>'status'), (doc->>'updated_at'));
