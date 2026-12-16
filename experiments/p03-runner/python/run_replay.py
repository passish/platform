"""Entry point. Run with `python -E -s run_replay.py [--repeat N] CASE_FILE`."""

import sys

from p03_runner.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
