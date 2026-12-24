"""Shared helpers for the smoke-wordfreq acceptance tests (not a test module).

The oracle below is derived from SPEC.md only (it is not an implementation that
any builder saw): a word is a maximal run of ``[A-Za-z0-9]``, compared
case-insensitively, printed lower-cased, sorted by count descending then word
ascending in byte order.
"""
from __future__ import annotations

import random
import re
from collections import Counter

from harness_lib import expect_empty_stdout, expect_exit, expect_json, expect_stderr_nonempty

WORD_RE = re.compile(rb"[A-Za-z0-9]+")
LINE_RE = re.compile(r"^\s*(\d+)\s+(\S+)\s*$")


def as_bytes(data: bytes | str) -> bytes:
    return data.encode("utf-8") if isinstance(data, str) else data


def oracle(data: bytes | str, min_length: int = 1, top: int | None = None) -> list[tuple[int, str]]:
    """Expected ``[(count, word), ...]`` in output order."""
    c = Counter(w.lower() for w in WORD_RE.findall(as_bytes(data)) if len(w) >= min_length)
    items = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))
    if top is not None:
        items = items[:top]
    return [(n, w.decode("ascii")) for w, n in items]


def oracle_text(data: bytes | str, min_length: int = 1, top: int | None = None) -> str:
    return "".join(f"{n}\t{w}\n" for n, w in oracle(data, min_length, top))


def oracle_json(data: bytes | str, min_length: int = 1, top: int | None = None) -> dict:
    full = oracle(data, min_length)
    shown = full if top is None else full[:top]
    return {"total_words": sum(n for n, _ in full), "unique_words": len(full),
            "top": [{"word": w, "count": n} for n, w in shown]}


def parse_text(r) -> list[tuple[int, str]]:
    """Lenient parse of text output: one ``<count> <word>`` per line, any whitespace
    between/around, blank lines ignored. The exact format (TAB, LF) is asserted by
    a dedicated test (output.text_format_exact) so it does not cascade into every test."""
    entries = []
    for i, line in enumerate(r.stdout.splitlines(), 1):
        if not line.strip():
            continue
        m = LINE_RE.match(line)
        if not m:
            raise AssertionError(f"stdout line {i} is not '<count><TAB><word>': {line[:200]!r}\n{r.describe(300)}")
        entries.append((int(m.group(1)), m.group(2)))
    return entries


def _clip(entries, limit=12):
    s = repr(entries[:limit])
    return s + (f" ... ({len(entries)} entries)" if len(entries) > limit else "")


def compare_entries(got: list, expected: list, what: str = "output") -> None:
    if got == expected:
        return
    if len(got) != len(expected):
        head = f"{what}: expected {len(expected)} entries, got {len(got)}"
    else:
        head = f"{what}: entries differ"
    for i, (g, e) in enumerate(zip(got, expected)):
        if g != e:
            lo = max(0, i - 2)
            raise AssertionError(f"{head}; first difference at entry {i}: expected {e!r}, got {g!r}\n"
                                 f"  expected[{lo}:{i + 3}] = {expected[lo:i + 3]!r}\n"
                                 f"  got[{lo}:{i + 3}]      = {got[lo:i + 3]!r}")
    extra = got[len(expected):] or expected[len(got):]
    raise AssertionError(f"{head}; {'unexpected extra' if len(got) > len(expected) else 'missing'} "
                         f"entries: {_clip(extra)}")


