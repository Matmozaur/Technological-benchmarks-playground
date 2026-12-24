#!/usr/bin/env python3
"""Requirement traceability matrix for an agentic_bench workspace.

Parses the requirement lines of SPEC.md (`- **FR-1** (MUST) text`, same regex as
the orchestrator) and searches the workspace for every requirement ID:

  code   - non-test source files that mention the ID (e.g. `// FR-1: ...`)
  tests  - test files that mention the ID (canonical `FR-1`, or `fr_1` / `FR_1`
           inside identifiers such as `test_fr_1_reads_stdin`)
  DELIVERY.md / delivery.json status

Usage:
  python3 req_matrix.py [WORKSPACE]                 coverage table (default)
  python3 req_matrix.py [WORKSPACE] --markdown      DELIVERY.md checklist skeleton (paste, then edit)
  python3 req_matrix.py [WORKSPACE] --json          machine-readable
  python3 req_matrix.py [WORKSPACE] --fail-on-gaps  exit 1 if any ID lacks code, tests or a DELIVERY.md row

Standard library only.
"""
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # plugin dir may be read-only; keep it clean

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PLUGIN_ROOT / "hooks"))

from delivery_rules import id_pattern, parse_requirements, read_text  # noqa: E402

SKIP_DIRS = {".git", ".claude", "node_modules", ".venv", "venv", "__pycache__", ".gradle",
             ".pytest_cache", ".mypy_cache", ".ruff_cache", "target", "build", "dist", "out",
             ".idea", ".vscode", "vendor", ".cache", "spec_assets", ".tox", "coverage", ".next"}
SKIP_FILES = {"SPEC.md", "DELIVERY.md", "delivery.json", "PLAN.md", "EXTENSIONS.md", "CLAUDE.md"}
DOC_EXTS = {".md", ".txt", ".rst", ".adoc"}
BINARY_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".tar", ".jar",
               ".class", ".o", ".a", ".so", ".dll", ".exe", ".bin", ".wasm", ".pyc", ".lock"}
MAX_FILE_BYTES = 2 * 1024 * 1024
TEST_DIR_NAMES = {"test", "tests", "spec", "specs", "__tests__", "testing", "it", "e2e", "integration"}
TEST_FILE_RE = re.compile(
    r"(^test_|_test\.|\.test\.|\.spec\.|_spec\.|Test\.|Tests\.|Spec\.|^test\.|_tests\.|-test\.)"
)


def is_test_file(rel: Path) -> bool:
    if any(part.lower() in TEST_DIR_NAMES for part in rel.parts[:-1]):
        return True
    return bool(TEST_FILE_RE.search(rel.name))


def iter_files(ws: Path):
    for root, dirs, files in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            p = Path(root) / name
            rel = p.relative_to(ws)
            if len(rel.parts) == 1 and name in SKIP_FILES:
                continue
            if p.suffix.lower() in BINARY_EXTS:
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
                data = p.read_bytes()
            except OSError:
                continue
            if b"\0" in data[:8192]:
                continue
            yield rel, data.decode("utf-8", errors="replace")


def ident_pattern(req_id: str):
    """`FR-1` -> matches fr_1 / FR_1 inside identifiers (test_fr_1_reads_stdin)."""
    ident = re.escape(req_id.replace("-", "_").replace(".", "_"))
    return re.compile(r"(?<![A-Za-z0-9])" + ident + r"(?![0-9])", re.IGNORECASE)


