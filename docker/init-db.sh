#!/bin/sh
# Runs once, when the database is created. The application gets its own account, without administrator rights.
set -eu
psql -v ON_ERROR_STOP=1 -v password="$APP_DB_PASSWORD" -U "$POSTGRES_USER" -d postgres <<'SQL'
CREATE ROLE supplysense LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE supplysense OWNER supplysense;
REVOKE CONNECT ON DATABASE supplysense FROM PUBLIC;
SQL
