"""{{TITLE}} benchmark runner.

Uses `hyperfine` to time every subject (technology) on every enabled task,
exports per-task JSON, writes results/summary.json and renders charts. Same
conventions as core_language/bench/run_benchmarks.py:

    python run_benchmarks.py                       # all enabled tasks, all subjects
    python run_benchmarks.py --task sum --subject python
    python run_benchmarks.py --list
    python run_benchmarks.py --check               # subjects must print identical stdout

Configuration: config.toml (sizes, hyperfine runs/warmup/time limit, subject
toggles). Subjects whose artifacts are missing are skipped automatically.

For service-style suites (HTTP APIs, databases) replace `measure()` with a driver
that starts each subject's container, waits for its health check, runs a load
generator and records latency/throughput — but keep the summary.json shape.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("APP_DIR", os.path.dirname(SCRIPT_DIR))
BIN = os.environ.get("BIN_DIR", os.path.join(APP, "bin"))
RESULTS_DIR = os.environ.get("RESULTS_DIR", os.path.join(APP, "results"))

# Command prefix per subject; task + its args are appended at run time.
SUBJECTS = {
    "python": ["python3", f"{APP}/python/bench.py"],
    # "go": [f"{BIN}/go_bench"],
}

DEFAULTS = {
    "hyperfine": {"runs": 5, "warmup": 1, "max_time_seconds": 60},
    "tasks": {
        "sum": {"enabled": True, "n": 5_000_000},
    },
    "subjects": {name: True for name in SUBJECTS},
}


def load_config(path):
    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    if path and os.path.exists(path):
        if tomllib is None:
            print(f"Warning: tomllib unavailable (Python < 3.11); ignoring {path}")
            return cfg
        with open(path, "rb") as f:
            user = tomllib.load(f)
        for section, values in user.items():
            if isinstance(values, dict) and isinstance(cfg.get(section), dict):
                for k, v in values.items():
                    if isinstance(v, dict) and isinstance(cfg[section].get(k), dict):
                        cfg[section][k].update(v)
                    else:
                        cfg[section][k] = v
            else:
                cfg[section] = values
    return cfg


def build_tasks(cfg):
    """Return a list of (label, task_arg, [args...]). One entry per measured variant."""
    t = cfg["tasks"]
    tasks = []
    if t["sum"].get("enabled", True):
        tasks.append(("sum", "sum", [t["sum"]["n"]]))
    return tasks


def available(cmd):
    exe = cmd[0]
    if os.path.isabs(exe) or "/" in exe:
        return os.path.exists(exe)
    if shutil.which(exe) is None:
        return False
    return all(os.path.exists(a) for a in cmd[1:] if os.path.isabs(a))


def command_line(cmd, task_arg, args, max_time):
    cmd_str = " ".join(list(cmd) + [task_arg] + [str(a) for a in args])
    if max_time and max_time > 0 and shutil.which("timeout"):
        cmd_str = f"timeout {max_time} {cmd_str}"
    return cmd_str


def measure(label, task_arg, args, subjects, hf_cfg):
    """Time all subjects on one task with hyperfine -> {subject: stats}."""
    out_json = os.path.join(RESULTS_DIR, f"{label}.json")
    hf = ["hyperfine", "--warmup", str(hf_cfg["warmup"]), "--runs", str(hf_cfg["runs"]),
          "--ignore-failure", "--export-json", out_json]
    for name, cmd in subjects.items():
        hf += ["--command-name", name, command_line(cmd, task_arg, args, hf_cfg["max_time_seconds"])]
    subprocess.run(hf, check=False)
    with open(out_json) as f:
        data = json.load(f)
    return {r["command"]: {"mean": r["mean"], "stddev": r.get("stddev"), "median": r.get("median"),
                           "min": r["min"], "max": r["max"]} for r in data["results"]}


def check(tasks, subjects, max_time):
    """Every subject must print the same stdout for every task. Returns exit code."""
    failed = False
    for label, task_arg, args in tasks:
        outputs = {}
        for name, cmd in subjects.items():
            argv = list(cmd) + [task_arg] + [str(a) for a in args]
            try:
                p = subprocess.run(argv, capture_output=True, text=True, timeout=max_time or None)
                outputs[name] = p.stdout.strip() if p.returncode == 0 else f"<exit {p.returncode}>"
            except subprocess.TimeoutExpired:
                outputs[name] = "<timeout>"
        distinct = set(outputs.values())
        ok = len(distinct) == 1 and not next(iter(distinct)).startswith("<")
        failed |= not ok
        print(f"{'OK  ' if ok else 'FAIL'} {label}: " + ", ".join(f"{k}={v}" for k, v in outputs.items()))
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description="{{TITLE}} benchmark runner")
    parser.add_argument("--config", default=os.environ.get("CONFIG_PATH", os.path.join(APP, "config.toml")))
    parser.add_argument("--task", nargs="*", metavar="NAME", help="run only these tasks")
    parser.add_argument("--subject", nargs="*", metavar="NAME", help="run only these subjects")
    parser.add_argument("--list", action="store_true", help="list tasks/subjects and exit")
    parser.add_argument("--check", action="store_true", help="compare subject outputs instead of timing")
    args = parser.parse_args()

    cfg = load_config(args.config)
    hf_cfg = {k: int(cfg["hyperfine"].get(k, v)) for k, v in DEFAULTS["hyperfine"].items()}

    tasks = build_tasks(cfg)
    if args.task:
        tasks = [t for t in tasks if t[0] in args.task or t[1] in args.task]
    if not tasks:
        raise SystemExit("No tasks selected. Check --task and config.toml [tasks].")

    subjects = {}
    for name, cmd in SUBJECTS.items():
        if not cfg["subjects"].get(name, True) or (args.subject and name not in args.subject):
            continue
        if available(cmd):
            subjects[name] = cmd
        else:
            print(f"Skipping {name}: artifact/runtime missing")

    if args.list:
        print("Tasks:", [t[0] for t in tasks])
        print("Subjects:", list(subjects))
        return 0
    if not subjects:
        raise SystemExit("No subjects available (build artifacts missing?).")
    if args.check:
        return check(tasks, subjects, hf_cfg["max_time_seconds"])
    if shutil.which("hyperfine") is None:
        raise SystemExit("hyperfine not found on PATH; please install it.")

    os.makedirs(RESULTS_DIR, exist_ok=True)
    summary = {"generated": datetime.datetime.now().isoformat(),
               "config": {**hf_cfg, "tasks": cfg["tasks"]}, "results": {}}
    for label, task_arg, targs in tasks:
        print(f"\n=== Benchmarking task: {label} ===")
        try:
            summary["results"][label] = measure(label, task_arg, targs, subjects, hf_cfg)
        except (OSError, ValueError, KeyError) as e:
            print(f"Could not read results for {label}: {e}")

    with open(os.path.join(RESULTS_DIR, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    try:
        sys.path.insert(0, SCRIPT_DIR)
        from plot import plot_all

        plot_all(summary, RESULTS_DIR)
    except Exception as e:  # plotting is optional
        print(f"Plotting skipped: {e}")
    print("\nDone. Results written to", RESULTS_DIR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
