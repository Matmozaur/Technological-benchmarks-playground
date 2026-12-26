#!/usr/bin/env python3
"""Validate a QA scorecard.json with the same rules the benchmark helper uses.

usage: validate_scorecard.py <scorecard.json> --tech <technology id>     exit 0 = valid
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "agentic_dev"))
sys.dont_write_bytecode = True

from agentic_bench.scorecard import validate  # noqa: E402
from agentic_bench.scoring import load_rubric  # noqa: E402


def main() -> int:
    args = sys.argv[1:]
    if not args or "--tech" not in args:
        print(__doc__)
        return 2
    tech = args[args.index("--tech") + 1]
    try:
        card = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"INVALID: cannot read {args[0]}: {e}")
        return 1
    errors = validate(card, tech, load_rubric(path=REPO / "agentic_dev" / "rubric" / "rubric.toml"))
    for e in errors:
        print(f"INVALID: {e}")
    print("Scorecard valid." if not errors else f"{len(errors)} problem(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
