# Compatibility probe only: the locked app image with the Dapr Python SDK swapped for
# 1.19.1 (published 2026-12-14, inside the 7-day cooldown). Not used for the baseline.
FROM localhost/v002dapr-app:dev
USER 0
RUN printf 'dapr==1.19.1 --hash=sha256:2e788b63c05d7b06d5a3d74a66fcdba0ea28500160276900724d1325330d7fc4\n' > /tmp/r.txt \
    && pip install --no-cache-dir --no-deps --require-hashes --disable-pip-version-check -r /tmp/r.txt \
    && rm /tmp/r.txt && python -c "import importlib.metadata as m; print(m.version('dapr'))"
USER 65532:65532
