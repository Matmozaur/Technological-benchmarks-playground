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
    hidden: list[Requirement] = field(default_factory=list)    # harness/HIDDEN.md: implied, QA only

    def requirement_ids(self) -> list[str]:
        return [r.id for r in self.requirements]

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "source": str(self.dir),
            "kind": self.kind,
            "requirements": [asdict(r) for r in self.requirements],
            "hidden_requirements": [asdict(r) for r in self.hidden],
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


def describe(markdown: str) -> dict:
    """The spec's task description for the report: `title` (the H1 line, without the
    leading `#`) and `overview` (the paragraphs between the H1 and the first `##`)."""
    title, overview, seen_h1 = "", [], False
    for line in markdown.splitlines():
        if line.startswith("# ") and not seen_h1:
            title, seen_h1 = line[2:].strip(), True
            continue
        if line.startswith("## "):
            break
        if seen_h1 or not line.startswith("#"):
            overview.append(line)
    paras = [" ".join(x.strip() for x in p.splitlines()).strip() for p in "\n".join(overview).split("\n\n")]
    # a fenced code block (an example line) becomes inline code: `...`
    paras = [f"`{p.strip('`').strip()}`" if p.startswith("```") and p.endswith("```") and len(p) > 6 else p
             for p in paras]
    return {"title": title, "overview": [p for p in paras if p]}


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

    hidden_md = d / "harness" / "HIDDEN.md"
    hidden = parse_requirements(hidden_md.read_text(encoding="utf-8")) if hidden_md.is_file() else []
    clash = {r.id for r in hidden} & {r.id for r in reqs}
    if clash:
        raise ValueError(f"{hidden_md}: ids already used in SPEC.md: {', '.join(sorted(clash))}")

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
        hidden=hidden,
    )


def freeze_spec(spec: Spec, dest: Path) -> Spec:
    """Copy the whole spec dir into the run (so later edits don't change a run)."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(spec.dir, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    frozen = load_spec(dest)
    frozen.name = spec.name
    return frozen
