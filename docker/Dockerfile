FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src
# Debian security fixes released after the pinned image was built (see docs/security.md).
RUN apt-get update && apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*
# Same user id as the Airflow image, so both can share the data volume.
RUN useradd --uid 50000 --gid 0 --create-home dff
WORKDIR /app
COPY requirements/runtime.txt /tmp/runtime.txt
RUN pip install --require-hashes -r /tmp/runtime.txt

FROM base AS dev
COPY requirements/dev.txt /tmp/dev.txt
RUN pip install --require-hashes -r /tmp/dev.txt
USER dff

FROM base AS runtime
COPY src ./src
COPY migrations ./migrations
COPY warehouse ./warehouse
RUN mkdir -p /data && chown 50000:0 /data
USER dff
ENTRYPOINT ["python", "-m", "dataflowfoundry"]
