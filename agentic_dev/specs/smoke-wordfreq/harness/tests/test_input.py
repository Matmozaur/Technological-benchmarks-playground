"""FR-1: input from FILE, stdin, or '-'; options and FILE in any order."""
import os
import threading
import time

from harness_lib import expect_exit, expect_stdout, skip, test

from _common import check_json, check_text, compare_counts, oracle, parse_text

SAMPLE = "the cat and The dog\nthe end\n"


@test("input.file_argument", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    f = ctx.write("in.txt", "b a b c b a\n")
    check_text(ctx, [f], "b a b c b a\n", stdin=False)


@test("input.stdin_when_no_file", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    check_text(ctx, [], "red green red blue red green\n")


@test("input.dash_reads_stdin", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    check_text(ctx, ["-"], "one two two three three three\n")


@test("input.dash_with_options_any_order", requirements=["FR-1", "FR-4"], tags=["functional"])
def _(ctx):
    data = "x y y z z z\n"
    check_text(ctx, ["-", "--top", "2"], data, top=2, what="'- --top 2'")
    check_text(ctx, ["--top", "2", "-"], data, top=2, what="'--top 2 -'")


@test("input.file_ignores_stdin", requirements=["FR-1"], tags=["edge_case"])
def _(ctx):
    f = ctx.write("in.txt", "filewords filewords\n")
    r = ctx.run([f], stdin=b"stdinwords stdinwords stdinwords\n")
    expect_exit(r, 0)
    compare_counts(parse_text(r), [(2, "filewords")], "FILE given: stdin must be ignored")


@test("input.options_after_file", requirements=["FR-1", "FR-4"], tags=["functional"])
def _(ctx):
    data = "p q q r r r s s s s\n"
    f = ctx.write("in.txt", data)
    check_text(ctx, [f, "--top", "2"], data, stdin=False, top=2, what="'FILE --top 2'")
    check_text(ctx, ["--top", "2", f], data, stdin=False, top=2, what="'--top 2 FILE'")
    check_text(ctx, [f, "--top=2"], data, stdin=False, top=2, what="'FILE --top=2'")


@test("input.options_mixed_order", requirements=["FR-1", "FR-4", "FR-5", "FR-6"], tags=["functional"])
def _(ctx):
    data = "a bb bb ccc ccc ccc dddd\n"
    f = ctx.write("in.txt", data)
    check_json(ctx, ["--format", "json", f, "--min-length", "2", "--top=2"], data, stdin=False,
               min_length=2, top=2, what="'--format json FILE --min-length 2 --top=2'")


@test("input.path_with_spaces_and_unicode", requirements=["FR-1"], tags=["edge_case"])
def _(ctx):
    f = ctx.write("dir with space/my file \u00e9\u00e8 \u6587.txt", "spaced path spaced\n")
    check_text(ctx, [f], "spaced path spaced\n", stdin=False)


@test("input.empty_file", requirements=["FR-1", "FR-3"], tags=["edge_case"])
def _(ctx):
    f = ctx.write("empty.txt", b"")
    r = ctx.run([f])
    expect_exit(r, 0)
    expect_stdout(r, "", "empty input prints nothing")


@test("input.empty_stdin", requirements=["FR-1", "FR-3"], tags=["edge_case"])
def _(ctx):
    r = ctx.run([], stdin=b"")
    expect_exit(r, 0)
    expect_stdout(r, "", "empty input prints nothing")


@test("input.dev_null_file", requirements=["FR-1", "FR-3"], tags=["edge_case"])
def _(ctx):
    if not os.path.exists("/dev/null"):
        skip("/dev/null not available")
    r = ctx.run(["/dev/null"])
    expect_exit(r, 0)
    expect_stdout(r, "", "empty input prints nothing")


@test("input.no_trailing_newline", requirements=["FR-1", "FR-2"], tags=["edge_case"])
def _(ctx):
    check_text(ctx, [], "last word without newline word")
    f = ctx.write("in.txt", "tail tail")
    check_text(ctx, [f], "tail tail", stdin=False, what="FILE without trailing newline")


@test("input.large_stdin_pipe", requirements=["FR-1"], tags=["robustness"], timeout=90)
def _(ctx):
    line = b"alpha beta gamma delta alpha beta alpha 12345 Zeta zeta\n"
    data = line * (8 * 1024 * 1024 // len(line))
    r = ctx.run([], stdin=data, timeout=60)
    expect_exit(r, 0, "8 MB through a pipe")
    compare_counts(parse_text(r), oracle(data), "8 MB through a pipe")


@test("input.named_pipe_file", requirements=["FR-1"], tags=["robustness"])
def _(ctx):
    """FILE may be a FIFO (not seekable, size unknown): it must still be read as a stream."""
    if not hasattr(os, "mkfifo"):
        skip("no mkfifo on this platform")
    fifo = ctx.path("input.fifo")
    os.mkfifo(fifo)
    data = b"stream me stream me stream\n" * 2000
    state = {"error": None}

    def feed():
        deadline = time.monotonic() + 20
        fd = None
        while time.monotonic() < deadline:  # wait (non-blocking) for the subject to open it
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError:
                time.sleep(0.01)
        if fd is None:
            state["error"] = "subject never opened the FIFO"
            return
        os.set_blocking(fd, True)
        try:
            os.write(fd, data)
        except OSError as e:
            state["error"] = f"write failed: {e}"
        finally:
            os.close(fd)

    t = threading.Thread(target=feed, daemon=True)
    t.start()
    r = ctx.run([fifo], timeout=25)
    t.join(2)
    expect_exit(r, 0, "reading a named pipe")
    compare_counts(parse_text(r), oracle(data), "named pipe input")


@test("input.json_from_file", requirements=["FR-1", "FR-6"], tags=["functional"])
def _(ctx):
    f = ctx.write("in.txt", SAMPLE)
    check_json(ctx, [f, "--format", "json", "--top", "1"], SAMPLE, stdin=False, top=1,
               what="'FILE --format json --top 1'")
