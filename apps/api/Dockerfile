FROM ghcr.io/astral-sh/uv:0.13.15 AS uv
FROM python:3.15.3-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /workspace
COPY pyproject.toml uv.lock ./
COPY apps/api/ apps/api/
COPY packages/python-client/ packages/python-client/
RUN uv sync --frozen --all-packages --no-dev --no-editable --no-install-project --compile-bytecode

FROM python:3.15.3-slim-trixie
RUN groupadd --gid 10001 passish && useradd --uid 10001 --gid passish --no-create-home passish
WORKDIR /app
COPY --from=build /workspace/.venv /workspace/.venv
ENV PATH="/workspace/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "passish_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
