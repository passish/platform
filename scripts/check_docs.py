"""Validate discovery metadata, links, instruction parity and public-content patterns."""

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import jsonschema
from markdown import markdown

ROOT = Path(__file__).resolve().parents[1]


def validate_registry(data: dict[str, Any], schema: dict[str, Any]) -> None:
    jsonschema.validate(data, schema)
    counts = {
        "contexts": ("BC", 18, 2),
        "opportunities": ("O", 170, 3),
        "decisions": ("D", 115, 3),
        "validations": ("V", 8, 3),
    }
    for key, (prefix, count, width) in counts.items():
        ids = [r["id"] for r in data[key]]
        assert len(ids) == count and set(ids) == {
            f"{prefix}{i:0{width}}" for i in range(1, count + 1)
        }, f"{key}: missing or duplicate IDs"
    assert [p["id"] for p in data["phases"]] == [f"P{i:02}" for i in range(11)]
    targets = {key: {r["id"] for r in data[key]} for key in [*counts, "phases"]}
    for collection in data.values():
        if not isinstance(collection, list):
            continue
        for record in collection:
            for key, ids in targets.items():
                if key in record:
                    assert set(record[key]) <= ids, f"Dangling {key} in {record['id']}"
            if record.get("validation_state") == "validated":
                assert record.get("evidence"), f"Validated record lacks evidence: {record['id']}"


@lru_cache(maxsize=256)
def anchors(source: str) -> set[str]:
    html = markdown(source, extensions=["toc", "tables", "fenced_code"])
    return set(re.findall(r'\bid=["\x27]([^"\x27]+)', html))


def validate_guides(agents: bytes, claude: bytes) -> None:
    assert agents == claude, "Root agent guide parity drift"


def validate_traceability(data: dict[str, Any], documents: dict[str, str]) -> None:
    index = documents["adr/index.md"]
    identities: set[str] = set()
    for path, source in documents.items():
        if not re.match(r"adr/\d{4}-", path):
            continue
        match = re.match(r"# ADR (\d{4}):", source)
        assert match, f"Missing ADR identity: {path}"
        identity = match[1]
        assert identity not in identities, f"Duplicate ADR identity: {identity}"
        identities.add(identity)
        assert Path(path).name in index, f"Unindexed ADR: {path}"
        if int(identity) > 2:
            for heading in ["## Metadata", "Validation", "Implementation"]:
                assert heading in source, f"ADR metadata missing: {path}: {heading}"
    for decision in data["decisions"]:
        source = documents[decision["record"]]
        assert f"| {decision['id']} |" in source, f"Decision record drift: {decision['id']}"
    trace = documents["traceability.md"]
    for n, opportunity in enumerate(data["opportunities"], 1):
        assert opportunity["requirement"] == f"REQ-{n:04}", "Requirement identity drift"
        path, anchor = opportunity["specification"].split("#")
        source = documents[path]
        assert anchor in anchors(source), f"Missing opportunity anchor: {opportunity['id']}"
        assert opportunity["requirement"] in source, "Missing requirement specification"
        assert opportunity["requirement"] in trace, "Missing reciprocal requirement"
        # Match the individual requirement, not an unrelated context elsewhere on the page.
        section = source.split(f"## {opportunity['id']} —", 1)[1].split("\n<a id=", 1)[0]
        for context in opportunity["contexts"]:
            assert f"[{context}]" in section, f"Context traceability drift: {opportunity['id']}"
        for identity in opportunity["phases"] + opportunity["decisions"]:
            assert identity in section, (
                f"Requirement traceability drift: {opportunity['id']}: {identity}"
            )
        for record in opportunity["adrs"]:
            assert Path(record).name in index and record in documents, "Missing ADR target"
        assert opportunity["issues"], "Missing actionable grouped tracking link"
        for issue in opportunity["issues"]:
            assert issue in trace, "Missing reciprocal issue link"


def main() -> None:
    data = json.loads((ROOT / "docs/registry.json").read_text())
    schema = json.loads((ROOT / "docs/registry.schema.json").read_text())
    validate_registry(data, schema)
    documents = {
        str(path.relative_to(ROOT / "docs")): path.read_text()
        for path in (ROOT / "docs").rglob("*.md")
    }
    validate_traceability(data, documents)
    validate_guides((ROOT / "AGENTS.md").read_bytes(), (ROOT / "CLAUDE.md").read_bytes())
    files = (
        subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
        )
        .decode()
        .split("\0")
    )
    private = re.compile(
        r"/Users/|/home/[a-z][a-z0-9_-]+/|orca_session_id:|task_[a-f0-9]{8}|"
        r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|"
        r"gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{24,}"
    )
    for filename in filter(None, files):
        path = ROOT / filename
        if not path.is_file() or filename == "scripts/check_docs.py":
            continue
        # Retain ASCII privacy scanning for binary evidence; review images visually too.
        text = path.read_bytes().decode("utf-8", errors="replace")
        assert not private.search(text), f"Potential private content in {filename}"
        if path.suffix == ".md":
            for link in re.findall(r"\]\(([^ )]+)\)", text):
                if ":" in link:
                    continue
                target, _, anchor = unquote(link).partition("#")
                destination = path.parent / target if target else path
                assert destination.exists(), f"Broken link: {filename}: {link}"
                if anchor and destination.suffix == ".md":
                    assert anchor in anchors(destination.read_text()), (
                        f"Broken anchor: {filename}: {link}"
                    )
    print("Metadata, document links, public-content patterns and instruction parity passed")


if __name__ == "__main__":
    main()
