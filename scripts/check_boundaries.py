"""Check static imports without importing application modules."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYERS = {"domain", "application", "adapters"}


def violations(path: str, source: str) -> list[str]:
    parts = Path(path).parts
    layer = next((p for p in parts if p in LAYERS), None)
    errors = []
    for node in ast.walk(ast.parse(source)):
        modules: list[str] = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                errors.append("Use absolute imports so boundaries remain statically visible")
            modules = [node.module or ""]
        for module in modules:
            names = module.split(".")
            if "packages" in parts and module.startswith("passish_api"):
                errors.append("Independent clients cannot import core")
            if layer == "domain" and names[0] in {
                "fastapi",
                "pydantic",
                "sqlalchemy",
                "httpx",
                "kubernetes",
                "dbos",
                "dapr",
                "uvicorn",
                "psycopg",
                "alembic",
                "mcp",
            }:
                errors.append("Domain cannot import infrastructure or frameworks")
            if layer in {"domain", "application"} and ("adapters" in names or "main" in names):
                errors.append("Inner layers cannot import adapters or composition root")
            if layer == "domain" and "application" in names:
                errors.append("Domain cannot import application layer")
            if layer == "application" and names[0] in {
                "psycopg",
                "alembic",
                "mcp",
                "fastapi",
                "sqlalchemy",
                "httpx",
                "kubernetes",
                "dbos",
                "dapr",
                "uvicorn",
            }:
                errors.append("Application must use ports rather than infrastructure")
            if "contexts" in parts and "contexts" in names:
                own = parts[parts.index("contexts") + 1]
                target = names[names.index("contexts") + 1]
                if own != target and "contracts" not in names:
                    errors.append("Cross-context access must use published contracts")
    return errors


def main() -> None:
    errors = []
    for directory in [ROOT / "apps/api/src", ROOT / "packages/python-client/src"]:
        for path in directory.rglob("*.py"):
            errors.extend(
                f"{path.relative_to(ROOT)}: {e}" for e in violations(str(path), path.read_text())
            )
    # TS clients must not import web or core internals, including relative imports.
    import re

    for path in (ROOT / "packages/ts-client/src").rglob("*.ts"):
        for module in re.findall(r'from\s+["\']([^"\']+)', path.read_text()):
            if "apps/" in module or "passish_api" in module:
                errors.append(f"{path.relative_to(ROOT)}: client imports core")
    if errors:
        raise SystemExit("\n".join(errors))
    print("Dependency boundaries passed")


if __name__ == "__main__":
    main()
