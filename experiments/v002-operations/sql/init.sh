#!/bin/sh
# Creates the engine state database and the synthetic target database (local only).
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c 'CREATE DATABASE dapr' -c 'CREATE DATABASE target'
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d target -f /docker-entrypoint-initdb.d/target.sql.in
