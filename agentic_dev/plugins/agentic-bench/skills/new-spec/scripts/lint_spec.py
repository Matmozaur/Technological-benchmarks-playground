#!/usr/bin/env python3
"""Lint an agentic_bench spec directory (docs/ARCHITECTURE.md §3.1).

Usage:  python3 lint_spec.py <spec-dir | path/to/SPEC.md | name-under-specs/> [--json]

Run it from agentic_dev/ (or the repo root). It loads the spec with the
orchestrator's own parser (agentic_bench.spec) and adds format, testability
and leakage checks. Exit 1 when there is an ERROR, else 0. Standard library only.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

LOOSE_REQ_RE = re.compile(r"^\s*[-*]\s+(\*\*)?\s*[A-Za-z]{2,4}[-_ ]?\d+")
ANY_REQ_ID_RE = re.compile(r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*")
PREFIXES = {"FR", "NFR", "IR", "SR", "OR"}
VAGUE = ["fast", "quickly", "efficient", "efficiently", "user-friendly", "intuitive", "appropriate",
         "reasonable", "robust", "etc.", "as needed", "and/or", "if possible", "properly", "gracefully",
         "nice", "easy", "flexible", "scalable", "large", "small", "many"]
NUMBER_RE = re.compile(r"\d")


def find_agentic_dev() -> Path:
    here = Path(__file__).resolve()
    candidates = [Path.cwd(), Path.cwd() / "agentic_dev"]
    if len(here.parents) > 4:
        candidates.insert(0, here.parents[4])   # repo checkout: agentic_dev/plugins/agentic-bench/skills/new-spec/scripts
    for c in candidates:
        if (c / "agentic_bench" / "spec.py").is_file():
            return c
    raise SystemExit("cannot find agentic_dev/agentic_bench; run this from agentic_dev/ or the repo root")


def strip_code(md: str) -> list:
    out, in_code = [], False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        out.append("" if in_code else line)
    return out


def section(md: str, title_re: str) -> str:
    """Text of the first heading matching title_re until the next heading of the same or higher level."""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m and re.search(title_re, m.group(2), re.IGNORECASE):
            level = len(m.group(1))
            body = []
            for nxt in lines[i + 1:]:
                h = re.match(r"^(#{1,6})\s", nxt)
                if h and len(h.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body)
    return ""


def lint(spec_arg: str) -> dict:
    ad = find_agentic_dev()
    sys.path.insert(0, str(ad))
    from agentic_bench.spec import load_spec  # noqa: E402  (orchestrator parser = ground truth)

    errors, warnings, info = [], [], []
    try:
        spec = load_spec(spec_arg)
    except (FileNotFoundError, ValueError) as exc:
        return {"spec": spec_arg, "errors": [str(exc)], "warnings": [], "info": [], "requirements": []}

    d = spec.dir
    text = spec.spec_md.read_text(encoding="utf-8")
    lines = strip_code(text)

    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", d.name):
        warnings.append("spec directory name %r should be kebab-case (it becomes part of run ids)" % d.name)

    # -- interface
    interface = section(text, r"^interface\b")
    if not interface:
        errors.append("missing '## Interface' section")
    if spec.kind is None:
        errors.append("no kind found; add a line like '- **kind**: `cli`' (or `http`) in ## Interface")
    elif spec.kind == "http":
        if "/health" not in text:
            errors.append("kind http: SPEC.md must define GET /health returning 200 when ready")
        if not re.search(r"\b[1-5]\d\d\b", interface):
            warnings.append("kind http: ## Interface names no HTTP status codes")
        if "PORT" not in text:
            warnings.append("kind http: mention that the server listens on $PORT (default 8080) via scripts/run.sh")
    elif spec.kind == "cli":
        if not re.search(r"exit code", text, re.IGNORECASE):
            warnings.append("kind cli: no exit codes defined (add an 'Exit codes' table)")
        if not re.search(r"stdout|standard output", text, re.IGNORECASE):
            warnings.append("kind cli: output stream/format is not specified (stdout/stderr)")

    # -- requirement lines
    all_ids = [m.group("id") for m in (ANY_REQ_ID_RE.match(l) for l in lines) if m]
    for rid, n in Counter(all_ids).items():
        if n > 1:
            errors.append("requirement %s defined %d times (the parser keeps only the first)" % (rid, n))
    parsed = {r.id for r in spec.requirements}
    for no, line in enumerate(lines, 1):
        if LOOSE_REQ_RE.match(line) and not ANY_REQ_ID_RE.match(line):
            warnings.append("line %d looks like a requirement but will not parse: %r "
                            "(use '- **FR-1** (MUST) text')" % (no, line.strip()[:80]))
    raw_by_id = {}
    for line in lines:
        m = ANY_REQ_ID_RE.match(line)
        if m and m.group("id") not in raw_by_id:
            raw_by_id[m.group("id")] = line
    prio = Counter()
    prefixes = Counter()
    for r in spec.requirements:
        prefix = r.id.split("-")[0]
        prefixes[prefix] += 1
        prio[r.priority] += 1
        if prefix not in PREFIXES:
            warnings.append("%s: unknown prefix %r (use FR, NFR, IR, SR, OR)" % (r.id, prefix))
        if not re.search(r"\((MUST|SHOULD|MAY)\)", raw_by_id.get(r.id, "")):
            info.append("%s: no explicit priority; defaults to MUST" % r.id)
        low = r.text.lower()
        words = set(re.findall(r"[a-z]+(?:-[a-z]+)*", low))
        vague = [v for v in VAGUE if (v in words if v.replace("-", "").isalpha() else v in low)]
        if vague:
            warnings.append("%s: vague wording %s; make it black-box testable (numbers, exact formats, "
                            "named errors)" % (r.id, ", ".join(repr(v) for v in vague)))
        if prefix == "NFR" and not NUMBER_RE.search(r.text):
            info.append("%s: non-functional requirement without a number; make sure it is still "
                        "objectively checkable" % r.id)
        if len(r.text) < 25:
            warnings.append("%s: very short requirement text; is it precise enough to test?" % r.id)
    total = len(spec.requirements)
    if total < 5:
        warnings.append("only %d requirements; meaningful comparisons usually need 10+" % total)
    if total and prio["MUST"] == total:
        warnings.append("every requirement is MUST; use SHOULD/MAY to separate core from nice-to-have")
    if total and prio["MUST"] < total * 0.3:
        warnings.append("fewer than 30%% of requirements are MUST; the core contract may be underspecified")
    if not prefixes.get("NFR"):
        warnings.append("no NFR (performance/resource) requirement; the performance categories will have "
                        "little to measure")
    if not (prefixes.get("SR") or prefixes.get("IR")):
        info.append("no SR/IR requirement; consider input-validation/security and interface requirements")

    # -- assets
    spec_refs = set(re.findall(r"spec_assets/([\w./-]+)", text))
    bare_refs = set(re.findall(r"(?<![\w])assets/([\w./-]+)", text))
    for ref in sorted(spec_refs | bare_refs):
        ref = ref.rstrip(".")
        if ref and not (d / "assets" / ref).exists():
            errors.append("SPEC.md references %s but assets/%s does not exist in the spec dir" % (ref, ref))
    if bare_refs and not spec_refs:
        warnings.append("SPEC.md refers to assets/...; builders and QA see that directory as spec_assets/ "
                        "in their workspace, so use spec_assets/<file> in commands and examples")

    # -- hidden notes
    if spec.qa_notes is None:
        warnings.append("no qa_notes.md: QA gets no hidden edge cases, stress parameters or change request")
    else:
        notes = spec.qa_notes.read_text(encoding="utf-8")
        cr = section(notes, r"change request")
        if not cr.strip():
            warnings.append("qa_notes.md has no '## Change request' section; QA will invent one")
        if not section(notes, r"stress"):
            warnings.append("qa_notes.md has no stress section (sizes, concurrency, durations)")
        if not section(notes, r"edge"):
            info.append("qa_notes.md has no edge-case section")
        if re.search(r"qa[_ ]notes|hidden|change request|extensibility probe", text, re.IGNORECASE):
            errors.append("SPEC.md mentions QA-only material (qa_notes / hidden / change request); "
                          "builders must not know about it")
        tokens = set(re.findall(r"`((?:--|/)[A-Za-z][\w\-/{}:]*)", cr))
        leaked = sorted(t for t in tokens if t in text)
        if leaked:
            warnings.append("change-request tokens already appear in SPEC.md: %s; the probe should ask for "
                            "something the spec does not already require" % ", ".join(leaked))
        notes_lines = {l.strip() for l in notes.splitlines() if len(l.strip()) > 40}
        dup = [l for l in notes_lines if l in text]
        if dup:
            errors.append("%d line(s) of qa_notes.md appear verbatim in SPEC.md (leak), e.g. %r"
                          % (len(dup), dup[0][:80]))
    if spec.harness is not None:
        info.append("spec ships harness/: QA phase A (plan) will be skipped unless --regenerate-harness")
        if not (spec.harness / "run_acceptance.sh").is_file():
            errors.append("harness/ exists but harness/run_acceptance.sh is missing")

    return {
        "spec": str(d), "kind": spec.kind, "errors": errors, "warnings": warnings, "info": info,
        "priorities": dict(prio), "prefixes": dict(prefixes),
        "requirements": [{"id": r.id, "priority": r.priority, "text": r.text} for r in spec.requirements],
    }


def main(argv) -> int:
    if not argv or "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0 if argv else 2
    args = [a for a in argv if not a.startswith("--")]
    res = lint(args[0])
    if "--json" in argv:
        print(json.dumps(res, indent=2))
    else:
        print("spec: %s  kind: %s  requirements: %d  priorities: %s  prefixes: %s" % (
            res["spec"], res.get("kind"), len(res["requirements"]), res.get("priorities", {}),
            res.get("prefixes", {})))
        for level in ("errors", "warnings", "info"):
            for msg in res[level]:
                print("%-7s %s" % (level[:-1].upper() if level != "info" else "INFO", msg))
        print("%d error(s), %d warning(s)" % (len(res["errors"]), len(res["warnings"])))
    return 1 if res["errors"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
