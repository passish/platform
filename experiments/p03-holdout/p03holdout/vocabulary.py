"""Evaluator side: the reviewed synthetic names of each staged case, for the relay.

    python -I vocabulary.py RUN_DIR

Runs as its own process after staging. For every staged fixture it writes
``RUN_DIR/relay/vocabulary/fx-*.json`` holding only the slugs of the item and slot names
the case's pages can display (``{"names": [...]}``): no price, stock, fault, category,
expectation, case key or revision. The host forwards the file path to the relay by the
opaque fixture reference and never opens it; the relay forwards a name only when it is in
that list.
"""

import json
import os
import re
import sys
from pathlib import Path


def slug(name: str) -> str:
    """The #85 adapter's ID rule (``adapter.slug``): lower case, non-alphanumerics to '-'."""
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64]
    return value if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value) else ""


def names(fixture: dict[str, object]) -> list[str]:
    data = fixture["case"]["fixture"]  # type: ignore[index]
    found: list[str] = []
    for group in ("items", "ambiguous_items"):
        found += [str(v["name"]) for v in dict(data.get(group, {})).values()]  # type: ignore[union-attr]
    for group in ("slots", "ambiguous_slots"):
        found += [str(s) for s in data.get(group, [])]  # type: ignore[union-attr]
    return sorted({s for s in (slug(n) for n in found) if s})


def main(argv: list[str]) -> int:
    run_dir = Path(argv[1])
    out = run_dir / "relay" / "vocabulary"
    out.mkdir(parents=True, exist_ok=False)
    os.chmod(out.parent, 0o700)
    os.chmod(out, 0o700)
    for path in sorted((run_dir / "evaluator" / "fixtures").glob("fx-*.json")):
        fixture = json.loads(path.read_text())
        (out / path.name).write_text(json.dumps({"names": names(fixture)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
