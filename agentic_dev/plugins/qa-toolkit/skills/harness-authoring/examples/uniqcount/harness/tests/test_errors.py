"""Acceptance tests: exit codes and error behaviour (IR-1).

Exit codes (cli.usage.*) and output hygiene (cli.error_output_hygiene) are separate tests so that a
build with correct codes but noisy output gets partial credit. Message wording is never asserted.
"""
from harness_lib import expect_empty_stdout, expect_exit, expect_no_crash, test

# case id -> function(ctx) -> argv; all must exit 2. File arguments are ALWAYS absolute paths:
# scripts/run.sh usually cd's into its own directory, so relative paths would not resolve.
USAGE_ERRORS = {
    "unknown_option": lambda ctx: ["--frobnicate"],
    "min_count_zero": lambda ctx: ["--min-count", "0"],
    "min_count_negative": lambda ctx: ["--min-count", "-1"],
    "min_count_not_integer": lambda ctx: ["--min-count", "abc"],
    "min_count_missing_value": lambda ctx: ["--min-count"],
    "unknown_format": lambda ctx: ["--format", "xml"],
    "two_files": lambda ctx: [str(ctx.write("a.txt", b"x\n")), str(ctx.write("b.txt", b"y\n"))],
}

for _case, _make_argv in USAGE_ERRORS.items():
    @test(f"cli.usage.{_case}", requirements=["IR-1"], tags=["invalid_input"])
    def _(ctx, make_argv=_make_argv):  # default argument binds the loop variable
        r = ctx.run(make_argv(ctx), stdin=b"x\n")
        expect_no_crash(r)
        expect_exit(r, 2)


@test("cli.error_output_hygiene", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    # one test for the output rules of ALL usage errors: keeps IR-1 from dominating the pass rate
    problems = []
    for case, make_argv in USAGE_ERRORS.items():
        r = ctx.run(make_argv(ctx), stdin=b"x\n")
        lines = [ln for ln in r.stderr.splitlines() if ln.strip()]
        if r.returncode == 0:
            problems.append(f"{case}: exit 0 (an error was expected)")
        if r.stdout_bytes:
            problems.append(f"{case}: {len(r.stdout_bytes)} bytes on stdout")
        if not 1 <= len(lines) <= 2:  # "one-line message"; tolerate one extra wrapper line
            problems.append(f"{case}: {len(lines)} stderr lines")
    if problems:
        raise AssertionError("error output rules violated: " + "; ".join(problems))


@test("cli.missing_file_exit1", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    r = ctx.run([str(ctx.path("does-not-exist.txt"))])
    expect_exit(r, 1)
    expect_empty_stdout(r)


@test("cli.directory_exit1", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    d = ctx.path("adir")
    d.mkdir()
    r = ctx.run([str(d)])
    expect_exit(r, 1)
    expect_empty_stdout(r)


@test("cli.invalid_utf8_counted", requirements=["FR-2"], tags=["robustness"])
def _(ctx):
    # lines are compared byte-wise, so invalid UTF-8 is counted like any other line (text format)
    r = expect_exit(ctx.run([], stdin=b"\xff\xfe\n\xff\xfe\nok\n"), 0)
    if r.stdout_bytes != b"2\t\xff\xfe\n1\tok\n":
        raise AssertionError(f"expected b'2\\t\\xff\\xfe\\n1\\tok\\n', got {r.stdout_bytes[:200]!r}")
