"""FR-3: the summary report."""
import random

from harness_lib import expect_exit, test

from _common import check_summary, line, oracle_summary, summary_text


@test("summary.text_format_exact", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    data = "".join(line(ip=f"10.0.0.{i % 3}", status=s, nbytes=100 * i, ms=d)
                   for i, (s, d) in enumerate([(200, 5), (404, 1), (301, 9), (200, 3), (503, 7)])) + "junk\n"
    r = ctx.run(["summary"], stdin=data.encode())
    expect_exit(r, 0)
    exp = summary_text(oracle_summary(data))
    assert r.stdout == exp, f"summary text must be exactly:\n{exp}got:\n{r.stdout[:800]}"


@test("summary.empty_input_exact", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    r = ctx.run(["summary"], stdin=b"")
    expect_exit(r, 0)
    exp = summary_text(oracle_summary(""))
    assert r.stdout == exp, f"summary of empty input must be exactly:\n{exp}got:\n{r.stdout[:800]}"


@test("summary.spec_percentile_example", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], "".join(line(ms=d) for d in (5, 1, 9, 3)), keys=["p50_ms", "p90_ms", "p99_ms"])


@test("summary.percentiles_various_sizes", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    rng = random.Random(7)
    for n in (1, 2, 3, 10, 99, 100, 101, 1000):
        data = "".join(line(ms=rng.randint(0, 500)) for _ in range(n))
        check_summary(ctx, [], data, keys=["p50_ms", "p90_ms", "p99_ms"], what=f"{n} durations")


@test("summary.status_classes", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    data = "".join(line(status=s) for s in (100, 199, 200, 204, 299, 300, 399, 400, 418, 499, 500, 599, 599))
    check_summary(ctx, [], data)


@test("summary.unique_ips_exact_strings", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    data = "".join(line(ip=ip) for ip in ("fe80::a", "FE80::A", "fe80::a", "10.0.0.1", "10.0.0.01", "::1"))
    check_summary(ctx, [], data, keys=["unique_ips"])


@test("summary.large_byte_totals", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    data = "".join(line(nbytes="999999999999") for _ in range(50))
    check_summary(ctx, [], data, keys=["total_bytes"], what="sum beyond 32 bits")


@test("summary.large_durations", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    data = "".join(line(ms=m) for m in (999999999, 4294967296 % 10 ** 9, 2147483648 % 10 ** 9, 1))
    check_summary(ctx, [], data, keys=["p50_ms", "p90_ms", "p99_ms"])


@test("summary.only_malformed", requirements=["FR-3", "FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], "bad\nworse\n")
