#!/usr/bin/env python3
"""Copy the benchmark-suite template skeleton into a new suite directory.

    python3 scaffold.py <suite-path> [--title TITLE] [--description TEXT] [--root REPO]

<suite-path> is relative to the repo root, e.g. `rest_api`, `orm`, `db/relational`.
Placeholders {{SUITE}}, {{SUITE_NAME}}, {{TITLE}} and {{DESCRIPTION}} are replaced;
`dot.<name>` files become `.<name>`. Refuses to write into a non-empty directory.
Prints the files it created. Stdlib only.
"""
import argparse
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATES = os.path.join(HERE, "templates")
DEFAULT_ROOT = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SUITE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*$")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("suite", help="suite path relative to the repo root, e.g. db/relational")
    ap.add_argument("--title", help="human-readable title (default: derived from the path)")
    ap.add_argument("--description", default="", help="one-paragraph purpose statement")
    ap.add_argument("--root", default=DEFAULT_ROOT, help="repo root (default: this repo)")
    a = ap.parse_args()

    suite = a.suite.strip("/")
    if not SUITE_RE.match(suite):
        sys.exit(f"invalid suite path {a.suite!r}: use lowercase [a-z0-9_-] segments, e.g. db/relational")
    root = os.path.realpath(a.root)
    target = os.path.realpath(os.path.join(root, suite))
    if os.path.commonpath([root, target]) != root:
        sys.exit("suite path escapes the repo root")
    if os.path.isdir(target) and os.listdir(target):
        sys.exit(f"{target} already exists and is not empty; refusing to overwrite")

    name = suite.rsplit("/", 1)[-1]
    title = a.title or " ".join(w.upper() if len(w) <= 3 else w.capitalize()
                                for w in re.split(r"[_/-]", suite))
    description = a.description or f"Comparison of technologies for {title}."
    subs = {"{{SUITE}}": suite, "{{SUITE_NAME}}": name, "{{TITLE}}": title,
            "{{DESCRIPTION}}": description}

    created = []
    for dirpath, dirnames, filenames in os.walk(TEMPLATES):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        rel_dir = os.path.relpath(dirpath, TEMPLATES)
        for fn in sorted(filenames):
            if fn.endswith(".pyc"):
                continue
            out_name = "." + fn[len("dot."):] if fn.startswith("dot.") else fn
            src = os.path.join(dirpath, fn)
            dst = os.path.normpath(os.path.join(target, rel_dir, out_name))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(src, encoding="utf-8") as f:
                text = f.read()
            for k, v in subs.items():
                text = text.replace(k, v)
            with open(dst, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            shutil.copymode(src, dst)
            created.append(os.path.relpath(dst, root))
    print(f"Scaffolded {suite} ({title}) in {target}:")
    for c in sorted(created):
        print("  " + c)
    leftovers = [c for c in created if "{{" in open(os.path.join(root, c), encoding="utf-8").read()]
    if leftovers:
        print("WARNING: unreplaced placeholders in: " + ", ".join(leftovers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
