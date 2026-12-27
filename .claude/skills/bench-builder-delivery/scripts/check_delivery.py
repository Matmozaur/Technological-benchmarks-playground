#!/usr/bin/env python3
"""Check an agentic_bench delivery: required files, run.sh rules, optional clean rebuild.

usage: check_delivery.py <workspace> [--clean-build]      exit 0 = no problems
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REQUIRED = ("README.md", "scripts/build.sh", "scripts/test.sh", "scripts/run.sh")
SKIP_ANY = {".git", ".claude", "node_modules", ".venv", "venv", "__pycache__", ".gradle", ".pytest_cache",
            ".mypy_cache", ".ruff_cache"}
SKIP_TOP = {"target", "build", "dist", "out"}
RUNNERS = re.compile(r"\b(npm (run|start)|yarn start|cargo run|go run|gradle(w)? run|mvn exec|dotnet run)\b")


def copy(src: Path, dst: Path) -> None:
    """What QA copies: nothing that .gitignore names, and no dependency or build directories."""
    r = subprocess.run(["git", "-C", str(src), "-c", "core.excludesFile=/dev/null", "ls-files", "-z", "--cached",
                        "--others", "--exclude-standard"], capture_output=True, text=True)
    kept = {f.rstrip("/") for f in r.stdout.split("\0") if f} if r.returncode == 0 and (src / ".git").exists() else None

    def ignore(d, names):
        top, rel = Path(d) == src, Path(d).relative_to(src)
        out = [n for n in names if n in SKIP_ANY or (top and n in SKIP_TOP)]
        if kept is not None:
            for n in names:
                p = Path(d) / n
                if (p.is_symlink() or not p.is_dir()) and not any(
                        q.as_posix() in kept for q in (rel / n, *(rel / n).parents)):
                    out.append(n)
        return out
    shutil.copytree(src, dst, ignore=ignore, symlinks=True)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    ws = Path(sys.argv[1]).resolve()
    problems, warnings = [], []
    for rel in REQUIRED:
        p = ws / rel
        if not p.is_file() or p.stat().st_size == 0:
            problems.append(f"{rel} is missing or empty")
    run = ws / "scripts" / "run.sh"
    if run.is_file():
        text = run.read_text(errors="replace")
        if RUNNERS.search(text):
            warnings.append("run.sh goes through a build-tool runner; exec the built program directly")
        if re.search(r"^\s*cd\s", text, re.M):
            warnings.append("run.sh changes directory; relative file arguments would break")
    spec, readme = ws / "SPEC.md", ws / "README.md"
    if spec.is_file() and readme.is_file():
        ids = set(re.findall(r"\*\*([A-Z]{2,4}-\d+)\*\*", spec.read_text(errors="replace")))
        missing = sorted(i for i in ids if i not in readme.read_text(errors="replace"))
        if missing:
            warnings.append(f"README.md does not mention requirement ids: {', '.join(missing)}")
    if "--clean-build" in sys.argv and not problems:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "copy"
            copy(ws, dst)
            for script in ("build.sh", "test.sh"):
                r = subprocess.run(["bash", f"scripts/{script}"], cwd=dst, capture_output=True, text=True)
                if r.returncode != 0:
                    tail = (r.stdout + r.stderr).strip().splitlines()[-15:]
                    problems.append(f"clean copy: scripts/{script} failed (exit {r.returncode}):\n    "
                                    + "\n    ".join(tail))
                    break
    for w in warnings:
        print(f"warning: {w}")
    for p in problems:
        print(f"PROBLEM: {p}")
    print("Delivery OK." if not problems else f"{len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
