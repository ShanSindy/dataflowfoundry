FROM apache/airflow:3.4.0-python3.12@sha256:818f94affc5bd7ce0be0cc04f2ace09aa8382e65190a73a08881229ff32700cb
# The pipeline and dbt live in their own virtualenv so they cannot conflict with Airflow.
USER root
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
ENTRYPOINT ["/usr/bin/dumb-init", "--", "/opt/dff/entrypoint.sh"]
