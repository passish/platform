#!/bin/sh
# Creates the Dapr engine database and the separate Passish-style ledger database.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE DATABASE dapr;
CREATE DATABASE passish;
SQL
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname passish -f /sql/ledger.sql
