"""`python3 -m agentic_bench <command>`: the deterministic helper behind /bench-run and
/bench-qa. It never calls a model; every command prints one JSON object.

  init          create a run: frozen spec, one workspace + brief per technology
  record-build  after a builder finished: delivery check and usage -> build.json
  qa-prepare    clean rebuild + shared harness for every build, evaluator briefs
  qa-harness    specs with an open interface: shared suites through the evaluators' adapters
  qa-record     after an evaluator finished: validate and store its scorecard
  remeasure     tokens, cost and lines of code of recorded builds again (free)
  finalize      results.json, report.md, report.html and charts (free; rerun any time)
  spread        median and range over repeated runs of the same spec and models (free)
  status | list | doctor
"""
from __future__ import annotations

import argparse
import json
import sys

from . import spread, workflow
from .config import load_config


def _usage(p: argparse.ArgumentParser, model: bool = False) -> None:
    p.add_argument("--status", default="completed", choices=workflow.AGENT_STATUSES, help="how the subagent ended")
    p.add_argument("--tokens", type=int, help="total_tokens from the completion notice (the final context size)")
    p.add_argument("--tool-uses", type=int, help="tool_uses from the completion notice")
    p.add_argument("--duration-ms", type=int, help="duration_ms from the completion notice")
    p.add_argument("--model-id", help="exact model ID from the subagent's final `MODEL_ID: <id>` line "
                                      "(omit or `unknown` if it reported none)")
    if model:
        p.add_argument("--model", help="model the builder ran on")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="agentic_bench", description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("--config", help="path to config.toml (default: agentic_dev/config.toml)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override a config value")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("--spec", required=True)
    p.add_argument("--tech", nargs="+", required=True)
    p.add_argument("--model")
    p.add_argument("--effort", choices=workflow.EFFORTS, help="builder reasoning effort (default: build.effort)")
    p.add_argument("--run-id")
    p.add_argument("--repeat", type=int, metavar="N", help="create N identical runs (default: build.repeats)")
    p = sub.add_parser("record-build")
    p.add_argument("run_id")
    p.add_argument("tech")
    _usage(p, model=True)
    p = sub.add_parser("qa-prepare")
    p.add_argument("run_id")
    p.add_argument("--model")
    p.add_argument("--effort", choices=workflow.EFFORTS, help="evaluator reasoning effort (default: qa.effort)")
    p.add_argument("--tech", nargs="+")
    p.add_argument("--refresh-harness", action="store_true",
                   help="re-copy the QA-only harness from specs/ first (refused if SPEC.md changed)")
    p = sub.add_parser("qa-harness")
    p.add_argument("run_id")
    p.add_argument("--tech", nargs="+")
    p.add_argument("--refresh-harness", action="store_true", help="as for qa-prepare; keeps existing grades")
    p = sub.add_parser("qa-record")
    p.add_argument("run_id")
    p.add_argument("tech")
    _usage(p)
    for name in ("remeasure", "finalize", "status"):
        sub.add_parser(name).add_argument("run_id")
    sub.add_parser("spread").add_argument("run_id", nargs="+", help="runs of the same spec and models, or a series id")
    sub.add_parser("list")
    sub.add_parser("doctor")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config, args.set)
    w = workflow
    usage = lambda: dict(status=args.status, tokens=args.tokens, tool_uses=args.tool_uses,  # noqa: E731
                         duration_ms=args.duration_ms, model_id=args.model_id)
    try:
        if args.cmd == "init":
            out = w.init_runs(cfg, args.spec, args.tech, args.model, args.run_id, effort=args.effort, repeat=args.repeat)
        elif args.cmd == "record-build":
            out = w.record_build(cfg, args.run_id, args.tech, model=args.model, **usage())
        elif args.cmd == "qa-prepare":
            out = w.qa_prepare(cfg, args.run_id, args.model, args.tech, refresh=args.refresh_harness,
                               effort=args.effort)
        elif args.cmd == "qa-harness":
            out = w.qa_harness(cfg, args.run_id, args.tech, refresh=args.refresh_harness)
        elif args.cmd == "qa-record":
            out = w.qa_record(cfg, args.run_id, args.tech, **usage())
        elif args.cmd == "remeasure":
            out = w.remeasure(cfg, args.run_id)
        elif args.cmd == "finalize":
            out = w.finalize(cfg, args.run_id)
        elif args.cmd == "spread":
            out = spread.spread(cfg, args.run_id)
        elif args.cmd == "status":
            out = w.status(cfg, args.run_id)
        elif args.cmd == "list":
            out = w.list_all(cfg)
        else:
            out = w.doctor(cfg)
    except (w.WorkflowError, spread.SpreadError, FileNotFoundError) as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0 if out.get("ok", True) or args.cmd != "doctor" else 1


if __name__ == "__main__":
    sys.exit(main())
