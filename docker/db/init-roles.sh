#!/bin/sh
# Runs once, on an empty data directory. Creates one role per responsibility.
set -eu
secret() { cat "/run/secrets/$1"; }
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v migrator_pw="$(secret db_migrator_password)" \
  -v ingest_pw="$(secret db_ingest_password)" \
  -v transform_pw="$(secret db_transform_password)" \
  -v bi_pw="$(secret db_bi_password)" \
  -v airflow_pw="$(secret db_airflow_password)" \
  -v superset_pw="$(secret db_superset_password)" <<'SQL'
CREATE ROLE dff_migrator LOGIN PASSWORD :'migrator_pw';
CREATE ROLE dff_ingest LOGIN PASSWORD :'ingest_pw';
CREATE ROLE dff_transform LOGIN PASSWORD :'transform_pw';
CREATE ROLE dff_bi LOGIN PASSWORD :'bi_pw';

REVOKE ALL ON DATABASE dff FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE dff TO dff_migrator, dff_ingest, dff_transform, dff_bi;
GRANT TEMPORARY ON DATABASE dff TO dff_ingest, dff_transform;

CREATE SCHEMA ops AUTHORIZATION dff_migrator;
CREATE SCHEMA staging AUTHORIZATION dff_migrator;
CREATE SCHEMA warehouse AUTHORIZATION dff_transform;
CREATE SCHEMA marts AUTHORIZATION dff_transform;

GRANT USAGE ON SCHEMA ops, staging TO dff_ingest, dff_transform;
GRANT USAGE ON SCHEMA marts TO dff_bi;
ALTER DEFAULT PRIVILEGES FOR ROLE dff_transform IN SCHEMA marts GRANT SELECT ON TABLES TO dff_bi;
ALTER ROLE dff_bi SET default_transaction_read_only = on;
ALTER ROLE dff_bi SET statement_timeout = '60s';
-- Typed queries reach the database through this login, so bound what one can consume.
ALTER ROLE dff_bi CONNECTION LIMIT 20;
ALTER ROLE dff_bi SET temp_file_limit = '1GB';

-- No application login needs the maintenance database.
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;

-- The orchestration and BI tools keep their own state in separate databases.
CREATE ROLE airflow LOGIN PASSWORD :'airflow_pw';
CREATE DATABASE airflow OWNER airflow;
REVOKE ALL ON DATABASE airflow FROM PUBLIC;
CREATE ROLE superset LOGIN PASSWORD :'superset_pw';
CREATE DATABASE superset OWNER superset;
REVOKE ALL ON DATABASE superset FROM PUBLIC;
SQL
