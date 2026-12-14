"""Guard CI cost, check identity and publication boundaries."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def workflow(name):
    # BaseLoader preserves GitHub's `on` key instead of treating it as YAML 1.1 true.
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


def test_ci_runs_once_per_pr_and_keeps_check_names():
    ci = workflow("ci.yml")
    assert set(ci["on"]) == {"pull_request"}
    assert ci["concurrency"]["cancel-in-progress"] == "true"
    assert "github.event.pull_request.number" in ci["concurrency"]["group"]
    assert "github.workflow" in ci["concurrency"]["group"]
    assert {job["name"] for job in ci["jobs"].values()} == {
        "Foundation checks",
        "Helm baseline",
        "Human authorship policy",
    }
    authorship = ci["jobs"]["authorship"]
    assert any(
        step.get("run") == "python scripts/check_authorship.py" for step in authorship["steps"]
    )


def test_pages_stays_manual_and_scopes_publish_permissions():
    pages = workflow("pages.yml")
    assert set(pages["on"]) == {"workflow_dispatch"}
    assert pages["jobs"]["build"]["if"] == "github.ref == 'refs/heads/main'"
    assert pages["permissions"] == {"contents": "read"}
    publish = pages["jobs"]["publish"]
    assert publish["needs"] == "build"
    assert publish["environment"]["name"] == "github-pages"
    assert publish["permissions"] == {"pages": "write", "id-token": "write"}


def test_all_actions_use_stable_release_tags():
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        config = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        for job in config["jobs"].values():
            assert job["runs-on"] == "ubuntu-26.04"
            for step in job["steps"]:
                if "uses" in step:
                    assert re.fullmatch(r"[\w-]+/[\w-]+@v\d+\.\d+\.\d+", step["uses"])
