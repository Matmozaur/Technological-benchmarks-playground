"""Technology profiles (docs/ARCHITECTURE.md §3.2).

A technology is any string the user passes with `--tech`. When
`technologies/<id>.toml` exists it supplies a label, neutral builder hints and
a doctor check; otherwise a generic technology
is synthesised (label = the argument, hints = "Implement it in <arg>.").
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import config, util

# Module-level so tests can point it at a temp dir.
TECHNOLOGIES_DIR: Path = config.TECHNOLOGIES_DIR

# Symbols that slugify() would otherwise drop, making e.g. "C", "C++" and "C#"
# collide on the same id.
_SYMBOLS = (("++", "pp"), ("+", "plus"), ("#", "sharp"))


@dataclass
class Technology:
    id: str
    label: str
    hints: str
    check: str
    has_profile: bool
    build_cache: tuple[str, ...] = ()   # globs left out of program size (build caches, intermediates)

    def to_json(self) -> dict:
        return {"id": self.id, "label": self.label, "has_profile": self.has_profile}


def tech_id(arg: str) -> str:
    """Filesystem-safe technology id: `"C++"` -> `"cpp"`, `"C#"` -> `"csharp"`,
    `"Python 3.12"` -> `"python-3.12"`."""
    s = arg.strip().lower()
    for sym, word in _SYMBOLS:
        s = s.replace(sym, word)
    return util.slugify(s)


def generic_technology(arg: str) -> Technology:
    label = arg.strip() or arg
    return Technology(
        id=tech_id(arg), label=label, hints=f"Implement it in {label}.",
        check="", has_profile=False,
    )


def load_profile(path: str | Path) -> Technology:
    """Load one `technologies/<id>.toml`. Raises ValueError on a malformed file."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"{path}: cannot read technology profile: {e}") from e
    stem_id = path.stem
    declared = str(data.get("id") or stem_id)
    if declared != stem_id:
        util.log(f"{path.name}: id {declared!r} differs from the file name; using {stem_id!r}",
                 prefix="technologies")
    for key in ("label", "hints", "check"):
        if key in data and not isinstance(data[key], str):
            raise ValueError(f"{path}: {key!r} must be a string")
    cache = data.get("build_cache", [])
    if not isinstance(cache, list) or not all(isinstance(x, str) for x in cache):
        raise ValueError(f"{path}: 'build_cache' must be a list of strings")
    return Technology(
        id=stem_id,
        label=str(data.get("label") or stem_id),
        hints=str(data.get("hints") or f"Implement it in {data.get('label') or stem_id}.").strip(),
        check=str(data.get("check") or "").strip(),
        has_profile=True,
        build_cache=tuple(cache),
    )


def _dir(directory: str | Path | None) -> Path:
    return Path(directory) if directory is not None else Path(TECHNOLOGIES_DIR)


def resolve_technology(arg: str, directory: str | Path | None = None) -> Technology:
    """Profile `<dir>/<tech_id(arg)>.toml` if it exists (an explicit path to a
    `.toml` file is accepted too), else a generic technology."""
    if not arg or not arg.strip():
        raise ValueError("empty technology name")
    p = Path(arg).expanduser()
    if p.suffix == ".toml" and p.is_file():
        return load_profile(p)
    profile = _dir(directory) / f"{tech_id(arg)}.toml"
    if profile.is_file():
        return load_profile(profile)
    return generic_technology(arg)


def technology_from_json(entry: dict, directory: str | Path | None = None) -> Technology:
    """Rebuild a Technology from a run.json `technologies[]` entry. Generic
    technologies keep their original label (and thus their hints)."""
    tid = str(entry["id"])
    if entry.get("has_profile", False):
        profile = _dir(directory) / f"{tid}.toml"
        if profile.is_file():
            return load_profile(profile)
        util.log(f"profile {profile} vanished since the run was created; using a generic profile",
                 prefix="technologies")
    label = str(entry.get("label") or tid)
    tech = generic_technology(label)
    tech.id = tid
    return tech


def list_profiles(directory: str | Path | None = None) -> list[Technology]:
    """Every valid profile in the technologies dir, sorted by id (bad files are skipped with a warning)."""
    d = _dir(directory)
    if not d.is_dir():
        return []
    out = []
    for path in sorted(d.glob("*.toml")):
        try:
            out.append(load_profile(path))
        except ValueError as e:
            util.log(f"skipping {e}", prefix="technologies")
    return out
