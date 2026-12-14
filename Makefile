.PHONY: bootstrap check test docs api web infra-check audit
bootstrap:
	uv sync --frozen --all-packages
	bun install --frozen-lockfile
	git config core.hooksPath .githooks
check:
	uv run --frozen ruff check .
	uv run --frozen ruff format --check .
	uv run --frozen ty check
	uv run --frozen python scripts/check_boundaries.py
	uv run --frozen python scripts/check_docs.py
	uv run --frozen python -m pytest
	bun run check
	bun run test
	bun run build
	uv run --frozen zensical build --strict
	uv run --frozen python scripts/check_site.py
test:
	uv run --frozen python -m pytest
	bun run test
docs:
	uv run --frozen zensical serve
api:
	uv run --frozen uvicorn passish_api.main:app --reload --host 127.0.0.1
web:
	bun run dev:web
infra-check:
	helm lint deploy/helm/passish --strict
	helm template passish deploy/helm/passish > /dev/null
	uv run --frozen python scripts/check_helm.py
audit:
	bun audit --audit-level=high
	uv export --frozen --all-packages --no-dev --no-emit-workspace --format requirements-txt | uv run --frozen pip-audit --disable-pip -r /dev/stdin
