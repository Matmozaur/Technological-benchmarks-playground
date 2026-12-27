"""Small shared helpers: JSON io, templating, copying, LOC counting, git, logging."""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable

_print_lock = threading.Lock()


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def log(msg: str, prefix: str = "") -> None:
    """Thread-safe progress line on stderr."""
    stamp = _dt.datetime.now().strftime("%H:%M:%S")
    line = f"[{stamp}]{' [' + prefix + ']' if prefix else ''} {msg}"
    with _print_lock:
        print(line, file=sys.stderr, flush=True)


# --------------------------------------------------------------------- json io
def read_json(path: str | Path, default: Any = None) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path: str | Path, obj: Any) -> None:
    """Atomic JSON write (tmp file + rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------ templating
_PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def render(template: str, mapping: dict[str, Any]) -> str:
    """Replace {{KEY}} placeholders. Unknown placeholders are left untouched."""
    return _PLACEHOLDER.sub(
        lambda m: str(mapping[m.group(1)]) if m.group(1) in mapping else m.group(0), template
    )


def unresolved_placeholders(text: str) -> list[str]:
    return sorted(set(_PLACEHOLDER.findall(text)))


def render_file(src: str | Path, mapping: dict[str, Any]) -> str:
    return render(Path(src).read_text(encoding="utf-8"), mapping)


# --------------------------------------------------------------------- copying
IGNORE_ANY_DEPTH = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".gradle",
    ".pytest_cache", ".mypy_cache", ".ruff_cache",
}
IGNORE_TOP_LEVEL = {"target", "build", "dist", "out"}


def copy_tree(
    src: str | Path,
    dst: str | Path,
    *,
    ignore_any: Iterable[str] = (),
    ignore_top: Iterable[str] = (),
    rename_claude_md: bool = False,
    only: set[str] | None = None,
) -> None:
    """Copy `src` into `dst` (created; existing files overwritten).

    With `only`, nothing but these files (posix paths relative to `src`) is copied.

    `ignore_any` names are skipped at any depth, `ignore_top` only directly under
    `src`. With `rename_claude_md`, every CLAUDE.md becomes CLAUDE.builder.md so
    instructions written for one agent never load into another agent's context.
    Symlinks are copied as links; unreadable files are skipped.
    """
    src, dst = Path(src), Path(dst)
    ignore_any, ignore_top = set(ignore_any), set(ignore_top)
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        dirs[:] = [
            d for d in dirs
            if d not in ignore_any and not (rel == Path(".") and d in ignore_top)
        ]
        if only is not None:
            files = [n for n in files if in_delivery((rel / n).as_posix(), only)]
        target_dir = dst / rel
        if files or only is None:
            target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            if name in ignore_any or (rel == Path(".") and name in ignore_top):
                continue
            out_name = "CLAUDE.builder.md" if rename_claude_md and name == "CLAUDE.md" else name
            s, d = Path(root) / name, target_dir / out_name
            try:
                if s.is_symlink():
                    if d.exists() or d.is_symlink():
                        d.unlink()
                    d.symlink_to(os.readlink(s))
                else:
                    shutil.copy2(s, d)
            except OSError:
                continue


def copy_subject(src: str | Path, dst: str | Path) -> None:
    """Copy a delivered workspace for QA (see ARCHITECTURE.md §7): what a fresh checkout
    would hold. Files the builder's .gitignore names, such as installed dependencies in
    vendor/, stay behind, so scripts/build.sh has to fetch them itself."""
    Path(dst).mkdir(parents=True, exist_ok=True)
    copy_tree(
        src, dst,
        ignore_any=IGNORE_ANY_DEPTH | {".claude"},
        ignore_top=IGNORE_TOP_LEVEL,
        rename_claude_md=True,
        only=delivered_files(src),
    )


def delivered_files(ws: str | Path) -> set[str] | None:
    """Paths of a git workspace that are not ignored (committed or not); None without git.
    A nested repository is listed as its directory (see `in_delivery`). check_delivery.py
    in the bench-builder-delivery skill does the same."""
    if not (Path(ws) / ".git").exists():
        return None
    r = git(ws, "-c", "core.excludesFile=/dev/null", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return {f.rstrip("/") for f in r.stdout.split("\0") if f} if r.returncode == 0 else None


def in_delivery(rel: str, delivered: set[str]) -> bool:
    return rel in delivered or any(p.as_posix() in delivered for p in Path(rel).parents)


# ----------------------------------------------------------------- program size
SIZE_EXCLUDED_TOP = ("SPEC.md", "spec_assets")   # the spec copies every workspace gets


def program_size(root: str | Path, build_cache: Iterable[str] = ()) -> dict:
    """On-disk size of a rebuilt delivery: every regular file under `root` except `.git`
    (any depth), the spec copies and the paths matched by the technology's `build_cache`
    globs (relative to `root`, `**` for any depth). Symlinks are not followed and a
    hard-linked file counts once. Returns {"bytes", "mb", "files", "excluded"}."""
    root = Path(root)
    skip = {root / n for n in SIZE_EXCLUDED_TOP}
    for pat in build_cache:
        skip.update(root.glob(pat))
    seen: set[tuple[int, int]] = set()
    total = files = 0
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if n != ".git" and d / n not in skip]
        for n in filenames:
            f = d / n
            if f in skip:
                continue
            try:
                st = f.lstat()
            except OSError:
                continue
            if not f.is_symlink() and (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
                files += 1
    return {"bytes": total, "mb": round(total / 1_000_000, 2), "files": files,
            "excluded": [".git", *SIZE_EXCLUDED_TOP, *build_cache]}


# ----------------------------------------------------------------- LOC counting
SOURCE_EXTS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".kts",
    ".scala", ".cs", ".fs", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".rb", ".php",
    ".swift", ".m", ".ex", ".exs", ".erl", ".hs", ".ml", ".clj", ".zig", ".nim", ".dart",
    ".lua", ".jl", ".r", ".sh", ".bash", ".sql", ".mojo", ".v", ".cr", ".d", ".pl",
}
_TEST_HINT = re.compile(r"(^|[/_.\-])(tests?|spec|__tests__)([/_.\-]|$)", re.IGNORECASE)


def count_loc(root: str | Path) -> dict:
    """Count non-blank lines of source files (by extension), skipping vendored /
    generated directories. In a git workspace ignored files do not count, so whatever the
    builder's own .gitignore names (installed dependencies, build outputs) is left out.
    Returns {"files", "loc_total", "loc_by_ext", "test_files"}."""
    root = Path(root)
    tracked = delivered_files(root)
    by_ext: dict[str, int] = {}
    files = test_files = 0
    skip = IGNORE_ANY_DEPTH | {".claude", "spec_assets", "vendor"}
    for dirpath, dirs, names in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        dirs[:] = [d for d in dirs if d not in skip and not (rel == Path(".") and d in IGNORE_TOP_LEVEL)]
        for name in names:
            ext = Path(name).suffix.lower()
            if ext not in SOURCE_EXTS or (tracked is not None and not in_delivery((rel / name).as_posix(), tracked)):
                continue
            path = Path(dirpath) / name
            try:
                with open(path, encoding="utf-8", errors="ignore") as f:
                    n = sum(1 for line in f if line.strip())
            except OSError:
                continue
            files += 1
            by_ext[ext] = by_ext.get(ext, 0) + n
            if _TEST_HINT.search(str(rel / name)):
                test_files += 1
    return {
        "files": files,
        "loc_total": sum(by_ext.values()),
        "loc_by_ext": dict(sorted(by_ext.items(), key=lambda kv: -kv[1])),
        "test_files": test_files,
    }


# ------------------------------------------------------------------------- git
_GIT_ID = ["-c", "user.name=agentic-bench", "-c", "user.email=agentic-bench@localhost",
           "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]


def git(path: str | Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *_GIT_ID, "-C", str(path), *args],
        capture_output=True, text=True, check=check,
    )


# Build outputs / dependency caches never count as authored changes (written to
# .git/info/exclude, so they apply even when the delivery ships no .gitignore).
GIT_EXCLUDES = [
    "node_modules/", ".venv/", "venv/", "__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/",
    ".ruff_cache/", ".gradle/", "/target/", "/build/", "/dist/", "/out/", "bin/Debug/", "bin/Release/",
    "obj/", "*.class", "*.o", "*.obj", "cmake-build-*/", ".cache/",
]


def git_init_baseline(path: str | Path, message: str = "seed") -> None:
    """`git init` (if needed) and commit everything as a baseline."""
    path = Path(path)
    if not (path / ".git").exists():
        git(path, "init", "-q", "-b", "main")
    exclude = path / ".git" / "info" / "exclude"
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if "agentic-bench excludes" not in existing:
            with open(exclude, "a", encoding="utf-8") as f:
                f.write("\n# agentic-bench excludes\n" + "\n".join(GIT_EXCLUDES) + "\n")
    except OSError:
        pass
    git(path, "add", "-A")
    git(path, "commit", "-q", "--allow-empty", "-m", message)


def git_commit_all(path: str | Path, message: str) -> None:
    git(path, "add", "-A")
    git(path, "commit", "-q", "--allow-empty", "-m", message)


def git_diff_stats(path: str | Path) -> dict:
    """Uncommitted changes against HEAD, including untracked files."""
    git(path, "add", "-A", "--intent-to-add")
    shortstat = git(path, "diff", "--shortstat", "HEAD").stdout.strip()
    names = [n for n in git(path, "diff", "--name-only", "HEAD").stdout.splitlines() if n]
    ins = re.search(r"(\d+) insertion", shortstat)
    dels = re.search(r"(\d+) deletion", shortstat)
    return {
        "shortstat": shortstat,
        "files_changed": len(names),
        "insertions": int(ins.group(1)) if ins else 0,
        "deletions": int(dels.group(1)) if dels else 0,
        "files": names,
    }


# ------------------------------------------------------------------------ misc
_SLUG = re.compile(r"[^a-z0-9._-]+")


def slugify(text: str) -> str:
    """Filesystem-safe id: lowercase, [a-z0-9._-], no leading/trailing dashes."""
    s = _SLUG.sub("-", text.strip().lower()).strip("-.")
    return s or "x"


def truncate(text: str | None, limit: int = 4000) -> str:
    if not text:
        return ""
    return text if len(text) <= limit else text[: limit - 20] + "\n…[truncated]"
