"""IR-1: exit codes and error behaviour.

Every error case asserts: the specified exit code, nothing on stdout, a message
on stderr. That the message is exactly one line is asserted once, for all cases
together (errors.stderr_single_line), so it does not cascade into every test.
The message text itself is not specified and never asserted.
"""
import os

from harness_lib import expect_exit, expect_no_crash, skip, test

from _common import compare_counts, expect_usage_error, oracle, parse_text

STDIN = b"some words for stdin some\n"

# (test id suffix, args) — all must exit 2 (invalid usage)
USAGE_CASES = [
    ("unknown_long_option", ["--bogus"]),
    ("unknown_short_option", ["-x"]),
    ("unknown_option_with_value", ["--limit", "3"]),
    ("top_missing_value", ["--top"]),
    ("top_non_integer", ["--top", "abc"]),
    ("top_zero", ["--top", "0"]),
    ("top_negative", ["--top", "-1"]),
    ("top_float", ["--top", "1.5"]),
    ("top_empty_equals", ["--top="]),
    ("min_length_zero", ["--min-length", "0"]),
    ("min_length_negative", ["--min-length=-2"]),
    ("min_length_non_integer", ["--min-length", "x"]),
    ("min_length_missing_value", ["--min-length"]),
    ("format_unknown", ["--format", "xml"]),
    ("format_missing_value", ["--format"]),
    ("format_empty_equals", ["--format="]),
]


def _register_usage(name, args):
    @test(f"errors.{name}", requirements=["IR-1"], tags=["invalid_input"])
    def _(ctx):
        r = ctx.run(args, stdin=STDIN)
        expect_usage_error(r, 2, f"args {args!r}")


for _name, _args in USAGE_CASES:
    _register_usage(_name, _args)


@test("errors.two_files", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    a = ctx.write("a.txt", "alpha\n")
    b = ctx.write("b.txt", "beta\n")
    expect_usage_error(ctx.run([a, b]), 2, "two FILE arguments")


@test("errors.dash_and_file", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    a = ctx.write("a.txt", "alpha\n")
    expect_usage_error(ctx.run(["-", a], stdin=STDIN), 2, "'-' plus a FILE")


@test("errors.usage_error_with_valid_options", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    f = ctx.write("a.txt", "alpha beta\n")
    expect_usage_error(ctx.run(["--format", "json", "--top", "2", f, "--min-length", "zero"]), 2,
                       "bad --min-length among valid options: no partial JSON output")


@test("errors.missing_file", requirements=["IR-1", "FR-1"], tags=["invalid_input"])
def _(ctx):
    expect_usage_error(ctx.run([ctx.path("does-not-exist.txt")], stdin=STDIN), 1, "missing FILE")


@test("errors.file_is_directory", requirements=["IR-1", "FR-1"], tags=["invalid_input"])
def _(ctx):
    d = ctx.path("a_directory")
    d.mkdir()
    expect_usage_error(ctx.run([d], stdin=STDIN), 1, "FILE is a directory")


@test("errors.permission_denied", requirements=["IR-1", "FR-1"], tags=["invalid_input"])
def _(ctx):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        skip("running as root: permissions are not enforced")
    f = ctx.write("secret.txt", "hidden words\n")
    os.chmod(f, 0)
    try:
        expect_usage_error(ctx.run([f]), 1, "FILE not readable (mode 000)")
    finally:
        os.chmod(f, 0o600)


@test("errors.missing_file_with_json_format", requirements=["IR-1", "FR-6"], tags=["invalid_input"])
def _(ctx):
    expect_usage_error(ctx.run(["--format", "json", ctx.path("nope.txt")]), 1, "missing FILE with --format json")


@test("errors.missing_file_with_top", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    expect_usage_error(ctx.run([ctx.path("nope.txt"), "--top", "3"]), 1, "missing FILE with --top")


def _error_cases(ctx):
    a = ctx.write("a.txt", "alpha\n")
    b = ctx.write("b.txt", "beta\n")
    cases = [(args, 2) for _, args in USAGE_CASES]
    cases += [([a, b], 2), ([ctx.path("missing.txt")], 1), ([ctx.tmpdir], 1)]
    return cases


@test("errors.stderr_single_line", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    """On a non-zero exit exactly one (non-blank) line goes to stderr. Checked over every
    error case that did exit non-zero (the exact code is asserted by the per-case tests)."""
    bad = []
    evaluated = 0
    cases = _error_cases(ctx)
    for args, _code in cases:
        r = ctx.run(args, stdin=STDIN)
        if r.returncode == 0 or r.timed_out:
            continue
        evaluated += 1
        lines = [ln for ln in r.stderr.splitlines() if ln.strip()]
        if len(lines) != 1:
            bad.append(f"{[str(a) for a in args]!r}: {len(lines)} stderr lines, e.g. {r.stderr[:160]!r}")
    assert evaluated >= len(cases) // 2, f"only {evaluated} of {len(cases)} error cases exited non-zero"
    assert not bad, f"{len(bad)} error case(s) without a one-line stderr message:\n" + "\n".join(bad[:8])


@test("errors.repeated_option", requirements=["IR-1", "FR-4"], tags=["robustness"])
def _(ctx):
    """'--top 1 --top 2': last-one-wins (or first) and a usage error are acceptable; a crash is not."""
    data = b"a a a b b c\n"
    r = ctx.run(["--top", "1", "--top", "2"], stdin=data)
    expect_no_crash(r, "repeated --top")
    if r.returncode == 0:
        got = parse_text(r)
        assert got in (oracle(data, top=2), oracle(data, top=1)), f"repeated --top: unexpected output {got!r}"
    else:
        expect_usage_error(r, 2, "repeated --top rejected")


@test("errors.weird_arguments_never_crash", requirements=["IR-1"], tags=["robustness"])
def _(ctx):
    """Odd but harmless arguments: any of exit 0/1/2 is fine, but never a crash, never a
    non-zero exit with output on stdout."""
    cases = [["--top", "1e3"], ["--top", " 3"], ["--top", "+3"], ["--top", "0x10"], ["--top", "\u0969"],
             ["--min-length", "-0"], ["--format", "JSON"], ["--format", "text", "--format", "json"],
             [""], ["--", ctx.write("dd.txt", "x y\n")], ["--top", "9" * 400], ["-" * 3], ["--top=2=3"]]
    problems = []
    for args in cases:
        r = ctx.run(args, stdin=STDIN)
        shown = [str(a)[:30] for a in args]
        if r.crashed:
            problems.append(f"{shown!r}: crashed/timed out (exit {r.returncode}) stderr={r.stderr[-200:]!r}")
        elif r.returncode not in (0, 1, 2):
            problems.append(f"{shown!r}: unexpected exit code {r.returncode}")
        elif r.returncode != 0 and r.stdout_bytes:
            problems.append(f"{shown!r}: exit {r.returncode} but stdout not empty: {r.stdout[:80]!r}")
    assert not problems, "\n".join(problems)


@test("errors.success_after_error_is_clean", requirements=["IR-1", "FR-1"], tags=["robustness"])
def _(ctx):
    """A failing invocation leaves nothing behind that breaks the next one (no stale state files)."""
    ctx.run(["--top", "0"], stdin=STDIN)
    r = ctx.run([], stdin=STDIN)
    expect_exit(r, 0)
    compare_counts(parse_text(r), oracle(STDIN), "run after a failed run")
