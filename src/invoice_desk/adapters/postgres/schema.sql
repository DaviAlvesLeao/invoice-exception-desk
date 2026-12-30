-- Safe to run again. Until version 1 is released, a changed table means a new database.

CREATE TABLE IF NOT EXISTS invoices (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    file_sha256 text NOT NULL UNIQUE,
    pdf bytea NOT NULL,
    state text NOT NULL DEFAULT 'received',
    review_reason text,
    errors jsonb NOT NULL DEFAULT '[]',
    extracted jsonb,
    supplier_id text,
    -- First comparison only. It decides which of two copies came first.
    matched_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS invoices_matched ON invoices (supplier_id, matched_at)
    WHERE matched_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS discrepancies (
    invoice_id uuid NOT NULL REFERENCES invoices (id) ON DELETE CASCADE,
    position smallint NOT NULL,
    type text NOT NULL,
    sku text,
    amount_at_risk numeric(14, 2) NOT NULL CHECK (amount_at_risk >= 0),
    duplicate_of text,
    PRIMARY KEY (invoice_id, position),
    UNIQUE NULLS NOT DISTINCT (invoice_id, type, sku)
);

CREATE TABLE IF NOT EXISTS jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL,
    invoice_id uuid NOT NULL REFERENCES invoices (id) ON DELETE CASCADE,
    dedupe_key text NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'done', 'dead')),
    run_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts > 0),
    -- Failures of outside systems. They do not use up attempts, and 50 last more than three hours.
    outages integer NOT NULL DEFAULT 0,
    max_outages integer NOT NULL DEFAULT 50 CHECK (max_outages > 0),
    locked_until timestamptz,
    lease_token uuid,
    last_error text
);

CREATE INDEX IF NOT EXISTS jobs_open ON jobs (run_at) WHERE status IN ('pending', 'running');

-- Transactional outbox. Nothing reads it in version 1.
CREATE TABLE IF NOT EXISTS outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_type text NOT NULL,
    invoice_id uuid NOT NULL REFERENCES invoices (id) ON DELETE CASCADE,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
