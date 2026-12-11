#!/bin/bash
# Build Airflow's secret settings from mounted files so they are not in the Compose file or image.
set -euo pipefail
AIRFLOW__DATABASE__SQL_ALCHEMY_CONN="postgresql+psycopg2://airflow:$(cat /run/secrets/db_airflow_password)@db:5432/airflow"
AIRFLOW__API_AUTH__JWT_SECRET="$(cat /run/secrets/airflow_jwt_secret)"
AIRFLOW__CORE__FERNET_KEY="$(cat /run/secrets/airflow_fernet_key)"
export AIRFLOW__DATABASE__SQL_ALCHEMY_CONN AIRFLOW__API_AUTH__JWT_SECRET AIRFLOW__CORE__FERNET_KEY
if [ -r /run/secrets/airflow_admin_password ]; then
  umask 077
  python -c 'import json, pathlib
password = pathlib.Path("/run/secrets/airflow_admin_password").read_text().strip()
pathlib.Path("/tmp/passwords.json").write_text(json.dumps({"admin": password}))'
fi
exec /entrypoint "$@"
