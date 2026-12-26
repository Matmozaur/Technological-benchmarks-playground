"""IR-1: command-line syntax, exit codes and error behaviour."""
import os

from harness_lib import expect_no_crash, skip, test

from _common import check_summary, check_top, expect_error, line

STDIN = (line() + line(path="/b")).encode()

USAGE = [
    ("no_arguments", []), ("unknown_subcommand", ["stats"]), ("subcommand_not_first", ["--format", "text", "summary"]),
    ("unknown_option", ["summary", "--bogus"]), ("unknown_short_option", ["top", "-x"]),
    ("format_unknown", ["summary", "--format", "xml"]), ("format_missing_value", ["summary", "--format"]),
    ("format_empty", ["top", "--format="]), ("by_unknown", ["top", "--by", "method"]),
    ("by_missing_value", ["top", "--by"]), ("limit_zero", ["top", "--limit", "0"]),
    ("limit_negative", ["top", "--limit=-3"]), ("limit_not_integer", ["top", "--limit", "abc"]),
    ("limit_float", ["top", "--limit", "2.5"]), ("limit_missing_value", ["top", "--limit"]),
    ("limit_on_summary", ["summary", "--limit", "3"]), ("by_on_summary", ["summary", "--by", "ip"]),
]


def _register(name, args):
    @test(f"errors.{name}", requirements=["IR-1"], tags=["invalid_input"])
    def _(ctx):
        expect_error(ctx.run(args, stdin=STDIN), 2, f"args {args!r}")


for _n, _a in USAGE:
    _register(_n, _a)


@test("errors.missing_file", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    expect_error(ctx.run(["summary", ctx.path("nope.log")]), 1, "missing FILE")


@test("errors.file_is_directory", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    d = ctx.path("dir")
    d.mkdir()
    expect_error(ctx.run(["top", d]), 1, "FILE is a directory")


@test("errors.permission_denied", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        skip("running as root: permissions are not enforced")
    f = ctx.write("secret.log", line())
    os.chmod(f, 0)
    try:
        expect_error(ctx.run(["summary", f]), 1, "unreadable FILE")
    finally:
        os.chmod(f, 0o600)


@test("errors.bad_file_after_good_file", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    good = ctx.write("good.log", line() * 3)
    expect_error(ctx.run(["summary", "--format", "json", good, ctx.path("missing.log")]), 1,
                 "a missing second FILE: no partial output")


@test("errors.stderr_single_line", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    bad, evaluated = [], 0
    for _, args in USAGE + [("missing", ["summary", str(ctx.path("missing.log"))])]:
        r = ctx.run(args, stdin=STDIN)
        if r.returncode == 0 or r.timed_out:
            continue
        evaluated += 1
        n = len([ln for ln in r.stderr.splitlines() if ln.strip()])
        if n != 1:
            bad.append(f"{args!r}: {n} stderr lines")
    assert evaluated >= len(USAGE) // 2, f"only {evaluated} error cases exited non-zero"
    assert not bad, "error messages must be one line:\n" + "\n".join(bad[:8])


@test("errors.option_forms_and_order", requirements=["IR-1", "FR-4"], tags=["functional"])
def _(ctx):
    f = ctx.write("a.log", STDIN)
    data = STDIN.decode()
    check_top(ctx, [f, "--limit=1", "--by", "path"], data, limit=1, stdin=False)
    check_top(ctx, ["--by=ip", f, "--limit", "5"], data, by="ip", limit=5, stdin=False)
    check_summary(ctx, [f, "--format", "text"], data, stdin=False)


@test("errors.weird_arguments_never_crash", requirements=["IR-1"], tags=["robustness"])
def _(ctx):
    cases = [["top", "--limit", "99999999999999999999"], ["top", "--limit", " 3"], ["top", "--limit", "+3"],
             ["top", "--limit", "\u0663"], ["summary", "--format", "JSON"], ["summary", ""], ["top", "--", "-"],
             ["summary", "--format=json=1"], ["top", "--by=ip", "--by=path"], ["SUMMARY"], ["summary", "-" * 3]]
    problems = []
    for args in cases:
        r = ctx.run(args, stdin=STDIN)
        if r.crashed:
            problems.append(f"{args!r}: crashed or timed out (exit {r.returncode})")
        elif r.returncode not in (0, 1, 2):
            problems.append(f"{args!r}: exit code {r.returncode}")
        elif r.returncode != 0 and r.stdout_bytes:
            problems.append(f"{args!r}: exit {r.returncode} with output on stdout")
    assert not problems, "\n".join(problems)


@test("errors.huge_line_never_crashes", requirements=["IR-1", "FR-2"], tags=["robustness"])
def _(ctx):
    data = line() + "x" * 5_000_000 + "\n" + line(path="/" + "p" * 2_000_000) + line()
    r = ctx.run(["summary"], stdin=data.encode(), timeout=60)
    expect_no_crash(r, "5 MB malformed line and a 2 MB path")
    check_summary(ctx, [], data, keys=["requests", "malformed"])
