"""Check generated documentation links and anchors without network access."""

from html.parser import HTMLParser
from pathlib import Path
from typing import override
from urllib.parse import unquote, urljoin, urlsplit


class References(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        identity = values.get("id")
        if identity is not None:
            self.ids.add(identity)
        for field in ["href", "src"]:
            value = values.get(field)
            if value is not None:
                self.links.append(value)


def validate_site(site: Path) -> int:
    pages: dict[Path, References] = {}
    for path in site.rglob("*.html"):
        refs = References()
        refs.feed(path.read_text())
        pages[path.resolve()] = refs
    count = 0
    for path, refs in pages.items():
        relative = path.relative_to(site.resolve()).as_posix()
        for link in refs.links:
            parsed = urlsplit(urljoin("https://preview.invalid/platform/" + relative, link))
            if parsed.netloc not in {"preview.invalid", "passish.github.io"}:
                continue
            if parsed.scheme not in {"http", "https"}:
                continue
            assert parsed.path.startswith("/platform/"), f"Subpath escaped: {relative}: {link}"
            target = site / unquote(parsed.path.removeprefix("/platform/"))
            if target.is_dir():
                target /= "index.html"
            assert target.is_file(), f"Missing built target: {relative}: {link}"
            if parsed.fragment and target.suffix == ".html":
                assert unquote(parsed.fragment) in pages[target.resolve()].ids, (
                    f"Missing built anchor: {relative}: {link}"
                )
            count += 1
    return count


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    site = root / "site"
    count = validate_site(site)
    for name in ["registry.json", "registry.schema.json"]:
        assert (site / name).read_bytes() == (root / "docs" / name).read_bytes()
    diagrams = (site / "diagrams/index.html").read_text()
    assert diagrams.count('class="mermaid"') == 8, "Missing Mermaid fences"
    assert "mermaid@12.4.1/" in diagrams, "Mermaid release is not pinned"
    print(
        f"Validated {count} built local links/anchors, registry downloads and Mermaid configuration"
    )


if __name__ == "__main__":
    main()
