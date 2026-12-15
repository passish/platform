-- Passish-side business ledger for the prototype. Engine checkpoints live in the
-- separate "dapr" database; business intent, attempts and evidence live here.
CREATE TABLE operations (
    operation_key text PRIMARY KEY,
    mission_id text NOT NULL,
    -- Engine instance ID. Distinct from the logical mission ID, so the same mission ID
    -- in another org or product is a different workflow instance and operation.
    instance_id text NOT NULL,
    org text NOT NULL DEFAULT 'org-synthetic',
    product text NOT NULL,
    target_fencing boolean NOT NULL DEFAULT false,
    absence_confirmed boolean NOT NULL DEFAULT false,
    state text NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL,
    generation integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    cancel_requested boolean NOT NULL DEFAULT false,
    effect_id bigint,
    reason text,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (org, product, mission_id),
    UNIQUE (instance_id)
);
CREATE TABLE attempts (
    id bigserial PRIMARY KEY,
    operation_key text NOT NULL,
    generation integer NOT NULL,
    worker text NOT NULL,
    kind text NOT NULL,
    outcome text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE evidence (
    operation_key text PRIMARY KEY,
    effect_id bigint NOT NULL,
    fingerprint text NOT NULL,
    worker text NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE evidence_writes (
    id bigserial PRIMARY KEY,
    operation_key text NOT NULL,
    worker text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE completions (
    id bigserial PRIMARY KEY,
    mission_id text NOT NULL,
    operation_key text NOT NULL,
    outcome text NOT NULL,
    worker text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE stale_rejections (
    id bigserial PRIMARY KEY,
    operation_key text NOT NULL,
    generation integer NOT NULL,
    worker text NOT NULL,
    detail text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Harness-owned interruption plan. A worker that reaches a planned point records it and
-- then blocks until the harness kills the whole worker pod with SIGKILL.
-- Keyed by engine instance ID (equal to the mission ID in the baseline suites).
CREATE TABLE chaos (
    instance_id text NOT NULL,
    point text NOT NULL,
    remaining integer NOT NULL,
    hold_seconds integer, -- NULL: hold until killed; otherwise continue after the hold
    PRIMARY KEY (instance_id, point)
);
CREATE TABLE chaos_fired (
    id bigserial PRIMARY KEY,
    instance_id text NOT NULL,
    point text NOT NULL,
    worker text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Settlement extensions (feat/v002-settlement).
-- Stable scoped business identity: one business completion per (org, product, mission).
-- The primary key is the atomic uniqueness; every attempt, accepted or not, is logged.
CREATE TABLE business_completions (
    org text NOT NULL,
    product text NOT NULL,
    mission_id text NOT NULL,
    operation_key text NOT NULL,
    outcome text NOT NULL,
    settled_by text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (org, product, mission_id)
);
CREATE TABLE completion_attempts (
    id bigserial PRIMARY KEY,
    org text NOT NULL,
    product text NOT NULL,
    mission_id text NOT NULL,
    outcome text NOT NULL,
    actor text NOT NULL,
    accepted boolean NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Per-scope submission budget; reserved atomically with the SUBMIT claim.
CREATE TABLE budgets (
    org text NOT NULL,
    product text NOT NULL,
    submit_limit integer NOT NULL,
    submit_used integer NOT NULL DEFAULT 0,
    PRIMARY KEY (org, product)
);
-- Delegated policy state; revocation blocks new mutations but not reconciliation.
CREATE TABLE policies (
    org text NOT NULL,
    product text NOT NULL,
    revoked boolean NOT NULL DEFAULT false,
    revoked_at timestamptz,
    PRIMARY KEY (org, product)
);
-- Independent reconciler passes and decisions.
CREATE TABLE reconciliations (
    id bigserial PRIMARY KEY,
    pass_id text NOT NULL,
    operation_key text NOT NULL,
    engine_status text NOT NULL,
    from_state text NOT NULL,
    to_state text NOT NULL,
    action text NOT NULL,
    detail text NOT NULL DEFAULT '',
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
