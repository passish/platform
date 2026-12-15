-- Independent synthetic target (shop and booking). It deliberately has NO unique
-- constraint on operation_key so blind resubmission would be visible as a duplicate effect.
CREATE TABLE submissions (
    id bigserial PRIMARY KEY,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    product text NOT NULL,
    operation_key text NOT NULL,
    worker text NOT NULL,
    outcome text NOT NULL DEFAULT 'received'
);
CREATE TABLE lookups (
    id bigserial PRIMARY KEY,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    product text NOT NULL,
    operation_key text NOT NULL,
    worker text NOT NULL,
    outcome text NOT NULL
);
CREATE TABLE shop_orders (
    id bigserial PRIMARY KEY,
    operation_key text NOT NULL,
    sku text NOT NULL,
    quantity integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE booking_reservations (
    id bigserial PRIMARY KEY,
    operation_key text NOT NULL,
    slot text NOT NULL,
    guests integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Fault plan owned by the harness. kind: reject_before_commit | lookup_unavailable
CREATE TABLE faults (
    product text NOT NULL,
    kind text NOT NULL,
    remaining integer NOT NULL,
    PRIMARY KEY (product, kind)
);

-- Optional fencing per product. With fencing on, a submit or lookup carries a fencing
-- token; submits with a token below the highest seen for the key are refused before
-- commit (outcome 'fenced'). With fencing off the target ignores tokens entirely.
CREATE TABLE target_config (
    product text PRIMARY KEY,
    fencing boolean NOT NULL
);
INSERT INTO target_config VALUES ('shop', true), ('booking', false);
CREATE TABLE fences (
    product text NOT NULL,
    operation_key text NOT NULL,
    token integer NOT NULL,
    PRIMARY KEY (product, operation_key)
);