def compare_counts(got: list, expected: list, what: str = "output") -> None:
    """Order-insensitive comparison of ``[(count, word)]`` lists (used by tests that are
    about splitting/counting, so a wrong tie order — FR-3 — does not fail them too)."""
    seen: dict[str, int] = {}
    dups = []
    for n, w in got:
        if w in seen:
            dups.append(w)
        seen[w] = n
    exp = {w: n for n, w in expected}
    problems = []
    if dups:
        problems.append(f"words printed more than once: {sorted(set(dups))[:8]!r}")
    missing = sorted(set(exp) - set(seen))
    extra = sorted(set(seen) - set(exp))
    wrong = sorted(w for w in set(exp) & set(seen) if exp[w] != seen[w])
    if missing:
        problems.append(f"{len(missing)} missing word(s): " + ", ".join(f"{w!r}x{exp[w]}" for w in missing[:8]))
    if extra:
        problems.append(f"{len(extra)} unexpected word(s): " + ", ".join(f"{w[:40]!r}x{seen[w]}" for w in extra[:8]))
    if wrong:
        problems.append(f"{len(wrong)} wrong count(s): "
                        + ", ".join(f"{w!r} expected {exp[w]} got {seen[w]}" for w in wrong[:8]))
    if problems:
        raise AssertionError(f"{what}: " + "; ".join(problems))


def check_text(ctx, args, data: bytes | str, *, stdin: bool = True, min_length: int = 1,
               top: int | None = None, ordered: bool = False, timeout: float = 30, what: str = "output"):
    """Run with ``data`` on stdin (or ``args`` already naming a file when stdin=False)
    and compare the parsed text output with the oracle. Order is only checked when
    ``ordered`` (FR-3 tests) or ``top`` (truncation depends on the order) is given."""
    r = ctx.run(args, stdin=as_bytes(data) if stdin else None, timeout=timeout)
    expect_exit(r, 0, what)
    if ordered or top is not None:
        compare_entries(parse_text(r), oracle(data, min_length, top), what)
    else:
        compare_counts(parse_text(r), oracle(data, min_length), what)
    return r


def check_json(ctx, args, data: bytes | str, *, stdin: bool = True, min_length: int = 1,
               top: int | None = None, what: str = "json output"):
    """Like check_text for ``--format json``: totals and 'top' must match the oracle."""
    r = ctx.run(args, stdin=as_bytes(data) if stdin else None)
    expect_exit(r, 0, what)
    doc = expect_json(r, what)
    exp = oracle_json(data, min_length, top)
    if not isinstance(doc, dict):
        raise AssertionError(f"{what}: expected a JSON object, got {type(doc).__name__}")
    for key in ("total_words", "unique_words"):
        if doc.get(key) != exp[key]:
            raise AssertionError(f"{what}: {key} expected {exp[key]}, got {doc.get(key)!r}")
    top_list = doc.get("top")
    if not isinstance(top_list, list):
        raise AssertionError(f"{what}: 'top' must be a list, got {top_list!r:.200}")
    got = []
    for item in top_list:
        if not isinstance(item, dict) or "word" not in item or "count" not in item:
            raise AssertionError(f"{what}: every 'top' item needs 'word' and 'count': {item!r:.200}")
        got.append((item["count"], item["word"]))
    compare_entries(got, [(t["count"], t["word"]) for t in exp["top"]], f"{what} 'top'")
    return doc


def expect_usage_error(r, code: int, what: str = "") -> None:
    """Exit code ``code``, nothing on stdout, a message on stderr (IR-1)."""
    expect_exit(r, code, what)
    expect_empty_stdout(r, what)
    expect_stderr_nonempty(r, what)


def random_corpus(seed: int, words: int = 5000, vocab: int = 300) -> bytes:
    """Deterministic mixed-case, punctuated text with many ties."""
    rng = random.Random(seed)
    letters = "abcdefghijklmnopqrstuvwxyz0123456789"
    voc = sorted({"".join(rng.choice(letters[:26] if rng.random() < .9 else letters)
                          for _ in range(rng.randint(1, 9))) for _ in range(vocab)})
    seps = [" ", " ", " ", "\n", ", ", ". ", "\t", "--", "'", "\r\n", " (", ") ", "\u00e9", "_"]
    out = []
    for _ in range(words):
        w = rng.choice(voc)
        x = rng.random()
        if x < .1:
            w = w.upper()
        elif x < .2:
            w = w.capitalize()
        out.append(w)
        out.append(rng.choice(seps))
    return "".join(out).encode("utf-8")
