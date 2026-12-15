"""Enforce repository authorship policy for PR text and commit messages."""

import json
import os
import re
import subprocess
from pathlib import Path

FORBIDDEN = re.compile(
    r"co-authored-by:.*(?:\bbot\b|\[bot\]|claude|codex|openai|anthropic|copilot)|"
    r"(?:generated|written|authored|created|powered|assisted)\s+(?:by|with)\s+"
    r"(?:ai\b|claude\b|codex\b|chatgpt\b|copilot\b)|"
    r"\b(?:claude|codex|chatgpt|copilot)\s+(?:co-?author|credit|attribution)",
    re.IGNORECASE,
)


def check(text: str) -> None:
    if FORBIDDEN.search(text):
        raise ValueError("Remove AI attribution, bot bylines or generated credits")


def main() -> None:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if bool(event_path):
        event = json.loads(Path(event_path).read_text())
        pr = event.get("pull_request", {})
        check(pr.get("title", "") + "\n" + (pr.get("body") or ""))
    base = os.environ.get("BASE_SHA")
    head = os.environ.get("HEAD_SHA", "HEAD")
    args = ["git", "log", "--format=%B", f"{base}..{head}" if bool(base) else head]
    check(subprocess.check_output(args).decode())
    authors = subprocess.check_output(
        ["git", "log", "--format=%an <%ae>", f"{base}..{head}" if bool(base) else head]
    ).decode()
    if re.search(r"\[bot\]|\b(?:claude|codex|copilot|chatgpt)\b", authors, re.IGNORECASE):
        raise ValueError("Preserve real human authorship; bot bylines are prohibited")
    print("Human authorship policy passed")


if __name__ == "__main__":
    main()
