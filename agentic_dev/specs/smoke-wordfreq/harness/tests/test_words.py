"""FR-2 (word splitting, case-insensitive counting) and NFR-2 (invalid UTF-8 never crashes)."""
import random

from harness_lib import expect_exit, expect_no_crash, expect_stdout, test

from _common import check_text, compare_counts, oracle, parse_text


@test("words.case_insensitive", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, [], "The THE the tHe ThE\n")
    compare_counts(parse_text(r), [(5, "the")])


@test("words.printed_lowercase", requirements=["FR-2", "FR-3"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, [], "HELLO World WORLD Mixed\n")
    compare_counts(parse_text(r), [(2, "world"), (1, "hello"), (1, "mixed")])


@test("words.punctuation_separators", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    check_text(ctx, [], 'hello,world;foo.bar!baz?qux(x)[y]{z}<a>"b"\'c\'/d\\e|f@g#h$i%j^k&l*m+n=o~p`q:r\n')


@test("words.underscore_hyphen_apostrophe", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, [], "snake_case kebab-case don't O'Neil e-mail\n")
    got = dict((w, n) for n, w in parse_text(r))
    assert got.get("case") == 2 and got.get("don") == 1 and got.get("t") == 1 and "snake_case" not in got, \
        f"'_', '-' and apostrophes are separators: got {got}"


@test("words.digits_are_words", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, [], "2024 42 007 7 007 2024 2024\n")
    compare_counts(parse_text(r), [(3, "2024"), (2, "007"), (1, "42"), (1, "7")],
                   "digit-only words, leading zeros kept")


@test("words.alphanumeric_mix", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    r = check_text(ctx, [], "abc123 123abc a1b2c3 ABC123 x9\n")
    compare_counts(parse_text(r), [(2, "abc123"), (1, "123abc"), (1, "a1b2c3"), (1, "x9")])


@test("words.only_separators", requirements=["FR-2", "FR-3"], tags=["edge_case"])
def _(ctx):
    r = ctx.run([], stdin=b"!!! ... ,,, \t\n -- ** // \xc3\xa9\xe2\x80\x94 \r\n\x00")
    expect_exit(r, 0)
    expect_stdout(r, "", "input without words prints nothing")


@test("words.whitespace_variants", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    check_text(ctx, [], b"a\tb\x0bc\x0cd  e\r\nf\rg\n\n\nh   \t a")


@test("words.crlf_line_endings", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, [], b"one\r\ntwo\r\none\r\n")
    compare_counts(parse_text(r), [(2, "one"), (1, "two")], "CRLF input")


@test("words.nul_and_control_bytes", requirements=["FR-2", "NFR-2"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, [], b"a\x00b\x00a\x01c\x7fd\x1b[0me\x00\x00\x00a")
    compare_counts(parse_text(r), [(3, "a"), (1, "0me"), (1, "b"), (1, "c"), (1, "d")])


@test("words.non_ascii_letters_are_separators", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    r = check_text(ctx, [], "caf\u00e9 na\u00efve stra\u00dfe \u00d8resund se\u00f1or\n")
    got = sorted(w for _, w in parse_text(r))
    assert got == sorted(["caf", "na", "ve", "stra", "e", "resund", "se", "or"]), \
        f"non-ASCII letters must split words (caf\u00e9 -> caf): got {got}"


@test("words.cjk_and_emoji_separators", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    check_text(ctx, [], "\u6771\u4eacabc\u6771\u4eac \U0001F600def\U0001F600 \ufb01x \u0410\u0411\u0412 abc\n")


@test("words.unicode_case_mapping_traps", requirements=["FR-2"], tags=["edge_case"])
def _(ctx):
    """Unicode-aware lower-casing must not turn non-ASCII letters into ASCII ones:
    KELVIN SIGN (lowercases to 'k'), LATIN CAPITAL I WITH DOT ABOVE, long s, fullwidth
    letters and non-ASCII digits are all separators."""
    data = "\u212aelvin \u0130stanbul \u017ftop \uff21\uff22\uff23 \u0661\u0662\u0663 \u0969 x\u0130y\n"
    r = check_text(ctx, [], data)
    got = sorted(w for _, w in parse_text(r))
    assert got == ["elvin", "stanbul", "top", "x", "y"], f"got {got}"


@test("words.invalid_utf8_bytes", requirements=["NFR-2", "FR-2"], tags=["robustness"])
def _(ctx):
    data = (b"abc\xff\xfedef\xc3(ghi\xe2\x82jkl\xed\xa0\x80mno\xf8\x88\x80\x80\x80pqr"
            b"\xc0\xafstu\x80\x80vwx\xf4\x90\x80\x80yz\xc3")
    r = ctx.run([], stdin=data)
    expect_no_crash(r, "invalid UTF-8 input")
    expect_exit(r, 0, "invalid UTF-8 input")
    compare_counts(parse_text(r), oracle(data), "invalid UTF-8 bytes are separators")


@test("words.invalid_utf8_file", requirements=["NFR-2", "FR-1"], tags=["robustness"])
def _(ctx):
    data = b"\xff\xfe\x00h\x00i\x00 \x00t\x00h\x00e\x00r\x00e\x00\n\x00latin1 caf\xe9 na\xefve\n"
    f = ctx.write("utf16_and_latin1.txt", data)
    r = ctx.run([f])
    expect_no_crash(r, "UTF-16/Latin-1 bytes in FILE")
    expect_exit(r, 0, "UTF-16/Latin-1 bytes in FILE")
    compare_counts(parse_text(r), oracle(data), "non-UTF-8 FILE")


@test("words.random_binary_input", requirements=["NFR-2", "FR-2"], tags=["robustness"], timeout=90)
def _(ctx):
    rng = random.Random(20261224)
    data = bytes(rng.getrandbits(8) for _ in range(1 << 20))
    f = ctx.write("random.bin", data)
    r = ctx.run([f], timeout=60)
    expect_no_crash(r, "1 MiB of random bytes")
    expect_exit(r, 0, "1 MiB of random bytes")
    compare_counts(parse_text(r), oracle(data), "random binary input")


@test("words.long_word_10mb", requirements=["FR-2"], tags=["robustness"], timeout=90)
def _(ctx):
    """A single 10 MB word (no separators) followed by a short one: no token-length limit."""
    n = 10 * 1024 * 1024
    f = ctx.path("long.txt")
    with open(f, "wb") as fh:
        fh.write(b"Ab" * (n // 2))
        fh.write(b" b\n")
    r = ctx.run([f], timeout=60)
    expect_no_crash(r, "10 MB word")
    expect_exit(r, 0, "10 MB word")
    entries = sorted(parse_text(r), key=lambda e: -len(e[1]))
    assert len(entries) == 2, f"expected 2 words (the 10 MB one and 'b'), got {len(entries)}: " \
                              f"{[(c, w[:20] + ('...' if len(w) > 20 else ''), len(w)) for c, w in entries[:5]]}"
    (c1, w1), (c2, w2) = entries
    assert (c1, len(w1), w1[:4]) == (1, n, "abab") and (c2, w2) == (1, "b"), \
        f"expected (1, <10 MB 'abab...'), (1, 'b'); got ({c1}, len {len(w1)}, {w1[:10]!r}...), ({c2}, {w2[:20]!r})"


@test("words.many_unique_words", requirements=["FR-2"], tags=["robustness"], timeout=90)
def _(ctx):
    rng = random.Random(7)
    letters = "abcdefghijklmnopqrstuvwxyz"
    words = {"".join(rng.choice(letters) for _ in range(8)) for _ in range(200_000)}
    ordered = sorted(words)
    rng.shuffle(ordered)
    data = ("\n".join(w if i % 3 else w.upper() for i, w in enumerate(ordered)) + "\n").encode()
    f = ctx.write("unique.txt", data)
    r = ctx.run([f], timeout=60)
    expect_exit(r, 0, "200k unique words")
    compare_counts(parse_text(r), oracle(data), "200k unique words")


@test("words.word_spanning_buffer_boundaries", requirements=["FR-2"], tags=["edge_case"], timeout=90)
def _(ctx):
    """Words straddling every power-of-two offset from 1 KiB to 4 MiB (typical read-buffer
    sizes) must not be split in two."""
    size = (4 << 20) + 4096
    buf = bytearray(b"x " * (size // 2))
    k = 1024
    while k <= (4 << 20):
        word = b"Boundary%dWord" % k
        start = k - len(word) // 2
        buf[start - 1] = 0x20
        buf[start:start + len(word)] = word
        buf[start + len(word)] = 0x20
        k *= 2
    data = bytes(buf)
    f = ctx.write("boundaries.txt", data)
    r = ctx.run([f], timeout=60)
    expect_exit(r, 0)
    compare_counts(parse_text(r), oracle(data), "words across buffer boundaries (FILE)")
    r = ctx.run([], stdin=data, timeout=60)
    expect_exit(r, 0)
    compare_counts(parse_text(r), oracle(data), "words across buffer boundaries (stdin pipe)")
