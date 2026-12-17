#!/bin/sh
set -eu

MEMENTO_INIT_APP_PASSWORD=$(cat "$MEMENTO_POSTGRES_PASSWORD_FILE")
if [ -z "$MEMENTO_INIT_APP_PASSWORD" ]; then
    echo 'The Memento PostgreSQL application password is empty.' >&2
    exit 1
fi
export MEMENTO_INIT_APP_PASSWORD

psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
\getenv app_password MEMENTO_INIT_APP_PASSWORD
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE ROLE agent_memory LOGIN PASSWORD :'app_password';
CREATE SCHEMA agent_memory AUTHORIZATION agent_memory;
ALTER ROLE agent_memory IN DATABASE agent_memory SET search_path TO agent_memory, public;
COMMIT;
SQL
