#!/usr/bin/env python3
"""Check the agentic_bench delivery contract in a workspace.

Usage:  python3 check_delivery.py [WORKSPACE] [--json]

Prints every problem (contract not met) and warning (worth fixing), exits 1 if
there is at least one problem, 0 otherwise. The rules live in
agentic_dev/agentic_bench/delivery_rules.py and are shared with the builder's stop gate and the
workflow helpers, so this
script reports exactly what the hook would block on.
"""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[4]   # scripts -> skill -> skills -> .claude -> repo
sys.path.insert(0, str(REPO / "agentic_dev" / "agentic_bench"))

import delivery_rules  # noqa: E402


def main(argv) -> int:
    args = [a for a in argv if not a.startswith("--")]
    as_json = "--json" in argv
    if "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0
    workspace = Path(args[0] if args else ".").resolve()
    result = delivery_rules.check_workspace(workspace)
    if as_json:
        print(json.dumps(dict(result.to_json(), workspace=str(workspace)), indent=2))
    else:
        print("workspace: %s" % workspace)
        print(delivery_rules.format_result(result))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
