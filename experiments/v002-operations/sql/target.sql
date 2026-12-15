-- Synthetic target records for the operations experiment. No uniqueness on purpose:
-- a repeated activity execution must remain visible as a second row.
CREATE TABLE attempts (
    id bigserial PRIMARY KEY,
    instance_id text NOT NULL,
    step text NOT NULL,
    activity text NOT NULL,
    variant text NOT NULL,
    pod text NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE effects (LIKE attempts INCLUDING ALL);
