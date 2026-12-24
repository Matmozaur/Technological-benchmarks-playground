"""Command line interface: `python3 -m agentic_bench <command> ...` (docs/ARCHITECTURE.md §10)."""
from __future__ import annotations

import argparse
import sys

from . import util
from .config import load_config
from .layout import RunLayout, list_runs


def _layout(cfg: dict, run_id: str) -> RunLayout:
    layout = RunLayout(cfg, run_id)
    if not layout.run_json.exists():
        raise SystemExit(f"run not found: {layout.root}  (see `python3 -m agentic_bench list`)")
    return layout


def cmd_run(cfg: dict, args: argparse.Namespace) -> int:
    from . import build

    layout = build.create_run(cfg, args.spec, args.tech, run_id=args.run_id)
    util.log(f"run {layout.run_id} created at {layout.root}")
    statuses = build.run_builds(cfg, layout)
    _print_statuses("build", statuses)
    print(f"\nBuilds finished. Start QA separately, e.g.:\n"
          f"  python3 -m agentic_bench qa {layout.run_id} --model <qa-model>")
    return 0 if statuses and all(s == "succeeded" for s in statuses.values()) else 1


def cmd_build(cfg: dict, args: argparse.Namespace) -> int:
    from . import build

    layout = _layout(cfg, args.run_id)
    statuses = build.run_builds(cfg, layout, techs=args.tech, force=args.force)
    _print_statuses("build", statuses)
    return 0 if all(s == "succeeded" for s in statuses.values()) else 1


def cmd_qa(cfg: dict, args: argparse.Namespace) -> int:
    from . import qa

    layout = _layout(cfg, args.run_id)
    result = qa.run_qa(
        cfg, layout,
        techs=args.tech,
        phase=args.phase,
        regenerate_harness=args.regenerate_harness,
        force=args.force,
    )
    _print_statuses("qa", result.get("status", {}))
    if result.get("report"):
        print(f"\nReport: {result['report']}")
    return 0 if result.get("ok", False) else 1


def cmd_score(cfg: dict, args: argparse.Namespace) -> int:
    from . import scoring

    layout = _layout(cfg, args.run_id)
    scores = scoring.score_run(cfg, layout, calibrated=True)
    for rank, tech in enumerate(scores.get("ranking", []), 1):
        overall = scores["technologies"][tech]["overall"].get(scores["default_profile"])
        print(f"{rank:>2}. {tech:<20} {overall if overall is not None else 'n/a'}")
    print(f"\n{layout.scores_json}")
    return 0


def cmd_report(cfg: dict, args: argparse.Namespace) -> int:
    from . import report

    layout = _layout(cfg, args.run_id)
    path = report.write_report(cfg, layout)
    print(path)
    return 0


def cmd_list(cfg: dict, args: argparse.Namespace) -> int:
    runs = list_runs(cfg)
    if not runs:
        print("no runs yet")
        return 0
    for run_id in runs:
        data = RunLayout(cfg, run_id).load_run()
        techs = ",".join(t["id"] for t in data.get("technologies", []))
        build_m = data.get("build", {}).get("model", "?")
        qa_m = data.get("qa", {}).get("model", "-")
        print(f"{run_id:<45} spec={data.get('spec', {}).get('name', '?'):<18} "
              f"techs={techs:<30} builder={build_m:<8} qa={qa_m}")
    return 0


def cmd_status(cfg: dict, args: argparse.Namespace) -> int:
    layout = _layout(cfg, args.run_id)
    data = layout.load_run()
    print(f"run      {layout.run_id}\nspec     {data.get('spec', {}).get('name')}\n"
          f"dir      {layout.root}")
    for section in ("build", "qa"):
        sec = data.get(section) or {}
        if not sec:
            continue
        print(f"\n[{section}] model={sec.get('model')} sandbox={sec.get('sandbox')}")
        for key, status in (sec.get("status") or {}).items():
            extra = ""
            if section == "build":
                b = util.read_json(layout.build_json(key), {}) or {}
                tot = b.get("totals") or {}
                if tot:
                    extra = (f"  cost=${tot.get('total_cost_usd', 0):.2f} turns={tot.get('num_turns', 0)} "
                             f"wall={tot.get('wall_clock_s', 0):.0f}s")
            print(f"  {key:<20} {status}{extra}")
    if layout.scores_json.exists():
        print(f"\nscores   {layout.scores_json}")
    if (layout.report_dir / "report.md").exists():
        print(f"report   {layout.report_dir / 'report.md'}")
    return 0


