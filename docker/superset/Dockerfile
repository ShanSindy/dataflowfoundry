FROM apache/superset:6.1.0@sha256:16b50bbef6648912a79e3293d418fefa743ce555d36c5af6b85d859119ed7f88
USER root
COPY bi/requirements.txt /tmp/requirements.txt
RUN uv pip install --python /app/.venv/bin/python --require-hashes -r /tmp/requirements.txt
COPY bi/superset_config.py bi/dashboards.py bi/provision.py /app/dff/
ENV SUPERSET_CONFIG_PATH=/app/dff/superset_config.py PYTHONPATH=/app/pythonpath:/app/dff \
    SCARF_ANALYTICS=false
USER superset