def build_matrix(ws: Path) -> dict:
    spec_text = read_text(ws / "SPEC.md")
    if not spec_text:
        raise SystemExit("no SPEC.md in %s" % ws)
    reqs = parse_requirements(spec_text)
    delivery_md = read_text(ws / "DELIVERY.md")
    try:
        delivery = json.loads(read_text(ws / "delivery.json") or "{}")
    except ValueError:
        delivery = {}
    statuses = delivery.get("requirements") if isinstance(delivery, dict) else None
    if not isinstance(statuses, dict):
        statuses = {}

    patterns = {rid: (id_pattern(rid), ident_pattern(rid)) for rid, _, _ in reqs}
    hits = {rid: {"code": [], "tests": [], "docs": []} for rid, _, _ in reqs}
    for rel, text in iter_files(ws):
        lines = text.splitlines()
        is_doc = rel.suffix.lower() in DOC_EXTS
        bucket = "docs" if is_doc else ("tests" if is_test_file(rel) else "code")
        for rid, (canon, ident) in patterns.items():
            for i, line in enumerate(lines, 1):
                if canon.search(line) or (bucket == "tests" and ident.search(line)):
                    hits[rid][bucket].append("%s:%d" % (rel.as_posix(), i))
    rows = []
    for rid, prio, text in reqs:
        h = hits[rid]
        rows.append({
            "id": rid, "priority": prio, "text": text,
            "code": h["code"], "tests": h["tests"], "docs": h["docs"],
            "in_delivery_md": bool(delivery_md and id_pattern(rid).search(delivery_md)),
            "status": statuses.get(rid),
        })
    return {"workspace": str(ws), "requirements": rows}


def _refs(refs, n=3) -> str:
    if not refs:
        return "-"
    shown = ", ".join(refs[:n])
    return shown + (" (+%d)" % (len(refs) - n) if len(refs) > n else "")


def print_table(matrix: dict) -> None:
    rows = matrix["requirements"]
    print("%-8s %-6s %-9s %-4s %-5s %-5s  %s" % ("ID", "PRIO", "STATUS", "DLV", "CODE", "TESTS", "first refs"))
    for r in rows:
        print("%-8s %-6s %-9s %-4s %-5d %-5d  code: %s | tests: %s" % (
            r["id"], r["priority"], r["status"] or "?", "yes" if r["in_delivery_md"] else "NO",
            len(r["code"]), len(r["tests"]), _refs(r["code"], 2), _refs(r["tests"], 2)))
    gaps = gap_list(matrix)
    print()
    print("%d requirements; %d without code refs, %d without test refs, %d missing from DELIVERY.md, "
          "%d without delivery.json status" % (
              len(rows), sum(1 for r in rows if not r["code"]), sum(1 for r in rows if not r["tests"]),
              sum(1 for r in rows if not r["in_delivery_md"]), sum(1 for r in rows if not r["status"])))
    if gaps:
        print("Gaps:")
        for g in gaps:
            print("  - " + g)


def print_markdown(matrix: dict) -> None:
    print("## Requirements checklist\n")
    print("| ID | Priority | Status | Implemented in | Tested by | Notes |")
    print("| -- | -------- | ------ | -------------- | --------- | ----- |")
    for r in matrix["requirements"]:
        status = r["status"] or "TODO(done|partial|not_done)"
        print("| %s | %s | %s | %s | %s | %s |" % (
            r["id"], r["priority"], status, _refs(r["code"]), _refs(r["tests"]),
            r["text"].replace("|", "\\|")[:80]))


def gap_list(matrix: dict) -> list:
    out = []
    for r in matrix["requirements"]:
        missing = []
        if not r["code"]:
            missing.append("no code reference")
        if not r["tests"]:
            missing.append("no test reference")
        if not r["in_delivery_md"]:
            missing.append("not in DELIVERY.md")
        if not r["status"]:
            missing.append("no delivery.json status")
        if missing:
            out.append("%s (%s): %s" % (r["id"], r["priority"], ", ".join(missing)))
    return out


def main(argv) -> int:
    if "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0
    args = [a for a in argv if not a.startswith("--")]
    ws = Path(args[0] if args else ".").resolve()
    matrix = build_matrix(ws)
    if "--json" in argv:
        print(json.dumps(dict(matrix, gaps=gap_list(matrix)), indent=2))
    elif "--markdown" in argv:
        print_markdown(matrix)
    else:
        print_table(matrix)
    if "--fail-on-gaps" in argv and any(
            not r["code"] or not r["tests"] or not r["in_delivery_md"] for r in matrix["requirements"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