def cmd_doctor(cfg: dict, args: argparse.Namespace) -> int:
    from . import sandbox

    mode = args.sandbox or cfg["sandbox"]["mode"]
    ok_all = True
    for name, ok, detail in sandbox.doctor(cfg, mode):
        ok_all &= ok
        print(f"{'OK ' if ok else 'ERR'}  {name:<34} {detail}")
    return 0 if ok_all else 1


def _print_statuses(section: str, statuses: dict) -> None:
    if not statuses:
        return
    print(f"\n{section} status:")
    for key, status in statuses.items():
        print(f"  {key:<20} {status}")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="path to config.toml (default: agentic_dev/config.toml)")
    common.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY=VALUE",
                        help="override a config value, e.g. --set build.build.max_budget_usd=10")

    p = argparse.ArgumentParser(
        prog="agentic_bench",
        description="Benchmark technologies for fully autonomous (agentic) one-shot development.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", parents=[common], help="create a run and build every technology")
    r.add_argument("--spec", required=True, help="spec dir, path to SPEC.md, or a name under specs/")
    r.add_argument("--tech", nargs="+", required=True, metavar="TECH", help="technologies to compare")
    r.add_argument("--model", help="builder model (default: build.model)")
    r.add_argument("--sandbox", choices=["docker", "local"], help="sandbox mode (default: sandbox.mode)")
    r.add_argument("--parallel", type=int, help="concurrent builds (default: build.max_parallel)")
    r.add_argument("--run-id", help="explicit run id")
    r.set_defaults(func=cmd_run)

    b = sub.add_parser("build", parents=[common], help="(re)build technologies of an existing run")
    b.add_argument("run_id")
    b.add_argument("--tech", nargs="+", metavar="TECH")
    b.add_argument("--model")
    b.add_argument("--sandbox", choices=["docker", "local"])
    b.add_argument("--parallel", type=int)
    b.add_argument("--force", action="store_true", help="rebuild even if already finished")
    b.set_defaults(func=cmd_build)

    q = sub.add_parser("qa", parents=[common], help="QA: shared harness, per-tech evaluation, calibration")
    q.add_argument("run_id")
    q.add_argument("--model", help="QA model (default: qa.model)")
    q.add_argument("--tech", nargs="+", metavar="TECH")
    q.add_argument("--sandbox", choices=["docker", "local"])
    q.add_argument("--parallel", type=int)
    q.add_argument("--phase", default="all", choices=["all", "plan", "harness", "evaluate", "calibrate"])
    q.add_argument("--regenerate-harness", action="store_true",
                   help="write a new harness even if the spec ships one")
    q.add_argument("--force", action="store_true", help="redo already finished QA steps")
    q.set_defaults(func=cmd_qa)

    s = sub.add_parser("score", parents=[common], help="(re)compute scores.json")
    s.add_argument("run_id")
    s.set_defaults(func=cmd_score)

    rp = sub.add_parser("report", parents=[common], help="(re)generate report/report.md")
    rp.add_argument("run_id")
    rp.set_defaults(func=cmd_report)

    ls = sub.add_parser("list", parents=[common], help="list runs")
    ls.set_defaults(func=cmd_list)

    st = sub.add_parser("status", parents=[common], help="show the status of a run")
    st.add_argument("run_id")
    st.set_defaults(func=cmd_status)

    d = sub.add_parser("doctor", parents=[common], help="check docker/claude/credentials/toolchains")
    d.add_argument("--sandbox", choices=["docker", "local"])
    d.set_defaults(func=cmd_doctor)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    overrides = list(args.overrides)
    # Convenience flags are sugar for --set overrides.
    section = "qa" if args.command == "qa" else "build"
    if getattr(args, "model", None):
        overrides.append(f'{section}.model="{args.model}"')
    if getattr(args, "parallel", None):
        overrides.append(f"{section}.max_parallel={args.parallel}")
    if getattr(args, "sandbox", None) and args.command != "doctor":
        overrides.append(f'sandbox.mode="{args.sandbox}"')
    cfg = load_config(args.config, overrides)
    try:
        return int(args.func(cfg, args) or 0)
    except KeyboardInterrupt:
        util.log("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
