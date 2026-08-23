"""Cross-language micro-benchmark runner.

Uses `hyperfine` (the standard CLI benchmarking tool) to measure wall-clock time
of each language's binary/interpreter for the selected tasks, exports per-task
JSON, and renders comparison bar charts.

Configuration lives in `config.toml` (sizes, hyperfine runs, per-command time
limit, language toggles). Tasks and languages can also be narrowed on the command
line, e.g.:

    python run_benchmarks.py --task loop matmul --lang c rust go

Languages whose artifacts are missing are skipped automatically.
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

# Command prefix for each language; task/n/m are appended at run time.
LANGUAGES = {
    "c": [f"{BIN}/c_bench"],
    "cpp": [f"{BIN}/cpp_bench"],
    "rust": [f"{BIN}/rust_bench"],
    "go": [f"{BIN}/go_bench"],
    "java": ["java", "-cp", f"{BIN}/java", "Bench"],
    "python": ["python3", f"{APP}/python/bench.py"],
    "mojo": [f"{BIN}/mojo_bench"],
}

DEFAULTS = {
    "hyperfine": {"runs": 3, "warmup": 1, "max_time_seconds": 60},
    "tasks": {
        "loop": {"enabled": True, "iterations": 50_000_000},
        "loop_opt": {"enabled": True, "iterations": 50_000_000, "threads": 0},
        "matmul": {"enabled": True, "dimension": 256},
        "matmul_opt": {"enabled": True, "dimension": 256, "threads": 0},
        "concurrency": {
            "enabled": True,
            "work_per_thread": 50_000,
            "small_threads": 10,
            "large_threads": 1000,
        },
        "string": {"enabled": True, "length": 2_000_000},
    },
    "languages": {name: True for name in LANGUAGES},
}


def load_config(path):
    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    if path and os.path.exists(path) and tomllib is not None:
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
    elif path and os.path.exists(path) and tomllib is None:
        print(f"Warning: tomllib unavailable (Python < 3.11); ignoring {path}")
    return cfg


def build_tasks(cfg):
    """Return list of (label, base_task, task_arg, n, m)."""
    t = cfg["tasks"]
    tasks = []
    if t["loop"].get("enabled", True):
        tasks.append(("loop", "loop", "loop", t["loop"]["iterations"], None))
    if t.get("loop_opt", {}).get("enabled", True):
        lo = t["loop_opt"]
        tasks.append(("loop_opt", "loop_opt", "loop_opt", lo["iterations"],
                      lo.get("threads", 0) or (os.cpu_count() or 1)))
    if t["matmul"].get("enabled", True):
        tasks.append(("matmul", "matmul", "matmul", t["matmul"]["dimension"], None))
    if t.get("matmul_opt", {}).get("enabled", True):
        mo = t["matmul_opt"]
        tasks.append(("matmul_opt", "matmul_opt", "matmul_opt", mo["dimension"],
                      mo.get("threads", 0) or (os.cpu_count() or 1)))
    if t["concurrency"].get("enabled", True):
        c = t["concurrency"]
        tasks.append(("concurrency_small", "concurrency", "concurrency",
                      c["small_threads"], c["work_per_thread"]))
        tasks.append(("concurrency_large", "concurrency", "concurrency",
                      c["large_threads"], c["work_per_thread"]))
    if t["string"].get("enabled", True):
        tasks.append(("string", "string", "string", t["string"]["length"], None))
    return tasks


def available(cmd):
    exe = cmd[0]
    if os.path.isabs(exe) or "/" in exe:
        return os.path.exists(exe)
    return shutil.which(exe) is not None


def build_cmd(cmd, task_arg, n, m, max_time):
    parts = list(cmd) + [task_arg, str(n)]
    if m is not None:
        parts.append(str(m))
    cmd_str = " ".join(parts)
    if max_time and max_time > 0 and shutil.which("timeout"):
        cmd_str = f"timeout {max_time} {cmd_str}"
    return cmd_str


def main():
    parser = argparse.ArgumentParser(description="Cross-language benchmark runner")
    parser.add_argument("--config",
                        default=os.environ.get("CONFIG_PATH", os.path.join(APP, "config.toml")))
    parser.add_argument("--task", nargs="*", metavar="NAME",
                        help="run only these tasks (loop, matmul, concurrency, string)")
    parser.add_argument("--lang", nargs="*", metavar="NAME",
                        help="run only these languages")
    parser.add_argument("--list", action="store_true", help="list tasks/languages and exit")
    args = parser.parse_args()

    cfg = load_config(args.config)
    hf_cfg = cfg["hyperfine"]
    runs = int(hf_cfg.get("runs", 3))
    warmup = int(hf_cfg.get("warmup", 1))
    max_time = int(hf_cfg.get("max_time_seconds", 0))

    all_tasks = build_tasks(cfg)
    if args.task:
        wanted = set(args.task)
        all_tasks = [t for t in all_tasks if t[1] in wanted]
    if not all_tasks:
        raise SystemExit("No tasks selected. Check --task and config.toml [tasks].")

    lang_enabled = cfg["languages"]
    langs = {}
    for name, cmd in LANGUAGES.items():
        if not lang_enabled.get(name, True):
            continue
        if args.lang and name not in args.lang:
            continue
        if available(cmd):
            langs[name] = cmd

    if args.list:
        print("Tasks:", [t[0] for t in all_tasks])
        print("Languages:", list(langs))
        return

    os.makedirs(RESULTS_DIR, exist_ok=True)
    if shutil.which("hyperfine") is None:
        raise SystemExit("hyperfine not found on PATH; please install it.")
    if not langs:
        raise SystemExit("No languages available to benchmark (build artifacts missing?).")

    print(f"Languages: {list(langs)}")
    print(f"Tasks: {[t[0] for t in all_tasks]}")
    if max_time:
        print(f"Per-command time limit: {max_time}s")

    summary = {
        "generated": datetime.datetime.now().isoformat(),
        "config": {"runs": runs, "warmup": warmup, "max_time_seconds": max_time,
                   "tasks": cfg["tasks"]},
        "results": {},
    }

    for label, base, task_arg, n, m in all_tasks:
        print(f"\n=== Benchmarking task: {label} ===")
        out_json = os.path.join(RESULTS_DIR, f"{label}.json")
        hf = ["hyperfine", "--warmup", str(warmup), "--runs", str(runs),
              "--ignore-failure", "--export-json", out_json]
        for name, cmd in langs.items():
            hf += ["--command-name", name, build_cmd(cmd, task_arg, n, m, max_time)]
        subprocess.run(hf, check=False)

        try:
            with open(out_json) as f:
                data = json.load(f)
            summary["results"][label] = {
                r["command"]: {"mean": r["mean"], "stddev": r.get("stddev"),
                               "min": r["min"], "max": r["max"]}
                for r in data["results"]
            }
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


if __name__ == "__main__":
    main()
