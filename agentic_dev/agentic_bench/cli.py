"""`python3 -m agentic_bench <command>`: the deterministic helper behind the Claude Code
workflow skills (/bench-run, /bench-qa, /bench-results). It never calls a model.

Every step command prints one JSON object on stdout for the calling skill.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import workflow
from .config import load_config
from .layout import list_runs


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _usage_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--status", default="completed", choices=workflow.AGENT_STATUSES,
                   help="how the subagent ended")
    p.add_argument("--tokens", type=float, help="total_tokens from the subagent's completion notice")
    p.add_argument("--tool-uses", type=float, help="tool_uses from the completion notice")
    p.add_argument("--duration-ms", type=float, help="duration_ms from the completion notice")
    p.add_argument("--model", help="model the subagent ran on")


def _secs(ms):
    return None if ms is None else ms / 1000.0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="agentic_bench", description=__doc__.splitlines()[0])
    ap.add_argument("--config", help="path to config.toml (default: agentic_dev/config.toml)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="override a config value, e.g. --set qa.max_parallel=2")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="create a run: frozen spec, workspaces and builder briefs")
    p.add_argument("--spec", required=True, help="spec name under specs/, a spec dir or a SPEC.md")
    p.add_argument("--tech", nargs="+", required=True, help="technologies to compare")
    p.add_argument("--model", help="builder model recorded in run.json (default: build.model)")
    p.add_argument("--run-id")

    p = sub.add_parser("record-build", help="after a builder finished: delivery check + metrics")
    p.add_argument("run_id"); p.add_argument("tech")
    _usage_args(p)
    p.add_argument("--note", default="")

    p = sub.add_parser("qa-start", help="record the QA model and prepare phase A (plan)")
    p.add_argument("run_id"); p.add_argument("--model", required=True)
    p.add_argument("--regenerate-harness", action="store_true")

    p = sub.add_parser("plan-done", help="after the harness author finished")
    p.add_argument("run_id")

    p = sub.add_parser("harness", help="phase B0: clean rebuild + shared harness per technology")
    p.add_argument("run_id"); p.add_argument("--tech", nargs="+")

    p = sub.add_parser("eval-prepare", help="phase B brief for one technology")
    p.add_argument("run_id"); p.add_argument("tech")

    p = sub.add_parser("eval-done", help="after an evaluator finished: validate the scorecard")
    p.add_argument("run_id"); p.add_argument("tech")
    _usage_args(p)
    p.add_argument("--attempt", type=int, default=0, help="0 for the first try, n for the n-th repair")

    p = sub.add_parser("calibrate-prepare", help="phase C brief")
    p.add_argument("run_id")
    p = sub.add_parser("calibrate-done", help="after the calibrator finished")
    p.add_argument("run_id")

    p = sub.add_parser("finalize", help="scores.json and report/report.md (free, repeatable)")
    p.add_argument("run_id")
    p = sub.add_parser("status", help="state of one run")
    p.add_argument("run_id")
    sub.add_parser("list", help="list runs")
    sub.add_parser("doctor", help="check git, python, harness sandbox and toolchains")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config, args.set)
    try:
        if args.cmd == "init":
            _print(workflow.init_run(cfg, args.spec, args.tech, model=args.model, run_id=args.run_id))
        elif args.cmd == "record-build":
            _print(workflow.record_build(cfg, args.run_id, args.tech, agent_status=args.status,
                                         total_tokens=args.tokens, tool_uses=args.tool_uses,
                                         duration_s=_secs(args.duration_ms), model=args.model,
                                         note=args.note))
        elif args.cmd == "qa-start":
            workflow.set_qa_model(cfg, args.run_id, args.model)
            _print(workflow.prepare_plan(cfg, args.run_id, regenerate=args.regenerate_harness))
        elif args.cmd == "plan-done":
            _print(workflow.finish_plan(cfg, args.run_id))
        elif args.cmd == "harness":
            _print(workflow.run_harness(cfg, args.run_id, args.tech))
        elif args.cmd == "eval-prepare":
            _print(workflow.prepare_eval(cfg, args.run_id, args.tech))
        elif args.cmd == "eval-done":
            _print(workflow.finish_eval(cfg, args.run_id, args.tech, agent_status=args.status,
                                        total_tokens=args.tokens, tool_uses=args.tool_uses,
                                        duration_s=_secs(args.duration_ms), model=args.model,
                                        attempt=args.attempt))
        elif args.cmd == "calibrate-prepare":
            _print(workflow.prepare_calibration(cfg, args.run_id))
        elif args.cmd == "calibrate-done":
            _print(workflow.finish_calibration(cfg, args.run_id))
        elif args.cmd == "finalize":
            _print(workflow.finalize(cfg, args.run_id))
        elif args.cmd == "status":
            _print(workflow.status(cfg, args.run_id))
        elif args.cmd == "list":
            _print(list_runs(cfg))
        elif args.cmd == "doctor":
            from .sandbox import doctor
            ok_all = True
            for name, ok, detail in doctor(cfg):
                ok_all &= ok
                print(f"{'OK ' if ok else 'ERR'}  {name}: {detail}")
            return 0 if ok_all else 1
    except workflow.WorkflowError as exc:
        _print({"error": str(exc)})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
