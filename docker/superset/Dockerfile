FROM apache/superset:6.1.0@sha256:16b50bbef6648912a79e3293d418fefa743ce555d36c5af6b85d859119ed7f88
USER root
# Debian security fixes released after the pinned image was built (see docs/security.md).
RUN apt-get update && apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*
COPY bi/requirements.txt /tmp/requirements.txt
# Afterwards remove what only installing needs: uv, and the system Python's packaging tools, which
# the application's virtualenv does not see.
RUN uv pip install --no-cache --python /app/.venv/bin/python --require-hashes -r /tmp/requirements.txt \
    && uv pip check --python /app/.venv/bin/python \
    && cd /usr/local/lib/python3.10/site-packages \
    && rm -rf uv* pip pip-* setuptools setuptools-* pkg_resources _distutils_hack distutils-precedence.pth wheel wheel-* \
    && rm -rf /usr/local/bin/uv /usr/local/bin/uvx /usr/local/bin/pip* /usr/local/bin/wheel
COPY bi/superset_config.py bi/dashboards.py bi/provision.py /app/dff/
ENV SUPERSET_CONFIG_PATH=/app/dff/superset_config.py PYTHONPATH=/app/pythonpath:/app/dff \
    SCARF_ANALYTICS=false
USER superset
