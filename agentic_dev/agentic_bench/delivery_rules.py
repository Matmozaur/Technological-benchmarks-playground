"""Delivery-contract validation shared by the Stop hook and the delivery-contract skill.

Single source of truth for the rules of docs/ARCHITECTURE.md §5.1 as seen from
inside a builder workspace. Standard library only; must run on any Python >= 3.8
found in the sandbox (no third-party imports, no 3.10+ syntax at runtime).

Entry points:
    check_workspace(path) -> Result(problems, warnings)
        problems  -> the contract is NOT met (the Stop hook blocks on these)
        warnings  -> worth fixing, never blocking
    parse_requirements(markdown) -> [(id, priority, text)]  (same regex as agentic_bench/spec.py)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# Keep these two regexes identical to agentic_dev/agentic_bench/spec.py.
REQUIREMENT_RE = re.compile(
    r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*"
    r"(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:—–-]?\s*(?P<text>.+)$"
)
KIND_RE = re.compile(
    r"^\s*[-*]?\s*\**kind\**\s*[:=]\s*`?(?P<kind>cli|http)`?", re.IGNORECASE | re.MULTILINE
)

REQUIRED_KEYS = ("kind", "build", "test", "run")
SCRIPT_KEYS = ("setup", "build", "test", "run")      # setup is optional (may be null)
VALID_KINDS = ("cli", "http")
REQUIREMENT_STATUSES = ("done", "partial", "not_done")
MIN_DOC_BYTES = 200


class Result:
    def __init__(self) -> None:
        self.problems = []  # type: list[str]
        self.warnings = []  # type: list[str]
        # Subset of `problems` that the Stop hook enforces (the builder should fix them)
        # but that do not invalidate a delivery for the orchestrator: documentation gaps.
        # The orchestrator records them as warnings; QA grades them under `operability`.
        self.soft_problems = []  # type: list[str]

    def soft(self, msg: str) -> None:
        self.problems.append(msg)
        self.soft_problems.append(msg)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_json(self) -> dict:
        return {"ok": self.ok, "problems": list(self.problems), "warnings": list(self.warnings),
                "soft_problems": list(self.soft_problems)}


# ----------------------------------------------------------------- spec parsing
def parse_requirements(markdown: str) -> list:
    """Return [(id, priority, text)] for `- **FR-1** (MUST) text` lines outside code fences.
    Duplicate ids keep the first occurrence (same behaviour as agentic_bench/spec.py)."""
    seen = set()
    out = []
    in_code = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = REQUIREMENT_RE.match(line)
        if not m or m.group("id") in seen:
            continue
        seen.add(m.group("id"))
        out.append((m.group("id"), m.group("priority") or "MUST", m.group("text").strip()))
    return out


def parse_kind(markdown: str):
    m = KIND_RE.search(markdown)
    return m.group("kind").lower() if m else None


def id_pattern(req_id: str):
    """Regex matching the exact requirement id as a token: FR-1 does not match FR-10,
    FR-1.2 or NFR-1."""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(req_id) + r"(?![0-9])(?!\.[0-9])")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# ------------------------------------------------------------------ validation
def _check_script(ws: Path, key: str, value, res: Result, optional: bool) -> None:
    if value is None or value == "":
        if not optional:
            res.problems.append("delivery.json: '%s' is empty; it must name a script, e.g. \"scripts/%s.sh\""
                                % (key, key))
        return
    if not isinstance(value, str):
        res.problems.append("delivery.json: '%s' must be a string path relative to the workspace (got %s)"
                            % (key, type(value).__name__))
        return
    if Path(value).is_absolute():
        res.problems.append("delivery.json: '%s' must be a path relative to the workspace root, not %r"
                            % (key, value))
        return
    target = ws / value
    if not target.is_file():
        res.problems.append("delivery.json: '%s' references %r, which does not exist" % (key, value))
        return
    try:
        target.resolve().relative_to(ws.resolve())
    except ValueError:
        res.problems.append("delivery.json: '%s' points outside the workspace: %r" % (key, value))
        return
    text = read_text(target)
    if not text.strip():
        res.problems.append("%s (delivery.json '%s') is empty" % (value, key))
    elif key != "setup" and "dirname" not in text and "BASH_SOURCE" not in text:
        res.warnings.append("%s does not seem to cd relative to its own location "
                            "(e.g. cd \"$(dirname \"$0\")/..\"); QA runs it from a copy of the workspace"
                            % value)


def _check_doc(ws: Path, name: str, res: Result) -> str:
    p = ws / name
    if not p.is_file():
        res.problems.append("%s is missing" % name)
        return ""
    size = p.stat().st_size
    if size <= MIN_DOC_BYTES:
        res.soft("%s is only %d bytes; it must be a real document (> %d bytes)"
                 % (name, size, MIN_DOC_BYTES))
    return read_text(p)


def check_workspace(workspace) -> Result:
    """Validate the delivery contract (ARCHITECTURE §5.1) in `workspace`."""
    ws = Path(workspace)
    res = Result()
    if not ws.is_dir():
        res.problems.append("workspace %s does not exist" % ws)
        return res

    spec_text = read_text(ws / "SPEC.md")
    spec_kind = parse_kind(spec_text) if spec_text else None
    requirements = parse_requirements(spec_text) if spec_text else []
    if not spec_text:
        res.warnings.append("SPEC.md not found in the workspace; requirement and kind checks skipped")

    # -- delivery.json
    delivery = None
    dj = ws / "delivery.json"
    if not dj.is_file():
        res.problems.append("delivery.json is missing (see the delivery-contract skill for the exact format)")
    else:
        try:
            delivery = json.loads(dj.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            res.problems.append("delivery.json is not valid JSON: %s" % exc)
        if delivery is not None and not isinstance(delivery, dict):
            res.problems.append("delivery.json must contain a JSON object")
            delivery = None

    if delivery is not None:
        for key in REQUIRED_KEYS:
            if key not in delivery:
                res.problems.append("delivery.json: required key '%s' is missing" % key)
        kind = delivery.get("kind")
        if "kind" in delivery and kind not in VALID_KINDS:
            res.problems.append("delivery.json: 'kind' must be \"cli\" or \"http\" (got %r)" % (kind,))
        elif spec_kind and kind in VALID_KINDS and kind != spec_kind:
            res.problems.append("delivery.json: kind %r does not match the SPEC.md ## Interface kind %r"
                                % (kind, spec_kind))
        for key in SCRIPT_KEYS:
            if key in delivery:
                _check_script(ws, key, delivery.get(key), res, optional=(key == "setup"))
        if kind == "http":
            http = delivery.get("http")
            if not isinstance(http, dict):
                res.problems.append("delivery.json: kind is \"http\" so an 'http' object is required, e.g. "
                                    "{\"port_env\": \"PORT\", \"default_port\": 8080, "
                                    "\"healthcheck_path\": \"/health\"}")
            else:
                for k in ("port_env", "default_port", "healthcheck_path"):
                    if k not in http:
                        res.warnings.append("delivery.json: http.%s is not set" % k)
        if "schema_version" not in delivery:
            res.warnings.append("delivery.json: 'schema_version' is not set (use \"1.0\")")
        if not delivery.get("technology"):
            res.warnings.append("delivery.json: 'technology' is not set")
        reqs = delivery.get("requirements")
        if reqs is None:
            res.warnings.append("delivery.json: 'requirements' map (ID -> done|partial|not_done) is missing")
        elif not isinstance(reqs, dict):
            res.warnings.append("delivery.json: 'requirements' must be an object mapping ID -> status")
        else:
            bad = sorted(k for k, v in reqs.items() if v not in REQUIREMENT_STATUSES)
            if bad:
                res.warnings.append("delivery.json: invalid requirement status for %s (use done|partial|not_done)"
                                    % ", ".join(bad))
            missing = [r[0] for r in requirements if r[0] not in reqs]
            if missing:
                res.warnings.append("delivery.json: 'requirements' has no entry for %s" % ", ".join(missing))
        for key in ("known_limitations", "extensions_used"):
            if key in delivery and not isinstance(delivery[key], list):
                res.warnings.append("delivery.json: '%s' must be a list of strings" % key)

    # -- documents
    _check_doc(ws, "README.md", res)
    delivery_md = _check_doc(ws, "DELIVERY.md", res)
    if delivery_md and requirements:
        missing = [r[0] for r in requirements if not id_pattern(r[0]).search(delivery_md)]
        if missing:
            res.soft("DELIVERY.md does not mention requirement(s) %s; every SPEC.md requirement ID "
                     "needs a checklist row (status + where implemented/tested)" % ", ".join(missing))
    if (ws / "PLAN.md").is_file() and not (ws / "EXTENSIONS.md").is_file():
        res.warnings.append("EXTENSIONS.md is missing (write 'none' if you added no tooling)")
    return res


def format_result(res: Result) -> str:
    lines = []
    if res.problems:
        n = len(res.problems)
        lines.append("Delivery contract NOT met (%d problem%s):" % (n, "" if n == 1 else "s"))
        lines.extend("  - " + p for p in res.problems)
    else:
        lines.append("Delivery contract met.")
    if res.warnings:
        lines.append("Warnings (%d, not blocking):" % len(res.warnings))
        lines.extend("  - " + w for w in res.warnings)
    return "\n".join(lines)
