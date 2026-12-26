"""FR-4: the top ranking."""
from harness_lib import expect_exit, test

from _common import check_top, line, oracle_top, random_log

LOG = random_log(11, 2500)


@test("top.default_by_path", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_top(ctx, [], LOG)


@test("top.by_ip", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_top(ctx, ["--by", "ip"], LOG, by="ip")


@test("top.by_status", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_top(ctx, ["--by=status"], LOG, by="status")


@test("top.default_limit_is_10", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    data = "".join(line(path=f"/p{i:02d}") * (i + 1) for i in range(15))
    check_top(ctx, [], data)


@test("top.limit", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_top(ctx, ["--limit", "3", "--by", "ip"], LOG, by="ip", limit=3)
    check_top(ctx, ["--limit=1"], LOG, limit=1)


@test("top.limit_above_key_count", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_top(ctx, ["--limit", "1000", "--by", "status"], LOG, by="status", limit=1000)


@test("top.tie_order_bytewise", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    data = "".join(line(path=p) for p in ("/a?x", "/b", "/B", "/a", "/_", "/a/", "/A", "/~", "/0"))
    check_top(ctx, ["--limit", "20"], data, limit=20)


@test("top.query_string_is_part_of_path", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    data = line(path="/a") * 2 + line(path="/a?x=1") * 3 + line(path="/a#f")
    check_top(ctx, [], data)


@test("top.text_format_exact", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    data = line(path="/x") * 3 + line(path="/y")
    r = ctx.run(["top"], stdin=data.encode())
    expect_exit(r, 0)
    assert r.stdout == "3\t/x\n1\t/y\n", f"expected '3\\t/x\\n1\\t/y\\n', got {r.stdout[:200]!r}"


@test("top.empty_input_no_output", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    r = ctx.run(["top"], stdin=b"junk\n\n")
    expect_exit(r, 0)
    assert r.stdout.strip() == "", f"no requests must print nothing, got {r.stdout[:200]!r}"


@test("top.ignores_malformed_lines", requirements=["FR-4", "FR-2"], tags=["functional"])
def _(ctx):
    data = line(path="/ok") + line(path="/bad", status=999) * 5 + line(path="/bad2", ms="x") * 5
    assert oracle_top(data) == [(1, "/ok")]
    check_top(ctx, [], data)
