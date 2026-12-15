"""Emit reproducible observations without reading evaluator answer keys."""

import argparse
import json

from evaluation.reference import run_case

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("case", choices=["shop-a", "shop-b", "booking-a", "booking-b"])
args = parser.parse_args()
print(json.dumps(run_case(args.case), sort_keys=True, indent=2))
