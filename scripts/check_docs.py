"""Validate discovery metadata, links, instruction parity and public-content patterns."""

import json
import re
import subprocess
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]


def validate_registry(data: dict, schema: dict) -> None:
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


def main() -> None:
    data = json.loads((ROOT / "docs/registry.json").read_text())
    schema = json.loads((ROOT / "docs/registry.schema.json").read_text())
    validate_registry(data, schema)
    assert (ROOT / "AGENTS.md").read_bytes() == (ROOT / "CLAUDE.md").read_bytes()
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
        text = path.read_text()
        assert not private.search(text), f"Potential private content in {filename}"
        if path.suffix == ".md":
            for link in re.findall(r"\]\(([^ )]+)\)", text):
                if ":" in link or link.startswith("#"):
                    continue
                assert (path.parent / link.split("#")[0]).exists(), (
                    f"Broken link: {filename}: {link}"
                )
    print("Metadata, document links, public-content patterns and instruction parity passed")


if __name__ == "__main__":
    main()
