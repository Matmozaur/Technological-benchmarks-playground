"""FR-3: text output format and ordering (count desc, then word asc in byte order)."""
from harness_lib import expect_eq, expect_exit, expect_stdout, test

from _common import check_text, compare_entries, oracle_text, parse_text, random_corpus

SAMPLE = "the cat and The dog\nthe end\n"


@test("output.spec_example_top2", requirements=["FR-3", "FR-4"], tags=["functional"])
def _(ctx):
    r = ctx.run(["--top", "2"], stdin=SAMPLE)
    expect_exit(r, 0)
    expect_stdout(r, "3\tthe\n1\tand\n", "example from SPEC.md")


@test("output.text_format_exact", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    """Exact bytes: '<count>\\t<word>\\n' per line, nothing else (no header, no CR, no padding)."""
    r = ctx.run([], stdin="C c bb C a BB\n")   # no ties: only the format is under test
    expect_exit(r, 0)
    expect_stdout(r, "3\tc\n2\tbb\n1\ta\n", "exact text format")


@test("output.explicit_text_format", requirements=["FR-3", "FR-6"], tags=["functional"])
def _(ctx):
    data = "x y y z z z\n"
    r = ctx.run(["--format", "text"], stdin=data)
    expect_exit(r, 0)
    expect_stdout(r, oracle_text(data), "--format text")
    r = ctx.run(["--format=text"], stdin=data)
    expect_exit(r, 0)
    expect_stdout(r, oracle_text(data), "--format=text")


@test("output.sorted_by_count_desc", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, [], "c a c b c a b c d\n", ordered=True)
    compare_entries(parse_text(r), [(4, "c"), (2, "a"), (2, "b"), (1, "d")])


@test("output.ties_by_word_ascending", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, [], "pear apple fig apple pear fig banana\n", ordered=True)
    compare_entries(parse_text(r), [(2, "apple"), (2, "fig"), (2, "pear"), (1, "banana")],
                    "ties ordered by word, not by first appearance")


@test("output.ties_byte_order_digits_first", requirements=["FR-3"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, [], "zeta alpha a1 9 1a 10 Zeta\n", ordered=True)
    compare_entries(parse_text(r), [(2, "zeta"), (1, "10"), (1, "1a"), (1, "9"), (1, "a1"), (1, "alpha")],
                    "byte order: digits before letters, '10' before '9'")


@test("output.ties_prefix_ordering", requirements=["FR-3"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, [], "abcd abc ab a ABC b\n", ordered=True)
    compare_entries(parse_text(r), [(2, "abc"), (1, "a"), (1, "ab"), (1, "abcd"), (1, "b")],
                    "a prefix sorts before its extensions")


@test("output.random_corpus_matches_oracle", requirements=["FR-2", "FR-3"], tags=["functional"])
def _(ctx):
    for seed in (1, 2, 3):
        check_text(ctx, [], random_corpus(seed), ordered=True, what=f"random corpus seed={seed}")


@test("output.random_corpus_exact_bytes", requirements=["FR-3"], tags=["functional"])
def _(ctx):
    data = random_corpus(42, words=3000, vocab=150)
    r = ctx.run([], stdin=data)
    expect_exit(r, 0)
    expect_stdout(r, oracle_text(data), "exact text output on a random corpus")


@test("output.large_counts", requirements=["FR-3"], tags=["edge_case"], timeout=90)
def _(ctx):
    f = ctx.write("big.txt", b"Ab ab AB aB\n" * 300_000 + b"x\n")
    r = ctx.run([f], timeout=60)
    expect_exit(r, 0)
    compare_entries(parse_text(r), [(1_200_000, "ab"), (1, "x")], "1.2M occurrences of one word")


@test("output.deterministic", requirements=["FR-3"], tags=["robustness"])
def _(ctx):
    data = random_corpus(9, words=4000, vocab=500)
    r1 = ctx.run([], stdin=data)
    r2 = ctx.run([], stdin=data)
    expect_exit(r1, 0)
    expect_exit(r2, 0)
    expect_eq(r2.stdout_bytes == r1.stdout_bytes, True, "two runs on the same input give identical output")
