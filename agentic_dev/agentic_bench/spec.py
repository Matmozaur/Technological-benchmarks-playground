"""Spec directory loading and requirement parsing (docs/ARCHITECTURE.md §3.1)."""
from __future__ import annotations

import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import SPECS_DIR

REQUIREMENT_RE = re.compile(
    r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*"
    r"(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:—–-]?\s*(?P<text>.+)$"
)
KIND_RE = re.compile(r"^\s*[-*]?\s*\**kind\**\s*[:=]\s*`?(?P<kind>cli|http)`?", re.IGNORECASE | re.MULTILINE)
PRIORITY_WEIGHT = {"MUST": 3, "SHOULD": 2, "MAY": 1}


@dataclass
class Requirement:
    id: str
    priority: str
    text: str


@dataclass
class Spec:
    name: str
    dir: Path
    spec_md: Path
    assets: Path | None
    harness: Path | None
    kind: str | None
    requirements: list[Requirement] = field(default_factory=list)

    def requirement_ids(self) -> list[str]:
        return [r.id for r in self.requirements]

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "source": str(self.dir),
            "kind": self.kind,
            "requirements": [asdict(r) for r in self.requirements],
        }


def parse_requirements(markdown: str) -> list[Requirement]:
    """Parse `- **FR-1** (MUST) text` lines. Duplicate ids keep the first occurrence."""
    seen: set[str] = set()
    out: list[Requirement] = []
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
        out.append(Requirement(m.group("id"), m.group("priority") or "MUST", m.group("text").strip()))
    return out


def parse_kind(markdown: str) -> str | None:
    m = KIND_RE.search(markdown)
    return m.group("kind").lower() if m else None


def resolve_spec_dir(arg: str | Path) -> Path:
    """Accept a path to a spec dir, a path to SPEC.md, or a bare name under specs/."""
    p = Path(arg).expanduser()
    if p.is_file() and p.name == "SPEC.md":
        p = p.parent
    if not p.exists() and (SPECS_DIR / str(arg)).exists():
        p = SPECS_DIR / str(arg)
    p = p.resolve()
    if not (p / "SPEC.md").is_file():
        raise FileNotFoundError(f"no SPEC.md in {p}")
    return p


def load_spec(arg: str | Path) -> Spec:
    d = resolve_spec_dir(arg)
    text = (d / "SPEC.md").read_text(encoding="utf-8")
    reqs = parse_requirements(text)
    if not reqs:
        raise ValueError(
            f"{d / 'SPEC.md'}: no requirement lines found; use the form "
            "'- **FR-1** (MUST) description' (see specs/README.md)"
        )

    if not (d / "harness" / "run_acceptance.sh").is_file() or not (d / "harness" / "run_perf.sh").is_file():
        raise ValueError(f"{d}: a spec must ship harness/run_acceptance.sh and harness/run_perf.sh "
                         "(see specs/README.md)")

    def opt(name: str) -> Path | None:
        p = d / name
        return p if p.exists() else None

    return Spec(
        name=d.name,
        dir=d,
        spec_md=d / "SPEC.md",
        assets=opt("assets"),
        harness=opt("harness"),
        kind=parse_kind(text),
        requirements=reqs,
    )


def freeze_spec(spec: Spec, dest: Path) -> Spec:
    """Copy the whole spec dir into the run (so later edits don't change a run)."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(spec.dir, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    frozen = load_spec(dest)
    frozen.name = spec.name
    return frozen
