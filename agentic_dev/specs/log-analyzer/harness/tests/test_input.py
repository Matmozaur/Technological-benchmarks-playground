"""FR-1: input sources, line endings and empty lines."""
from harness_lib import test

from _common import check_summary, check_top, line, random_log

COUNTS = ["requests", "malformed", "unique_ips", "total_bytes"]
LOG = line(ip="10.0.0.1", path="/a") + line(ip="10.0.0.2", path="/b", ms=40) + "not a request\n"


@test("input.stdin", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], LOG, keys=COUNTS)


@test("input.dash_is_stdin", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    check_summary(ctx, ["-"], LOG, keys=COUNTS)


@test("input.file", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [ctx.write("a.log", LOG)], LOG, stdin=False, keys=COUNTS)


@test("input.several_files_in_order", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    a, b_ = random_log(1, 300), random_log(2, 300)
    check_summary(ctx, [ctx.write("a.log", a), ctx.write("b.log", b_)], a + b_, stdin=False, keys=COUNTS)
    check_top(ctx, ["--by", "ip", ctx.write("c.log", a), ctx.write("d.log", b_)], a + b_, by="ip", stdin=False)


@test("input.file_and_stdin", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    a = line(path="/from-file")
    r = ctx.run(["top", ctx.write("a.log", a), "-"], stdin=LOG.encode())
    from _common import oracle_top, parse_top
    assert parse_top(r) == oracle_top(a + LOG), f"FILE then '-': got {parse_top(r)!r}"


@test("input.no_trailing_newline", requirements=["FR-1", "FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], LOG + line(ip="10.9.9.9")[:-1], keys=COUNTS)


@test("input.crlf_lines", requirements=["FR-1", "FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], LOG.replace("\n", "\r\n"), keys=COUNTS)


@test("input.empty_lines_ignored", requirements=["FR-1", "FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], "\n\n" + LOG.replace("\n", "\n\n") + "\r\n", keys=COUNTS)


@test("input.empty_input", requirements=["FR-1", "FR-3"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], "", keys=COUNTS)


@test("input.random_log", requirements=["FR-1", "FR-2", "FR-3"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], random_log(3, 3000), keys=COUNTS)
