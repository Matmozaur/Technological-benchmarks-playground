#!/usr/bin/env python3
"""Run the standard linters/formatters/type-checkers that are available, on a COPY of the subject.

    python3 lint.py subject evidence/code-reviewer/lint --build-log harness_results/build.log

* Copies <subject> to a temp dir first (linters write caches, cargo writes target/, eslint may
  write .eslintcache) - the subject itself is never touched.
* Detects ecosystems by marker files and runs each available tool with a timeout. A tool that is
  not installed is recorded as "not_available" - that is NOT the subject's fault; never penalise it.
* Every tool's full output goes to <out_dir>/<ecosystem>-<tool>.log; <out_dir>/summary.json holds
  exit codes, durations and a rough count of diagnostic lines.
* --build-log counts warning/deprecation lines in the orchestrator's clean-build log (works for
  every ecosystem, including those without a standalone linter in the image).
Use the counts to decide WHERE to read, not as a score: open the logs and judge the findings.
Stdlib only.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

COPY_IGNORE = shutil.ignore_patterns(".git", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache")
DIAG_RX = re.compile(r":\d+(?::\d+)?[:\s]|\bwarning\b|\berror\b|^\s*-->\s|\bW\d{4}\b|\bE\d{3,4}\b|^\S+\.\w+$", re.I | re.M)


def which(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def has(root: str, *patterns: str, depth: int = 3) -> bool:
    for pat in patterns:
        for d in range(depth):
            if glob.glob(os.path.join(root, *(["*"] * d), pat)):
                return True
    return False


def local_bin(root: str, name: str) -> str | None:
    p = os.path.join(root, "node_modules", ".bin", name)
    return p if os.path.exists(p) else None


def plan(root: str, tmp: str) -> list[tuple[str, str, list[str] | None, str | None, dict]]:
    """(ecosystem, tool, argv or None if unavailable, reason, extra env)."""
    out = []

    def add(eco: str, tool: str, argv: list[str] | None, why: str | None = None, env: dict | None = None) -> None:
        out.append((eco, tool, argv, why, env or {}))

    if has(root, "*.py"):
        add("python", "compileall", [sys.executable, "-m", "compileall", "-q", "."])
        r = which("ruff")
        add("python", "ruff", [r, "check", "--no-cache", "--output-format", "concise", "."] if r else None, None if r else "ruff not installed")
        try:
            import pyflakes  # noqa: F401
            add("python", "pyflakes", [sys.executable, "-m", "pyflakes", "."])
        except ImportError:
            add("python", "pyflakes", None, "pyflakes not installed")
        if has(root, "mypy.ini", depth=1) or "[tool.mypy]" in _read(os.path.join(root, "pyproject.toml")):
            m = which("mypy")
            add("python", "mypy", [m, "--no-incremental", "."] if m else None, None if m else "mypy configured but not installed")
    if has(root, "go.mod"):
        g = which("go")
        add("go", "go-vet", [g, "vet", "./..."] if g else None, None if g else "go not installed")
        gf = which("gofmt")
        add("go", "gofmt", [gf, "-l", "."] if gf else None, None if gf else "gofmt not installed")
        sc = which("staticcheck")
        add("go", "staticcheck", [sc, "./..."] if sc else None, None if sc else "staticcheck not installed")
    if has(root, "Cargo.toml"):
        c = which("cargo")
        env = {"CARGO_TARGET_DIR": os.path.join(tmp, "cargo-target")}
        add("rust", "clippy", [c, "clippy", "--all-targets", "--message-format", "short", "--quiet"] if c else None,
            None if c else "cargo not installed", env)
        add("rust", "rustfmt", [c, "fmt", "--check"] if c and which("rustfmt") else None,
            None if c and which("rustfmt") else "rustfmt not installed")
    if has(root, "package.json", depth=2):
        if has(root, "tsconfig.json", depth=2):
            t = local_bin(root, "tsc") or which("tsc")
            add("node", "tsc", [t, "--noEmit", "-p", "."] if t else None, None if t else "typescript not installed")
        if has(root, "eslint.config.*", ".eslintrc*", depth=2):
            e = local_bin(root, "eslint") or which("eslint")
            add("node", "eslint", [e, "."] if e else None, None if e else "eslint configured but not installed")
        if has(root, ".prettierrc*", "prettier.config.*", depth=2):
            p = local_bin(root, "prettier") or which("prettier")
            add("node", "prettier", [p, "--check", "."] if p else None, None if p else "prettier configured but not installed")
    if has(root, "*.java") or has(root, "*.kt"):
        for tool, names in (("checkstyle", ("checkstyle",)), ("pmd", ("pmd",)), ("ktlint", ("ktlint",)), ("detekt", ("detekt",))):
            b = which(*names)
            if b:
                argv = [b, "check", "-d", ".", "-R", "rulesets/java/quickstart.xml"] if tool == "pmd" else (
                    [b, "-c", "/google_checks.xml", "."] if tool == "checkstyle" else [b])
                add("jvm", tool, argv)
        add("jvm", "build-warnings", None, "use --build-log: javac/kotlinc warnings appear in the clean-build log")
    if has(root, "*.csproj", "*.fsproj", "*.sln"):
        d = which("dotnet")
        add("dotnet", "format", [d, "format", "whitespace", "--verify-no-changes"] if d else None, None if d else "dotnet not installed")
    if has(root, "*.c", "*.cpp", "*.cc", "*.h", "*.hpp"):
        cc = which("cppcheck")
        add("c/c++", "cppcheck", [cc, "--enable=warning,style,performance,portability", "--quiet", "--inline-suppr", "."] if cc else None,
            None if cc else "cppcheck not installed")
    if has(root, "*.rb"):
        rb = which("rubocop")
        add("ruby", "rubocop", [rb, "--format", "simple"] if rb else None, None if rb else "rubocop not installed")
    if has(root, "*.php"):
        ph = which("php")
        add("php", "php-l", ["bash", "-c", "find . -name '*.php' -not -path './vendor/*' -print0 | xargs -0 -n1 php -l"] if ph else None,
            None if ph else "php not installed")
    if has(root, "mix.exs", depth=1):
        mx = which("mix")
        add("elixir", "mix-format", [mx, "format", "--check-formatted"] if mx else None, None if mx else "mix not installed")
    if has(root, "build.zig", depth=1):
        z = which("zig")
        add("zig", "zig-fmt", [z, "fmt", "--check", "."] if z else None, None if z else "zig not installed")
    if has(root, "*.swift"):
        sw = which("swiftlint")
        add("swift", "swiftlint", [sw, "lint", "--quiet"] if sw else None, None if sw else "swiftlint not installed")
    if has(root, "*.hs"):
        hl = which("hlint")
        add("haskell", "hlint", [hl, "."] if hl else None, None if hl else "hlint not installed")
    if has(root, "pubspec.yaml", depth=1):
        da = which("dart")
        add("dart", "dart-analyze", [da, "analyze"] if da else None, None if da else "dart not installed")
    shs = sorted(glob.glob(os.path.join(root, "scripts", "*.sh")))
    if shs:
        s = which("shellcheck")
        add("shell", "shellcheck", [s, "-f", "gcc"] + [os.path.relpath(p, root) for p in shs] if s else None,
            None if s else "shellcheck not installed")
        add("shell", "bash-n", ["bash", "-c", "for f in scripts/*.sh; do bash -n \"$f\" || echo \"syntax error: $f\"; done"])
    return out


def _read(path: str) -> str:
    try:
        return open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("subject")
    ap.add_argument("out_dir")
    ap.add_argument("--timeout", type=float, default=300.0, help="per tool (default 300 s)")
    ap.add_argument("--build-log", help="harness_results/build.log: count warning lines")
    ap.add_argument("--keep-copy", action="store_true")
    a = ap.parse_args(argv)
    os.makedirs(a.out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="qa-lint-")
    copy = os.path.join(tmp, "src")
    t0 = time.monotonic()
    shutil.copytree(a.subject, copy, symlinks=True, ignore=COPY_IGNORE)
    copy_s = time.monotonic() - t0
    results = []
    for eco, tool, cmd, why, env in plan(copy, tmp):
        entry = {"ecosystem": eco, "tool": tool}
        if cmd is None:
            entry.update(status="not_available", reason=why)
            results.append(entry)
            continue
        log = os.path.join(a.out_dir, f"{eco.replace('/', '_')}-{tool}.log")
        t1 = time.monotonic()
        try:
            p = subprocess.run(cmd, cwd=copy, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=a.timeout,
                               env={**os.environ, **env}, start_new_session=True)
            text = p.stdout.decode("utf-8", "replace").replace(copy + os.sep, "").replace(copy, ".")
            entry.update(status="ran", exit_code=p.returncode)
        except subprocess.TimeoutExpired as e:
            text = (e.stdout or b"").decode("utf-8", "replace")
            entry.update(status="timeout", exit_code=None)
        except OSError as e:
            text = str(e)
            entry.update(status="error", exit_code=None)
        with open(log, "w", encoding="utf-8") as f:
            f.write("$ " + " ".join(cmd) + "\n" + text)
        lines = [ln for ln in text.splitlines() if ln.strip()]
        entry.update(duration_s=round(time.monotonic() - t1, 2), output_lines=len(lines),
                     diagnostic_lines=len(DIAG_RX.findall(text)), log=log, head=lines[:8])
        results.append(entry)
    build = None
    if a.build_log and os.path.exists(a.build_log):
        text = _read(a.build_log)
        warn = [ln for ln in text.splitlines() if re.search(r"\bwarn(?:ing)?\b|\bdeprecat", ln, re.I)]
        build = {"log": a.build_log, "warning_lines": len(warn), "examples": [w.strip()[:200] for w in warn[:15]]}
    summary = {"subject": os.path.abspath(a.subject), "copy_seconds": round(copy_s, 2), "tools": results,
               "build_log_warnings": build}
    with open(os.path.join(a.out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    if not a.keep_copy:
        shutil.rmtree(tmp, ignore_errors=True)
    for r in results:
        extra = r.get("reason") or f"exit={r.get('exit_code')} diag_lines={r.get('diagnostic_lines')} t={r.get('duration_s')}s"
        print(f"{r['ecosystem']:8s} {r['tool']:14s} {r['status']:14s} {extra}", file=sys.stderr)
    if build:
        print(f"build log: {build['warning_lines']} warning lines", file=sys.stderr)
    print(f"-> {os.path.join(a.out_dir, 'summary.json')}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
