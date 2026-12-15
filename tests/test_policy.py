import copy
import json
from pathlib import Path

import pytest

from scripts.check_authorship import check
from scripts.check_boundaries import violations
from scripts.check_docs import validate_guides, validate_registry, validate_traceability
from scripts.check_site import validate_site

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "path,source",
    [
        ("apps/api/src/passish_api/domain/model.py", "import fastapi"),
        ("apps/api/src/passish_api/domain/model.py", "import psycopg"),
        ("apps/api/src/passish_api/application/query.py", "import psycopg"),
        ("apps/api/src/passish_api/application/query.py", "from mcp.server import Server"),
        ("apps/api/src/passish_api/application/query.py", "from alembic import command"),
        ("apps/api/src/passish_api/application/runtime.py", "from dapr.ext import workflow"),
        ("apps/api/src/passish_api/domain/assignment.py", "import dapr.ext.workflow"),
        ("apps/api/src/passish_api/domain/model.py", "from passish_api.application import health"),
        ("apps/api/src/passish_api/application/query.py", "from passish_api.adapters import http"),
        ("packages/python-client/src/passish_client/a.py", "import passish_api.main"),
        (
            "apps/api/src/passish_api/contexts/a/domain/a.py",
            "from passish_api.contexts.b.domain import b",
        ),
        ("apps/api/src/passish_api/application/query.py", "from ..adapters import http"),
    ],
)
def test_boundary_checker_rejects_forbidden_dependencies(path, source):
    assert violations(path, source)


def test_domain_standard_library_is_allowed():
    assert not violations("core/domain/model.py", "from dataclasses import dataclass")


@pytest.mark.parametrize(
    "text",
    [
        "Generated with Claude",
        "Co-authored-by: helper[bot] <bot@example.invalid>",
        "Created by AI",
        "Written by Codex",
    ],
)
def test_ai_attribution_rejected(text):
    with pytest.raises(ValueError):
        check(text)


def test_real_human_credit_allowed():
    check("Fix health contract\n\nCo-authored-by: Example Contributor <person@example.invalid>")


@pytest.mark.parametrize("mutation", ["duplicate", "dangling", "false_validation"])
def test_registry_rejects_traceability_corruption(mutation):
    data = copy.deepcopy(json.loads((ROOT / "docs/registry.json").read_text()))
    schema = json.loads((ROOT / "docs/registry.schema.json").read_text())
    if mutation == "duplicate":
        data["opportunities"][1]["id"] = "O001"
    elif mutation == "dangling":
        data["opportunities"][0]["contexts"] = ["BC99"]
    else:
        data["opportunities"][0]["validation_state"] = "validated"
    with pytest.raises(AssertionError):
        validate_registry(data, schema)


@pytest.mark.parametrize(
    "mutation", ["requirement", "context", "phase", "decision", "index", "metadata", "adr_id"]
)
def test_documentation_rejects_traceability_drift(mutation):
    data = copy.deepcopy(json.loads((ROOT / "docs/registry.json").read_text()))
    documents = {
        str(path.relative_to(ROOT / "docs")): path.read_text()
        for path in (ROOT / "docs").rglob("*.md")
    }
    if mutation == "requirement":
        data["opportunities"][0]["requirement"] = "REQ-9999"
    elif mutation == "context":
        data["opportunities"][0]["contexts"] = ["BC18"]
    elif mutation == "phase":
        data["opportunities"][0]["phases"] = ["P10"]
    elif mutation == "decision":
        data["decisions"][0]["record"] = "adr/0004-reconciled.md"
    elif mutation == "index":
        documents["adr/index.md"] = "No records"
    elif mutation == "metadata":
        documents["adr/0003-reconciled.md"] = documents["adr/0003-reconciled.md"].replace(
            "## Metadata", "## Unstructured notes"
        )
    else:
        documents["adr/0004-reconciled.md"] = documents["adr/0003-reconciled.md"]
    with pytest.raises(AssertionError):
        validate_traceability(data, documents)


def test_root_guide_parity_drift_is_rejected():
    with pytest.raises(AssertionError, match="parity drift"):
        validate_guides(b"same policy", b"different policy")


@pytest.mark.parametrize("link", ["missing/", "#missing", "/escaped/"])
def test_built_site_rejects_broken_links_and_base_escape(tmp_path, link):
    (tmp_path / "index.html").write_text(f'<h1 id="present">Page</h1><a href="{link}">Link</a>')
    with pytest.raises(AssertionError):
        validate_site(tmp_path)
