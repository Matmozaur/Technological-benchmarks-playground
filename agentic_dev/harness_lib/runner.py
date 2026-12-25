"""Command line entry point of the acceptance runner.

    python3 -m harness_lib.runner --subject DIR --tests DIR --out DIR [-k PATTERN] [--tag TAG]
    python3 -m harness_lib.runner --tests DIR --list      # self-check: discover, print, don't run

Exit codes: 0 = acceptance.json written (test outcomes live only in the JSON);
1 = ``--list`` found import errors or no tests; 2 = usage error; 3 = could not
write acceptance.json; 130 = interrupted (SIGINT/SIGTERM; the JSON is still written).
"""
from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path

# The implementation lives in harness_lib.testing so that running this module as
# __main__ shares the registry the test modules register into.
from harness_lib.testing import (  # noqa: F401  (re-exported for `from harness_lib.runner import ...`)
    Context, SkipTest, TestCase, discover, registry, run_tests, skip, test,
)


def _on_term(signum, frame):  # SIGTERM from the orchestrator's timeout → write results, exit
    raise KeyboardInterrupt(f"signal {signum}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m harness_lib.runner", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--subject", help="delivered workspace to test (already built)")
    ap.add_argument("--tests", required=True, help="directory with test modules (*.py)")
    ap.add_argument("--out", help="output directory for acceptance.json / acceptance.log")
    ap.add_argument("--list", action="store_true", help="discover and print the tests without running them")
    ap.add_argument("-k", dest="pattern", help="only run tests whose id matches this fnmatch pattern / substring")
    ap.add_argument("--tag", action="append", dest="tags", help="only run tests with this tag (repeatable)")
    ap.add_argument("--kind", choices=["cli", "http"], help="kind to assume when delivery.json lacks one")
    args = ap.parse_args(argv)

    if args.list:
        tests, errors = discover(args.tests)
        for t in tests:
            dup = f"  DUPLICATE of {t.duplicate_of}" if t.duplicate_of else ""
            print(f"{t.id:<48} req={','.join(t.requirements) or '-':<14} tags={','.join(t.tags) or '-'} "
                  f"timeout={t.timeout:g}s  [{Path(t.file).name}]{dup}")
        for e in errors:
            print(f"IMPORT ERROR {e['id']}:\n{e['message']}", file=sys.stderr)
        reqs = sorted({r for t in tests for r in t.requirements})
        print(f"\n{len(tests)} test(s) in {len({t.module for t in tests})} module(s); "
              f"requirements covered: {', '.join(reqs) or 'none'}")
        dups = [t for t in tests if t.duplicate_of]
        if errors or not tests or dups:
            print(f"self-check FAILED: {len(errors)} import error(s), {len(dups)} duplicate id(s)"
                  + ("" if tests else ", no tests"), file=sys.stderr)
            return 1
        return 0

    if not args.subject or not args.out:
        ap.error("--subject and --out are required unless --list is given")
    try:
        signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, OSError):
        pass
    try:
        res = run_tests(args.out, args.tests, args.subject, pattern=args.pattern, tags=args.tags, kind=args.kind)
    except KeyboardInterrupt:
        print("harness_lib.runner: interrupted; partial acceptance.json written", file=sys.stderr)
        return 130
    out = Path(args.out) / "acceptance.json"
    print(f"acceptance: {res['passed']}/{res['total']} passed, {res['failed']} failed, "
          f"{res['errored']} errored, {res['skipped']} skipped ({res['duration_s']}s) -> {out}")
    return 0 if out.is_file() else 3


if __name__ == "__main__":
    sys.exit(main())
