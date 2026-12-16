"""Composition root: read one replay file, run it, print canonical JSON lines."""

import sys
from collections.abc import Sequence

from .contract import MAX_INPUT_BYTES, ContractError, encode, parse
from .proposer import ScriptedProposer
from .replay import ReplayTarget
from .run import run

USAGE = "usage: run_replay.py [--repeat N] CASE_FILE\n"


def process(data: bytes) -> tuple[int, str]:
    try:
        replay = parse(data)
    except ContractError as error:
        return 2, error.encode()
    events = run(
        replay.task, ScriptedProposer(), ReplayTarget(replay.observations), replay.header.attempt
    )
    return 0, encode(replay.header, events)


def main(argv: Sequence[str]) -> int:
    repeat, args = 1, list(argv)
    count = args[1] if len(args) == 3 else ""
    if args[:1] == ["--repeat"] and count.isascii() and count.isdigit() and int(count) > 0:
        repeat, args = int(args[1]), args[2:]
    if len(args) != 1:
        sys.stderr.write(USAGE)
        return 64
    try:
        with open(args[0], "rb") as handle:
            # Read at most one byte past the limit so an oversized input is never fully loaded.
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        sys.stderr.write(f"cannot read case file: {error.strerror}\n")
        return 66
    # Warm mode repeats parse, validation, run and encoding on the same bytes in-process.
    code, output = process(data)
    for _ in range(repeat - 1):
        code, output = process(data)
    sys.stdout.write(output)
    return code
