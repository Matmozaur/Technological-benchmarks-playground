"""FR-6: --format json (shape, order, counting rules)."""
from harness_lib import expect_eq, expect_exit, expect_json, test

from _common import check_json, oracle_json, random_corpus

SAMPLE = "the cat and The dog\nthe end\n"


@test("json.spec_example", requirements=["FR-6"], tags=["functional"])
def _(ctx):
    doc = check_json(ctx, ["--top", "2", "--format", "json"], SAMPLE, top=2)
    expect_eq(doc, {"total_words": 7, "unique_words": 5,
                    "top": [{"word": "the", "count": 3}, {"word": "and", "count": 1}]}, "JSON from SPEC.md")


@test("json.shape_exact_keys", requirements=["FR-6"], tags=["functional"])
def _(ctx):
    r = ctx.run(["--format", "json"], stdin=SAMPLE)
    expect_exit(r, 0)
    doc = expect_json(r)
    assert isinstance(doc, dict), f"expected a JSON object, got {type(doc).__name__}"
    expect_eq(sorted(doc), ["top", "total_words", "unique_words"], "top-level keys")
    for key in ("total_words", "unique_words"):
        assert type(doc[key]) is int, f"{key} must be a JSON integer, got {doc[key]!r}"
    assert isinstance(doc["top"], list) and doc["top"], f"'top' must be a non-empty list, got {doc['top']!r:.200}"
    for item in doc["top"]:
        assert isinstance(item, dict), f"'top' items must be objects, got {item!r}"
        expect_eq(sorted(item), ["count", "word"], "keys of a 'top' item")
        assert type(item["word"]) is str and type(item["count"]) is int, \
            f"'word' must be a string and 'count' an integer: {item!r}"


@test("json.single_object_then_newline", requirements=["FR-6"], tags=["functional"])
def _(ctx):
    r = ctx.run(["--format", "json"], stdin=SAMPLE)
    expect_exit(r, 0)
    assert r.stdout.endswith("\n"), f"JSON output must end with a newline: {r.stdout[-80:]!r}"
    doc = expect_json(r)  # one JSON document, nothing before or after it (whitespace aside)
    assert isinstance(doc, dict), "the JSON document must be an object"


@test("json.order_and_counts_match_text", requirements=["FR-6", "FR-3"], tags=["functional"])
def _(ctx):
    for seed in (21, 22):
        check_json(ctx, ["--format", "json"], random_corpus(seed), what=f"random corpus seed={seed}")


@test("json.empty_input", requirements=["FR-6"], tags=["edge_case"])
def _(ctx):
    r = ctx.run(["--format", "json"], stdin=b"")
    expect_exit(r, 0)
    expect_eq(expect_json(r), {"total_words": 0, "unique_words": 0, "top": []}, "JSON for empty input")


@test("json.no_words_input", requirements=["FR-6", "FR-2"], tags=["edge_case"])
def _(ctx):
    r = ctx.run(["--format", "json"], stdin=b" ,.;\n\t\xc3\xa9 ")
    expect_exit(r, 0)
    expect_eq(expect_json(r), {"total_words": 0, "unique_words": 0, "top": []}, "JSON for input without words")


@test("json.counts_after_min_length_before_top", requirements=["FR-6", "FR-5", "FR-4"], tags=["functional"])
def _(ctx):
    data = "a a a a bb bb ccc dddd dddd dddd\n"
    doc = check_json(ctx, ["--format", "json", "--min-length", "2", "--top", "1"], data, min_length=2, top=1)
    expect_eq((doc["total_words"], doc["unique_words"]), (6, 3),
              "(total_words, unique_words) after --min-length 2, before --top 1")


@test("json.top_truncates_only_the_list", requirements=["FR-6", "FR-4"], tags=["functional"])
def _(ctx):
    data = random_corpus(23, words=2000)
    doc = check_json(ctx, ["--format=json", "--top=5"], data, top=5)
    exp = oracle_json(data)
    expect_eq(doc["unique_words"], exp["unique_words"], "unique_words is not affected by --top")
    expect_eq(len(doc["top"]), 5, "len(top) with --top 5")


@test("json.min_length_filters_everything", requirements=["FR-6", "FR-5"], tags=["edge_case"])
def _(ctx):
    r = ctx.run(["--format", "json", "--min-length", "50"], stdin=SAMPLE)
    expect_exit(r, 0)
    expect_eq(expect_json(r), {"total_words": 0, "unique_words": 0, "top": []}, "everything filtered")
