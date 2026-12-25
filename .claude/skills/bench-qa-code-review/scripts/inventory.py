#!/usr/bin/env python3
"""Read-only inventory of a delivered code base for the QA code review.

    python3 inventory.py subject --spec SPEC.md --out evidence/code-reviewer/inventory.json

Reports (JSON to --out or stdout, plus a short text summary on stderr):
  files / loc         per language: files, non-blank LOC, comment-ish lines; largest files
  tests               test files, test-case count (per-ecosystem regexes), assertion-like calls
  requirement_refs    requirement ids (FR-1, NFR-2, ...) referenced in tests and in source;
                      with --spec: ids from SPEC.md that no test mentions
  dependencies        manifests found, declared dependency counts, unpinned versions, lockfiles
  markers             TODO/FIXME/HACK/XXX counts with locations
  risky_patterns      cross-language list of security / error-handling smells with file:line
                      (candidates to READ, not verdicts - many are fine in context)
Never writes into the inspected directory. Stdlib only (tomllib on Python >= 3.11).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".gradle", ".mypy_cache", ".pytest_cache",
             ".ruff_cache", ".tox", ".idea", ".vscode", ".dart_tool", ".build", "_build", "deps", "zig-cache",
             "zig-out", ".zig-cache", "obj", ".next", ".nuxt", "coverage", ".cache", "vendor", ".cargo", ".stack-work",
             "dist-newstyle", "elm-stuff", ".bundle", ".pnpm-store", ".yarn"}
SKIP_TOP = {"target", "build", "dist", "out", "bin"}
LANG = {
    ".py": "python", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript",
    ".tsx": "typescript", ".cs": "csharp", ".fs": "fsharp", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp",
    ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".rb": "ruby", ".php": "php", ".ex": "elixir", ".exs": "elixir",
    ".erl": "erlang", ".swift": "swift", ".zig": "zig", ".hs": "haskell", ".ml": "ocaml", ".dart": "dart",
    ".lua": "lua", ".pl": "perl", ".clj": "clojure", ".nim": "nim", ".cr": "crystal", ".jl": "julia", ".r": "r",
    ".sh": "shell", ".bash": "shell", ".bats": "shell", ".ps1": "powershell", ".sql": "sql", ".v": "v", ".d": "d",
    ".odin": "odin", ".gleam": "gleam", ".mojo": "mojo", ".f90": "fortran", ".pas": "pascal", ".cob": "cobol",
}
COMMENT_PREFIX = ("#", "//", "/*", "*", "--", ";", "%", "(*")
TEST_FILE_RX = re.compile(
    r"(^|/)(tests?|spec|specs|__tests__|testing|test_?suite)/|(^|/)test_[^/]+$|_test\.[a-z]+$|_spec\.[a-z]+$|"
    r"\.(test|spec)\.[a-z]+$|Tests?\.(java|kt|cs|swift|scala)$|(^|/)[^/]*Spec\.(scala|groovy|kt)$|\.bats$", re.I)
TEST_CASE_RX = re.compile(
    r"^\s*(?:async\s+)?def\s+test\w*\s*\(|"                    # python / unittest / pytest
    r"^\s*func\s+(?:Test|Fuzz|Example)\w*\s*\(|"              # go
    r"#\[(?:\w+::)?test\]|#\[rstest\]|#\[quickcheck\]|"        # rust
    r"@(?:Test|ParameterizedTest|RepeatedTest|TestFactory)\b|"  # java / kotlin
    r"^\s*(?:it|test)(?:\.each\s*\(.*\))?\s*\(\s*['\"`]|"      # js / ts
    r"\[(?:Fact|Theory|Test|TestMethod|TestCase)\b|"           # c#
    r"^\s*(?:it|specify)\s+['\"]|^\s*test\s+['\"]|"            # ruby / elixir / zig-ish
    r"function\s+test\w*\s*\(|"                                # php
    r"\bTEST(?:_F|_P|_CASE)?\s*\(|"                            # gtest / catch2
    r"^\s*func\s+test\w*\s*\(|"                                # swift XCTest
    r"^test\s+\"|"                                             # zig
    r"\btestCase\s+\"|"                                        # haskell
    r"^@test\s+\"", re.M)                                      # bats
ASSERT_RX = re.compile(
    r"\bassert\w*\b|\bexpect\s*\(|\bAssert\.|assert_eq!|assert_ne!|assert!|\brequire\.\w+|\bt\.(?:Error|Fatal)f?\b|"
    r"\.should\b|\btoBe\w*\(|\btoEqual\(|\bREQUIRE\(|\bCHECK\(|\bEXPECT_\w+|\bASSERT_\w+|XCTAssert\w*|"
    r"\bshouldBe\b|\btry testing\.expect", re.M)
REQ_RX = re.compile(r"\b(?:FR|NFR|IR|SR|OR)-\d+(?:\.\d+)?\b")
SPEC_REQ_RX = re.compile(
    r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:\u2014\u2013-]?\s*(?P<text>.+)$")
MARKER_RX = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
RISKY = [
    ("dynamic_eval", re.compile(r"\beval\s*\(|\bexec\s*\(|new\s+Function\s*\(|\bvm\.runIn")),
    ("shell_exec", re.compile(r"os\.system\s*\(|shell\s*=\s*True|child_process|\bexecSync\s*\(|Runtime\.getRuntime\(\)\.exec|"
                              r"ProcessBuilder\s*\(|exec\.Command\s*\(\s*\"(?:sh|bash)\"|std::process::Command::new\(\"(?:sh|bash)\"|"
                              r"\bsystem\s*\(|\bpopen\s*\(|`[^`]*\$\{")),
    ("unsafe_deserialization", re.compile(r"pickle\.loads?|yaml\.load\s*\((?![^)]*SafeLoader)|ObjectInputStream|"
                                          r"BinaryFormatter|Marshal\.load|unserialize\s*\(")),
    ("sql_string_building", re.compile(r"(?:execute|query|exec)\s*\(\s*f?[\"'](?:select|insert|update|delete)\b[^\"']*[\"']\s*(?:\+|%|\.format)|"
                                       r"[\"'](?:select|insert|update|delete)\s[^\"']*[\"']\s*\+\s*\w|"
                                       r"f[\"'](?:select|insert|update|delete)\s[^\"']*\{", re.I)),
    ("unbounded_read", re.compile(r"\.read\(\)\s*$|readAllBytes\(|ReadAll\(|read_to_end\(|read_to_string\(|readFileSync\(|"
                                  r"File\.ReadAll\w+\(|slurp\b|io\.ReadAll|\.readlines\(\)", re.M)),
    ("weak_crypto_or_random", re.compile(r"\bmd5\b|\bsha1\b|Math\.random\(\)|\brand\(\)|java\.util\.Random\b", re.I)),
    ("hardcoded_secret", re.compile(r"(?i)(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[\"'][^\"'\s]{6,}[\"']|"
                                    r"AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("tls_verification_off", re.compile(r"verify\s*=\s*False|InsecureSkipVerify\s*:\s*true|rejectUnauthorized\s*:\s*false|"
                                        r"danger_accept_invalid_certs")),
    ("unsafe_memory", re.compile(r"\bunsafe\s*\{|\bstrcpy\s*\(|\bstrcat\s*\(|\bsprintf\s*\(|\bgets\s*\(|\bmemcpy\s*\(|"
                                 r"\bUnsafe\.|unsafe\.Pointer|\bfixed\s*\(")),
    ("swallowed_errors", re.compile(r"except\s*(?:Exception)?\s*:\s*(?:pass|\.\.\.)\s*$|catch\s*\([^)]*\)\s*\{\s*\}|"
                                    r"^\s*_\s*=\s*\w+[\w.]*\(.*\)\s*$|\.catch\s*\(\s*\(\s*\)\s*=>\s*\{\s*\}\s*\)|"
                                    r"rescue\s*=>\s*\w+\s*$|catch\s*\{\s*\}", re.M)),
    ("panic_on_input_path", re.compile(r"\.unwrap\(\)|\.expect\(\"|\bpanic!\(|\bpanic\(|!!\s*$|\.get\(\)\s*;|"
                                       r"\bprocess\.exit\(|\bSystem\.exit\(|\bos\.Exit\(|\bsys\.exit\(", re.M)),
]
LOCKFILES = ["package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "bun.lock",
             "deno.lock", "go.sum", "Cargo.lock", "poetry.lock", "uv.lock", "Pipfile.lock", "pdm.lock",
             "requirements.lock", "gradle.lockfile", "packages.lock.json", "Gemfile.lock", "composer.lock", "mix.lock",
             "Package.resolved", "conan.lock", "flake.lock", "pubspec.lock", "stack.yaml.lock", "cabal.project.freeze",
             "build.zig.zon", "rebar.lock", "shard.lock", "Manifest.toml", "renv.lock", "vcpkg-lock.json"]
UNPINNED_RX = re.compile(r"^[\^~*]|^latest$|^>=?|^\*$|x$")


def walk(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not (rel == "." and d in SKIP_TOP)
                             and not d.endswith(".egg-info"))
        for fn in sorted(filenames):
            yield os.path.join(dirpath, fn), os.path.normpath(os.path.join(rel, fn))


def count_deps(path: str, name: str) -> dict | None:
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    info: dict = {"manifest": name}
    try:
        if name == "package.json":
            d = json.loads(text)
            deps, dev = d.get("dependencies", {}) or {}, d.get("devDependencies", {}) or {}
            info.update(runtime=len(deps), dev=len(dev),
                        unpinned=sorted(k for k, v in {**deps, **dev}.items() if isinstance(v, str) and UNPINNED_RX.search(v)))
        elif name.startswith("requirements") and name.endswith(".txt"):
            lines = [ln.split("#")[0].strip() for ln in text.splitlines()]
            lines = [ln for ln in lines if ln and not ln.startswith("-")]
            info.update(runtime=len(lines), unpinned=[ln for ln in lines if "==" not in ln])
        elif name in ("pyproject.toml", "Cargo.toml"):
            import tomllib
            d = tomllib.loads(text)
            if name == "Cargo.toml":
                deps, dev = d.get("dependencies", {}), d.get("dev-dependencies", {})
                info.update(runtime=len(deps), dev=len(dev))
            else:
                proj = d.get("project", {})
                deps = proj.get("dependencies", [])
                opt = sum(len(v) for v in proj.get("optional-dependencies", {}).values())
                poetry = d.get("tool", {}).get("poetry", {}).get("dependencies", {})
                info.update(runtime=len(deps) + max(0, len(poetry) - (1 if "python" in poetry else 0)), optional=opt,
                            unpinned=[x for x in deps if isinstance(x, str) and "==" not in x])
        elif name == "go.mod":
            req = re.findall(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+v[\w.\-+]+(\s*//\s*indirect)?", text, re.M)
            info.update(runtime=sum(1 for _, ind in req if not ind), indirect=sum(1 for _, ind in req if ind))
        elif name == "pom.xml":
            info.update(runtime=len(re.findall(r"<dependency>", text)))
        elif name.startswith("build.gradle"):
            info.update(runtime=len(re.findall(r"^\s*(?:implementation|api|compileOnly|runtimeOnly)\b", text, re.M)),
                        dev=len(re.findall(r"^\s*test\w*(?:Implementation|RuntimeOnly|CompileOnly)\b", text, re.M)))
        elif name.endswith((".csproj", ".fsproj")):
            info.update(runtime=len(re.findall(r"<PackageReference\b", text)))
        elif name == "Gemfile":
            info.update(runtime=len(re.findall(r"^\s*gem\s", text, re.M)))
        elif name == "composer.json":
            d = json.loads(text)
            info.update(runtime=len(d.get("require", {})), dev=len(d.get("require-dev", {})))
        elif name == "mix.exs":
            info.update(runtime=len(re.findall(r"\{:\w+,", text)))
        elif name == "Package.swift":
            info.update(runtime=len(re.findall(r"\.package\(", text)))
        elif name == "pubspec.yaml":
            info.update(note="see dependencies: section")
        elif name == "CMakeLists.txt":
            info.update(runtime=len(re.findall(r"FetchContent_Declare|find_package\(", text)))
        else:
            info.update(note="manifest present")
    except Exception as e:  # malformed manifest: report, don't crash
        info["parse_error"] = str(e)[:200]
    return info


MANIFESTS = {"package.json", "pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "go.mod", "Cargo.toml", "pom.xml",
             "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "mix.exs", "Package.swift", "pubspec.yaml",
             "CMakeLists.txt", "Makefile", "meson.build", "build.zig", "deno.json", "stack.yaml", "dune-project",
             "project.clj", "deps.edn", "build.sbt", "shard.yml", "rebar.config", "Project.toml", "conanfile.txt",
             "vcpkg.json"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--spec", help="SPEC.md: report requirement ids no test references")
    ap.add_argument("--out")
    ap.add_argument("--max-hits", type=int, default=15, help="locations kept per risky pattern (default 15)")
    a = ap.parse_args(argv)
    root = a.root
    per_lang: dict = defaultdict(lambda: {"files": 0, "loc": 0, "comment_lines": 0})
    sizes = []
    test_files = []
    test_cases = 0
    test_cases_by_file: dict = {}
    asserts = 0
    req_in_tests: Counter = Counter()
    req_in_src: Counter = Counter()
    markers: list = []
    risky: dict = defaultdict(list)
    risky_counts: Counter = Counter()
    manifests = []
    lockfiles = []
    long_lines = 0
    for path, rel in walk(root):
        name = os.path.basename(path)
        if name in MANIFESTS or name.endswith((".csproj", ".fsproj")) or re.match(r"requirements.*\.txt$", name):
            info = count_deps(path, name)
            if info:
                info["path"] = rel
                manifests.append(info)
        if name in LOCKFILES:
            lockfiles.append(rel)
        ext = os.path.splitext(name)[1].lower()
        lang = LANG.get(ext)
        if not lang:
            continue
        try:
            if os.path.getsize(path) > 2_000_000:
                continue
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        lines = text.splitlines()
        loc = sum(1 for ln in lines if ln.strip())
        com = sum(1 for ln in lines if ln.strip().startswith(COMMENT_PREFIX))
        per_lang[lang]["files"] += 1
        per_lang[lang]["loc"] += loc
        per_lang[lang]["comment_lines"] += com
        long_lines += sum(1 for ln in lines if len(ln) > 120)
        sizes.append((loc, rel))
        is_test = bool(TEST_FILE_RX.search(rel.replace(os.sep, "/")))
        n_cases = len(TEST_CASE_RX.findall(text))
        # inline unit tests inside production files (rust #[cfg(test)], zig/d `test` blocks): count the
        # cases, but keep the file a source file (LOC, risky patterns)
        inline = (not is_test and n_cases > 0 and
                  ((lang == "rust" and "#[cfg(test)]" in text) or lang in ("zig", "d")))
        ids = set(REQ_RX.findall(text))
        if is_test or inline:
            req_in_tests.update(ids)
            test_cases += n_cases
            test_cases_by_file[rel + (" (inline)" if inline else "")] = n_cases
            asserts += len(ASSERT_RX.findall(text))
        if is_test:
            test_files.append(rel)
        else:
            req_in_src.update(ids)
        for i, ln in enumerate(lines, 1):
            if MARKER_RX.search(ln) and len(markers) < 50:
                markers.append(f"{rel}:{i}: {ln.strip()[:140]}")
            if is_test:
                continue
            for kind, rx in RISKY:
                if rx.search(ln):
                    risky_counts[kind] += 1
                    if len(risky[kind]) < a.max_hits:
                        risky[kind].append(f"{rel}:{i}: {ln.strip()[:160]}")
    spec_ids: list[str] = []
    if a.spec and os.path.exists(a.spec):
        in_code = False
        for ln in open(a.spec, encoding="utf-8").read().splitlines():
            if ln.strip().startswith("```"):
                in_code = not in_code
                continue
            m = None if in_code else SPEC_REQ_RX.match(ln)
            if m and m.group("id") not in spec_ids:
                spec_ids.append(m.group("id"))
    sizes.sort(reverse=True)
    total_loc = sum(v["loc"] for v in per_lang.values())
    test_loc = sum(loc for loc, rel in sizes if rel in set(test_files))
    result = {
        "root": os.path.abspath(root),
        "languages": dict(sorted(per_lang.items(), key=lambda kv: -kv[1]["loc"])),
        "loc_total": total_loc, "loc_tests": test_loc, "loc_non_test": total_loc - test_loc,
        "lines_over_120_chars": long_lines,
        "largest_files": [{"path": r, "loc": n} for n, r in sizes[:10]],
        "tests": {"files": len(test_files), "cases_detected": test_cases, "assertion_like_calls": asserts,
                  "assertions_per_case": round(asserts / test_cases, 2) if test_cases else None,
                  "by_file": test_cases_by_file},
        "requirement_refs": {"in_tests": dict(sorted(req_in_tests.items())), "in_source": dict(sorted(req_in_src.items())),
                             "spec_ids": spec_ids,
                             "spec_ids_without_test_reference": [i for i in spec_ids if i not in req_in_tests]},
        "dependencies": {"manifests": manifests, "lockfiles": lockfiles,
                         "has_lockfile": bool(lockfiles)},
        "markers": markers,
        "risky_patterns": {k: {"count": risky_counts[k], "locations": risky[k]} for k, _ in RISKY if risky_counts[k]},
    }
    text = json.dumps(result, indent=2)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            f.write(text + "\n")
    else:
        print(text)
    langs = ", ".join(f"{k} {v['loc']}" for k, v in result["languages"].items())
    print(f"inventory: {total_loc} LOC ({langs}); tests: {len(test_files)} files, ~{test_cases} cases, "
          f"{asserts} assertion-like calls; lockfiles: {lockfiles or 'none'}; "
          f"risky: {dict(risky_counts) or 'none'}; spec ids without test ref: "
          f"{result['requirement_refs']['spec_ids_without_test_reference'] or 'none'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
