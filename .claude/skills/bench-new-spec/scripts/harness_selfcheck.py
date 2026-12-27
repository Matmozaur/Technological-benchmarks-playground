#!/usr/bin/env python3
"""Self-check a shared harness (ARCHITECTURE section 6) before it is used on real builds.

    python3 harness_selfcheck.py harness --spec SPEC.md                      # structure + dry runs
    python3 harness_selfcheck.py harness --spec SPEC.md --subject /tmp/qa-ref/subject   # + reference run

Checks (ERROR = must fix, WARN = look at it):
  1. layout: HARNESS.md, run_acceptance.sh, run_perf.sh, tests/*.py, perf/, harness_lib/
     (and harness_lib identical to the agentic_dev/harness_lib copy, when that copy is found)
  2. every .py outside harness_lib compiles; imports are stdlib / harness_lib / local modules only
  3. test discovery (python3 -m harness_lib.runner --tests tests --list): no import errors, no dup ids
  4. DUMMY run: a do-nothing subject (exits 3 immediately) is run through run_acceptance.sh and
     run_perf.sh. Both must still write valid acceptance.json / perf.json quickly; tests that PASS
     against it assert too little (WARN); perf metrics MEASURED against it are not validated (ERROR)
  5. --subject DIR (your reference implementation, outside harness/): every test should pass and
     every metric should be measured - each failure is a harness bug or a spec ambiguity
  6. requirement coverage vs --spec: unknown ids (ERROR), ids without tests (WARN, unless HARNESS.md
     says how they are covered), one requirement dominating the pass rate (WARN)
Exit status 1 if any ERROR. Stdlib only.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

REQUIREMENT_RE = re.compile(
    r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*"
    r"(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:\u2014\u2013-]?\s*(?P<text>.+)$")
KIND_RE = re.compile(r"^\s*[-*]?\s*\**kind\**\s*[:=]\s*`?(?P<kind>cli|http)`?", re.I | re.M)
TAGS = {"functional", "edge_case", "invalid_input", "robustness", "concurrency", "security", "implied"}
STATUSES = {"passed", "failed", "errored", "skipped"}

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR: {msg}")


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"WARN:  {msg}")


def ok(msg: str) -> None:
    print(f"ok:    {msg}")


def parse_spec(path: str) -> tuple[list[tuple[str, str]], str | None]:
    text = open(path, encoding="utf-8").read()
    out, seen, in_code = [], set(), False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        m = None if in_code else REQUIREMENT_RE.match(line)
        if m and m.group("id") not in seen:
            seen.add(m.group("id"))
            out.append((m.group("id"), m.group("priority") or "MUST"))
    k = KIND_RE.search(text)
    return out, (k.group("kind").lower() if k else None)


def tree_hash(d: str) -> dict[str, str]:
    out = {}
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for f in files:
            if f.endswith(".pyc"):
                continue
            p = os.path.join(root, f)
            out[os.path.relpath(p, d)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def check_imports(harness: str) -> None:
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    local = {"harness_lib"}
    for root, dirs, files in os.walk(harness):
        dirs[:] = [x for x in dirs if x not in ("harness_lib", "__pycache__")]
        local.update(os.path.splitext(f)[0] for f in files if f.endswith(".py"))
        local.update(dirs)
    bad = []
    for root, dirs, files in os.walk(harness):
        dirs[:] = [x for x in dirs if x not in ("harness_lib", "__pycache__")]
        for f in files:
            if not f.endswith(".py"):
                continue
            p = os.path.join(root, f)
            src = open(p, encoding="utf-8", errors="replace").read()
            try:
                compile(src, p, "exec", dont_inherit=True)  # in memory: no .pyc written anywhere
            except (SyntaxError, ValueError) as e:
                err(f"{os.path.relpath(p, harness)} does not compile: {str(e)[:300]}")
                continue
            tree = ast.parse(src, p)
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module.split(".")[0]]
                for n in names:
                    if stdlib and n not in stdlib and n not in local:
                        bad.append(f"{os.path.relpath(p, harness)}:{node.lineno} imports '{n}'")
    for b in bad:
        err(f"non-stdlib import: {b} (the harness must be stdlib + harness_lib only)")
    if not bad:
        ok("all harness .py files compile; imports are stdlib / harness_lib / local")


def make_dummy(kind: str) -> str:
    d = tempfile.mkdtemp(prefix="selfcheck-dummy-")
    os.makedirs(os.path.join(d, "scripts"))
    for name in ("build", "test"):
        with open(os.path.join(d, "scripts", f"{name}.sh"), "w") as f:
            f.write("#!/usr/bin/env bash\nexit 0\n")
    with open(os.path.join(d, "scripts", "run.sh"), "w") as f:
        f.write("#!/usr/bin/env bash\necho 'dummy subject: does nothing' >&2\nexit 3\n")
    if kind == "http":   # harness_lib reads the port settings of an http subject from delivery.json
        with open(os.path.join(d, "delivery.json"), "w") as f:
            json.dump({"kind": "http", "http": {"port_env": "PORT", "default_port": 8080,
                                                "healthcheck_path": "/health"}}, f)
    return d


def run_script(harness: str, script: str, subject: str, out: str, timeout: float, env_extra: dict) -> tuple[int | None, float]:
    t0 = time.monotonic()
    try:
        p = subprocess.run(["bash", os.path.join(harness, script), subject, out], timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, **env_extra},
                           start_new_session=True)
        with open(os.path.join(out, f"{script}.log"), "wb") as f:
            f.write(p.stdout)
        return p.returncode, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return None, time.monotonic() - t0


def check_acceptance(path: str, label: str) -> dict | None:
    if not os.path.exists(path):
        err(f"[{label}] run_acceptance.sh did not write {path}")
        return None
    try:
        d = json.load(open(path))
    except ValueError as e:
        err(f"[{label}] acceptance.json is not valid JSON: {e}")
        return None
    for k in ("schema_version", "total", "passed", "failed", "errored", "skipped", "duration_s", "tests"):
        if k not in d:
            err(f"[{label}] acceptance.json lacks '{k}'")
    tests = d.get("tests") or []
    if isinstance(tests, list):
        counts = {s: sum(1 for t in tests if t.get("status") == s) for s in STATUSES}
        for s in STATUSES:
            if isinstance(d.get(s), int) and d[s] != counts[s]:
                err(f"[{label}] acceptance.json {s}={d[s]} but {counts[s]} tests have that status")
        for t in tests:
            if t.get("status") not in STATUSES:
                err(f"[{label}] test {t.get('id')} has status {t.get('status')!r}")
            bad_tags = set(t.get("tags") or []) - TAGS
            if bad_tags:
                err(f"[{label}] test {t.get('id')} has unknown tags {sorted(bad_tags)} (allowed: {sorted(TAGS)})")
            if not t.get("requirements"):
                warn(f"[{label}] test {t.get('id')} is not tagged with any requirement id")
    return d


def check_perf(path: str, label: str, dummy: bool) -> dict | None:
    if not os.path.exists(path):
        err(f"[{label}] run_perf.sh did not write {path}")
        return None
    try:
        d = json.load(open(path))
    except ValueError as e:
        err(f"[{label}] perf.json is not valid JSON: {e}")
        return None
    ms = d.get("metrics")
    if not isinstance(ms, list):
        err(f"[{label}] perf.json 'metrics' is not a list")
        return d
    names = [m.get("name") for m in ms]
    if len(set(names)) != len(names):
        err(f"[{label}] duplicate metric names in perf.json: {names}")
    kinds = {m.get("kind") for m in ms}
    if ms and not {"performance", "resource"} <= kinds:
        warn(f"[{label}] perf.json should have both 'performance' and 'resource' metrics (has {sorted(k for k in kinds if k)})")
    if not ms:
        err(f"[{label}] perf.json has no metrics (declare them up front so failures are still reported)")
    for m in ms:
        n = m.get("name")
        for k in ("name", "unit", "better", "kind", "description"):
            if not m.get(k):
                warn(f"[{label}] metric {n}: '{k}' missing/empty")
        if m.get("better") not in ("higher", "lower"):
            err(f"[{label}] metric {n}: better={m.get('better')!r} (higher|lower)")
        if m.get("kind") not in ("performance", "resource"):
            err(f"[{label}] metric {n}: kind={m.get('kind')!r} (performance|resource)")
        if m.get("value") is None and not m.get("error"):
            err(f"[{label}] metric {n}: value null without an 'error'")
        if dummy and m.get("value") is not None:
            err(f"[{label}] metric {n} was MEASURED against a do-nothing subject ({m['value']}): validate the "
                f"subject's output/exit code before timing (time_cli(validate=...), error-rate gate for http)")
    return d


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("harness", help="harness directory")
    ap.add_argument("--spec", default="SPEC.md")
    ap.add_argument("--kind", choices=["cli", "http"], help="override the kind parsed from SPEC.md")
    ap.add_argument("--subject", help="a reference subject (already built) to run the harness against")
    ap.add_argument("--adapter", help="open interface (harness/adapter_template.py): the reference's adapter.py")
    ap.add_argument("--timeout", type=float, default=1200.0, help="per script run (default 1200 s)")
    ap.add_argument("--perf-scale", default="0.05", help="HARNESS_PERF_SCALE for the dummy/reference perf run")
    ap.add_argument("--skip-perf", action="store_true")
    a = ap.parse_args(argv)
    h = os.path.abspath(a.harness)
    spec_reqs, kind = ([], None)
    if os.path.exists(a.spec):
        spec_reqs, kind = parse_spec(a.spec)
        ok(f"SPEC.md: {len(spec_reqs)} requirements, kind={kind}")
    else:
        warn(f"{a.spec} not found - requirement coverage not checked")
    kind = a.kind or kind or "cli"
    hidden = os.path.join(h, "HIDDEN.md")
    if os.path.isfile(hidden):
        spec_reqs = spec_reqs + parse_spec(hidden)[0]
        ok("HIDDEN.md: implied requirements included in the coverage check")
    if os.path.isfile(os.path.join(h, "adapter_template.py")):
        os.environ["HARNESS_ADAPTER"] = os.path.abspath(a.adapter or os.path.join(h, "adapter_template.py"))
        if a.subject and not a.adapter:
            err("open interface: --subject also needs --adapter")

    # 1. layout
    for f in ("HARNESS.md", "run_acceptance.sh", "run_perf.sh"):
        if not os.path.isfile(os.path.join(h, f)):
            err(f"missing harness/{f}")
    tests_dir = os.path.join(h, "tests")
    mods = sorted(f for f in os.listdir(tests_dir) if f.endswith(".py") and not f.startswith("_")) if os.path.isdir(tests_dir) else []
    if not mods:
        err("no test modules in harness/tests/ (files *.py not starting with '_')")
    if not os.path.isdir(os.path.join(h, "perf")):
        err("missing harness/perf/")
    lib = os.path.join(h, "harness_lib")
    here = os.path.dirname(os.path.abspath(__file__))
    ref = os.path.normpath(os.path.join(here, "..", "..", "..", "..", "agentic_dev", "harness_lib"))
    lib_parent = h
    if not os.path.isdir(lib):
        if os.path.isdir(ref):
            lib_parent = os.path.dirname(ref)   # specs keep no copy; the helper adds one at QA time
            ok("harness_lib: using agentic_dev/harness_lib (copied into the harness at QA time)")
        else:
            err("harness_lib not found (neither harness/harness_lib nor agentic_dev/harness_lib)")
    else:
        if os.path.isdir(ref) and os.path.abspath(ref) != os.path.abspath(lib):
            if tree_hash(ref) != tree_hash(lib):
                err("harness/harness_lib differs from the agentic_dev/harness_lib copy - never edit harness_lib, fix your tests instead")
            else:
                ok("harness_lib identical to the agentic_dev/harness_lib copy")
    for s in ("run_acceptance.sh", "run_perf.sh"):
        p = os.path.join(h, s)
        if os.path.isfile(p):
            r = subprocess.run(["bash", "-n", p], capture_output=True, text=True)
            if r.returncode:
                err(f"{s}: bash syntax error: {r.stderr.strip()[:300]}")
            txt = open(p).read()
            if re.search(r"^\s*set\s+-[a-z]*e", txt, re.M):
                warn(f"{s} uses `set -e`: make sure the fallback that writes the JSON still runs on failure")
    # 2. compile + imports
    check_imports(h)
    # 3. discovery
    env = {"PYTHONPATH": os.pathsep.join(dict.fromkeys([h, lib_parent]))
           + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
           "PYTHONDONTWRITEBYTECODE": "1"}
    listed = subprocess.run([sys.executable, "-m", "harness_lib.runner", "--tests", tests_dir, "--list"],
                            capture_output=True, text=True, env={**os.environ, **env}, cwd=h, timeout=120)
    if listed.returncode != 0:
        err("test discovery failed:\n" + (listed.stdout[-1500:] + listed.stderr[-1500:]).strip())
    else:
        ok("discovery: " + (listed.stdout.strip().splitlines() or ["?"])[-1])

    out_root = tempfile.mkdtemp(prefix="selfcheck-out-")
    # 4. dummy run
    dummy = make_dummy(kind)
    o = os.path.join(out_root, "dummy")
    os.makedirs(o)
    rc, dt = run_script(h, "run_acceptance.sh", dummy, o, a.timeout, env)
    if rc is None:
        err(f"[dummy] run_acceptance.sh timed out after {dt:.0f}s against a subject that exits immediately")
    acc = check_acceptance(os.path.join(o, "acceptance.json"), "dummy")
    if acc:
        passing = [t["id"] for t in acc.get("tests", []) if t.get("status") == "passed"]
        ok(f"[dummy] acceptance.json written in {dt:.1f}s: total={acc.get('total')} passed={acc.get('passed')} "
           f"failed={acc.get('failed')} errored={acc.get('errored')}")
        if passing:
            warn(f"[dummy] {len(passing)} test(s) PASS against a subject that does nothing - do they assert enough? "
                 f"{passing[:12]}")
        if dt > 300:
            warn(f"[dummy] acceptance took {dt:.0f}s against a do-nothing subject - per-test timeouts too long?")
    if not a.skip_perf:
        rc, dt = run_script(h, "run_perf.sh", dummy, o, a.timeout, {**env, "HARNESS_PERF_SCALE": a.perf_scale})
        if rc is None:
            err(f"[dummy] run_perf.sh timed out after {dt:.0f}s")
        pf = check_perf(os.path.join(o, "perf.json"), "dummy", dummy=True)
        if pf:
            ok(f"[dummy] perf.json written in {dt:.1f}s with {len(pf.get('metrics') or [])} metrics")
    # 5. reference subject
    ref_acc = None
    if a.subject:
        o = os.path.join(out_root, "reference")
        os.makedirs(o)
        rc, dt = run_script(h, "run_acceptance.sh", os.path.abspath(a.subject), o, a.timeout, env)
        ref_acc = check_acceptance(os.path.join(o, "acceptance.json"), "reference")
        if ref_acc:
            bad = [t for t in ref_acc.get("tests", []) if t.get("status") != "passed"]
            (warn if bad else ok)(f"[reference] {ref_acc.get('passed')}/{ref_acc.get('total')} passed in {dt:.1f}s")
            for t in bad[:25]:
                warn(f"[reference] {t['id']} {t['status']}: {str(t.get('message', ''))[:300]}")
            if dt > 600:
                warn(f"[reference] acceptance took {dt:.0f}s - keep it well under the configured timeout")
        if not a.skip_perf:
            rc, dt = run_script(h, "run_perf.sh", os.path.abspath(a.subject), o, a.timeout,
                                {**env, "HARNESS_PERF_SCALE": a.perf_scale})
            pf = check_perf(os.path.join(o, "perf.json"), "reference", dummy=False)
            if pf:
                missing = [m["name"] for m in pf.get("metrics", []) if m.get("value") is None]
                (warn if missing else ok)(f"[reference] perf in {dt:.1f}s at scale {a.perf_scale}; "
                                          f"unmeasured: {missing or 'none'}")
                for m in pf.get("metrics", []):
                    print(f"         {m.get('name')}: {m.get('value')} {m.get('unit')} {('ERROR ' + str(m.get('error'))[:150]) if m.get('error') else ''}")
    # 6. coverage
    acc_any = ref_acc or acc
    if spec_reqs and acc_any:
        ids = [i for i, _ in spec_reqs]
        per: dict[str, int] = {i: 0 for i in ids}
        for t in acc_any.get("tests", []):
            for r in t.get("requirements") or []:
                if r not in per:
                    err(f"test {t.get('id')} references {r!r}, which is not a requirement of SPEC.md")
                else:
                    per[r] += 1
        harness_md = open(os.path.join(h, "HARNESS.md")).read() if os.path.isfile(os.path.join(h, "HARNESS.md")) else ""
        for rid, prio in spec_reqs:
            if per.get(rid, 0) == 0:
                msg = f"{rid} ({prio}) has no acceptance test"
                if rid in harness_md:
                    print(f"info:  {msg} (HARNESS.md mentions it - perf / exploratory coverage)")
                else:
                    warn(msg + " and HARNESS.md does not say how it is covered")
        total = sum(per.values()) or 1
        for rid, n in per.items():
            if n / total > 0.35 and len(per) > 2:
                warn(f"{rid} carries {n}/{total} requirement tags - it dominates the pass rate; balance the suite")
        print("coverage: " + ", ".join(f"{r}={n}" for r, n in per.items()))
    shutil.rmtree(dummy, ignore_errors=True)
    print(f"\n{'FAILED' if errors else 'PASSED'}: {len(errors)} error(s), {len(warnings)} warning(s); outputs in {out_root}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
