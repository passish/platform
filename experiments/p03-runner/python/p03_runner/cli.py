"""Composition root: read one replay file, run it, print canonical JSON lines."""

import sys
from collections.abc import Sequence

from .contract import ContractError, encode, parse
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
    if len(args) == 3 and args[0] == "--repeat" and args[1].isdigit() and int(args[1]) > 0:
        repeat, args = int(args[1]), args[2:]
    if len(args) != 1:
        sys.stderr.write(USAGE)
        return 64
    with open(args[0], "rb") as handle:
        data = handle.read()
    # Warm mode repeats parse, validation, run and encoding on the same bytes in-process.
    code, output = process(data)
    for _ in range(repeat - 1):
        code, output = process(data)
    sys.stdout.write(output)
    return code
