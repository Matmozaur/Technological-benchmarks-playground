"""FR-4 (--top N) and FR-5 (--min-length L)."""
from harness_lib import expect_exit, expect_stdout, test

from _common import check_text, compare_entries, expect_usage_error, oracle, parse_text, random_corpus

DATA = "q w w e e e r r r r t t t t t\n"


# ----------------------------------------------------------------------- FR-4
@test("top.limits_entries", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_text(ctx, ["--top", "2"], DATA, top=2)


@test("top.equals_form", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    check_text(ctx, ["--top=3"], DATA, top=3)


@test("top.one", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, ["--top", "1"], DATA, top=1)
    compare_entries(parse_text(r), [(5, "t")])


@test("top.larger_than_unique_count", requirements=["FR-4"], tags=["edge_case"])
def _(ctx):
    check_text(ctx, ["--top", "1000"], DATA, top=1000)


@test("top.equal_to_unique_count", requirements=["FR-4"], tags=["edge_case"])
def _(ctx):
    check_text(ctx, ["--top", "5"], DATA, top=5)


@test("top.cut_after_tie_ordering", requirements=["FR-4", "FR-3"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, ["--top", "2"], "c b a c b a d\n", top=2)
    compare_entries(parse_text(r), [(2, "a"), (2, "b")], "--top cuts the sorted list (ties by word)")


@test("top.on_random_corpus", requirements=["FR-4"], tags=["functional"])
def _(ctx):
    data = random_corpus(5)
    for n in (1, 7, 50):
        check_text(ctx, ["--top", str(n)], data, top=n, what=f"--top {n}")


@test("top.with_empty_input", requirements=["FR-4"], tags=["edge_case"])
def _(ctx):
    r = ctx.run(["--top", "3"], stdin=b"")
    expect_exit(r, 0)
    expect_stdout(r, "", "--top on empty input prints nothing")


@test("top.huge_value", requirements=["FR-4", "IR-1"], tags=["robustness"])
def _(ctx):
    """N far beyond 64 bits: printing everything (N >= 1) or a usage error are both acceptable."""
    r = ctx.run(["--top", "99999999999999999999999"], stdin=DATA)
    if r.returncode == 0:
        compare_entries(parse_text(r), oracle(DATA), "--top <huge>")
    else:
        expect_usage_error(r, 2, "--top <huge> rejected")


# ----------------------------------------------------------------------- FR-5
@test("min_length.filters_short_words", requirements=["FR-5"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, ["--min-length", "3"], "a bb ccc dddd bb ccc\n", min_length=3)
    compare_entries(parse_text(r), [(2, "ccc"), (1, "dddd")])


@test("min_length.equals_form", requirements=["FR-5"], tags=["functional"])
def _(ctx):
    check_text(ctx, ["--min-length=2"], "a bb ccc dddd bb ccc\n", min_length=2)


@test("min_length.one_is_default", requirements=["FR-5"], tags=["functional"])
def _(ctx):
    data = random_corpus(11, words=1500)
    r1 = ctx.run(["--min-length", "1"], stdin=data)
    r0 = ctx.run([], stdin=data)
    expect_exit(r1, 0)
    expect_exit(r0, 0)
    compare_entries(parse_text(r1), parse_text(r0), "--min-length 1 vs default")


@test("min_length.boundary_inclusive", requirements=["FR-5"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, ["--min-length", "4"], "abc abcd abcde ABCD\n", min_length=4)
    compare_entries(parse_text(r), [(2, "abcd"), (1, "abcde")], "words of exactly L characters are kept")


@test("min_length.digits_count_as_characters", requirements=["FR-5"], tags=["edge_case"])
def _(ctx):
    check_text(ctx, ["--min-length", "3"], "12 123 1234 a1 a12\n", min_length=3)


@test("min_length.measured_after_splitting", requirements=["FR-5", "FR-2"], tags=["edge_case"])
def _(ctx):
    """'café' yields the word 'caf' (3 characters): it is dropped by --min-length 4."""
    r = check_text(ctx, ["--min-length", "4"], "caf\u00e9 caf\u00e9 na\u00efve d\u00e9j\u00e0 vu word\n", min_length=4)
    compare_entries(parse_text(r), [(1, "word")])


@test("min_length.filters_everything", requirements=["FR-5"], tags=["edge_case"])
def _(ctx):
    r = ctx.run(["--min-length", "100"], stdin=DATA)
    expect_exit(r, 0)
    expect_stdout(r, "", "nothing left after --min-length")


@test("min_length.applied_before_top", requirements=["FR-4", "FR-5"], tags=["functional"])
def _(ctx):
    data = "a a a a bb bb ccc\n"
    r = check_text(ctx, ["--min-length", "2", "--top", "1"], data, min_length=2, top=1)
    compare_entries(parse_text(r), [(2, "bb")], "filter by length first, then take the top entries")
    r = check_text(ctx, ["--top", "1", "--min-length", "2"], data, min_length=2, top=1,
                   what="same with the options reversed")
