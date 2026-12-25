"""Acceptance tests: input sources, counting, ordering, options (FR-1..FR-5). SPEC.md only."""
from harness_lib import expect, expect_eq, expect_json, expect_ok, expect_stdout, test

SAMPLE = b"b\na\nb\nc\nb\na\n"
SAMPLE_OUT = "3\tb\n2\ta\n1\tc\n"


# ---------------------------------------------------------------- FR-1 input sources
@test("cli.stdin_basic", requirements=["FR-1", "FR-2"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run([], stdin=SAMPLE))
    expect_stdout(r, SAMPLE_OUT)


@test("cli.file_arg", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    f = ctx.write("in.txt", SAMPLE)
    r = expect_ok(ctx.run([str(f)]))
    expect_stdout(r, SAMPLE_OUT)


@test("cli.dash_is_stdin", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run(["-"], stdin=SAMPLE))
    expect_stdout(r, SAMPLE_OUT)


@test("cli.file_and_options_any_order", requirements=["FR-1", "FR-4"], tags=["functional"])
def _(ctx):
    f = ctx.write("in.txt", SAMPLE)
    r1 = expect_ok(ctx.run([str(f), "--min-count", "2"]))
    r2 = expect_ok(ctx.run(["--min-count", "2", str(f)]))
    expect_stdout(r1, "3\tb\n2\ta\n", "FILE before option")
    expect_stdout(r2, "3\tb\n2\ta\n", "option before FILE")


# ---------------------------------------------------------------- FR-2 counting & ordering
@test("cli.order_by_count_then_line", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run([], stdin=b"x\ny\nz\ny\nz\nz\n"))
    expect_stdout(r, "3\tz\n2\ty\n1\tx\n")


@test("cli.tie_byte_order", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    # byte order: digits < upper case < lower case
    r = expect_ok(ctx.run([], stdin=b"b\nB\n1\na\n"))
    expect_stdout(r, "1\t1\n1\tB\n1\ta\n1\tb\n")


@test("cli.no_trailing_newline", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    r = expect_ok(ctx.run([], stdin=b"a\nb\na"))
    expect_stdout(r, "2\ta\n1\tb\n")


@test("cli.empty_input", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    r = expect_ok(ctx.run([], stdin=b""))
    expect_stdout(r, b"")


@test("cli.empty_lines_count", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    r = expect_ok(ctx.run([], stdin=b"\n\nx\n"))
    expect_stdout(r, b"2\t\n1\tx\n")


@test("cli.crlf_is_part_of_line", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    # SPEC: a line is the bytes up to (not incl.) \n, so "a\r" and "a" are different lines
    r = expect_ok(ctx.run([], stdin=b"a\r\na\na\r\n"))
    expect_stdout(r, b"2\ta\r\n1\ta\n")


# ---------------------------------------------------------------- FR-3 / FR-4
@test("cli.ignore_case_merges", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run(["--ignore-case"], stdin=b"Hello\nhello\nHELLO\nbye\n"))
    expect_stdout(r, "3\thello\n1\tbye\n")


@test("cli.ignore_case_prints_lower", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run(["--ignore-case"], stdin=b"MiXeD\n"))
    expect_stdout(r, "1\tmixed\n")


@test("cli.min_count_filters", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run(["--min-count", "2"], stdin=SAMPLE))
    expect_stdout(r, "3\tb\n2\ta\n")


@test("cli.min_count_equals_form", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run(["--min-count=3"], stdin=SAMPLE))
    expect_stdout(r, "3\tb\n")


# ---------------------------------------------------------------- FR-5 json
@test("cli.json_shape", requirements=["FR-5"], tags=["functional"])
def _(ctx):
    r = expect_ok(ctx.run(["--format", "json"], stdin=SAMPLE))
    # "one object followed by a newline": pretty-printed JSON is allowed, so don't count newlines
    expect(r.stdout.endswith("\n"), f"expected the JSON document to end with a newline, got {r.stdout[-80:]!r}")
    doc = expect_json(r)
    expect_eq(doc, {"total_lines": 6, "distinct_lines": 3,
                    "lines": [{"line": "b", "count": 3}, {"line": "a", "count": 2}, {"line": "c", "count": 1}]},
              "json document")  # whitespace / key order are not significant: compare parsed values


@test("cli.json_counts_before_filter", requirements=["FR-5", "FR-4"], tags=["functional"])
def _(ctx):
    doc = expect_json(expect_ok(ctx.run(["--format=json", "--min-count", "3"], stdin=SAMPLE)))
    expect_eq((doc.get("total_lines"), doc.get("distinct_lines")), (6, 3), "(total_lines, distinct_lines)")
    expect_eq(doc.get("lines"), [{"line": "b", "count": 3}], "lines after --min-count 3")


@test("cli.many_distinct_lines", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    # deterministic generated input: line i appears (i % 7) + 1 times
    lines = [f"k{i:05d}" for i in range(2000) for _ in range(i % 7 + 1)]
    data = "\n".join(lines).encode() + b"\n"
    r = expect_ok(ctx.run([], stdin=data, timeout=60))
    got = r.stdout.splitlines()
    expect_eq(len(got), 2000, "number of output lines")
    expected_first = sorted(((i % 7 + 1, f"k{i:05d}") for i in range(2000)), key=lambda t: (-t[0], t[1]))[:3]
    expect_eq(got[:3], [f"{c}\t{w}" for c, w in expected_first], "first three lines")
