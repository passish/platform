# Worker and target image for the isolated V002 Dapr prototype (staged online, run offline).
FROM docker.io/library/python:3.15.3-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
COPY images/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --no-deps --require-hashes --disable-pip-version-check \
      -r /tmp/requirements.lock && rm /tmp/requirements.lock
COPY src /app/src
COPY target /app/target
ENV PYTHONPATH=/app/src:/app/target PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
WORKDIR /app
