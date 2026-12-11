# The slim variant: core and the standard operators only, without the bundled provider libraries.
FROM apache/airflow:slim-3.4.0-python3.12@sha256:2d3e42b9de0eca948b9a869817068fedcb8a8eac9827b1e6215de3329d59335f
# The pipeline and dbt live in their own virtualenv so they cannot conflict with Airflow.
USER root
# Debian security fixes released after the pinned image was built (see docs/security.md).
RUN apt-get update && apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*
COPY requirements/runtime.txt /tmp/runtime.txt
RUN /usr/python/bin/python3 -m venv /opt/dff-venv \
    && /opt/dff-venv/bin/pip install --no-cache-dir --require-hashes -r /tmp/runtime.txt \
    && mkdir -p /data && chown 50000:0 /data
COPY src /opt/dff/src
COPY migrations /opt/dff/migrations
COPY warehouse /opt/dff/warehouse
COPY orchestration/dags /opt/airflow/dags
COPY --chmod=0755 docker/airflow/entrypoint.sh /opt/dff/entrypoint.sh
USER 50000
COPY docker/airflow/requirements.txt /tmp/airflow-drivers.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/airflow-drivers.txt
ENTRYPOINT ["/usr/bin/dumb-init", "--", "/opt/dff/entrypoint.sh"]
