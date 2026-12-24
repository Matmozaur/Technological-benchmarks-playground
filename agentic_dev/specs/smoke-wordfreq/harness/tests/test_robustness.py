"""Cross-cutting robustness: concurrent invocations, read-only working directory."""
import os
import threading

from harness_lib import expect_exit, test

from _common import compare_counts, oracle, parse_text, random_corpus


@test("robust.parallel_invocations", requirements=["FR-1", "FR-2"], tags=["concurrency"], timeout=120)
def _(ctx):
    """8 simultaneous runs on different inputs (FILE and stdin) must not interfere
    (no shared temp files, caches or locks)."""
    jobs = []
    for i in range(8):
        data = random_corpus(100 + i, words=20_000, vocab=800)
        if i % 2:
            jobs.append(([ctx.write(f"in{i}.txt", data)], None, data))
        else:
            jobs.append(([], data, data))
    results = [None] * len(jobs)

    def work(i):
        args, stdin, _ = jobs[i]
        results[i] = ctx.subject.run(args, stdin=stdin, timeout=90)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(len(jobs))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for i, (r, (_, _, data)) in enumerate(zip(results, jobs)):
        assert r is not None, f"run {i} did not complete"
        expect_exit(r, 0, f"parallel run {i}")
        compare_counts(parse_text(r), oracle(data), f"parallel run {i}")


@test("robust.unrelated_cwd", requirements=["FR-1"], tags=["robustness"])
def _(ctx):
    """The run script must work from any working directory (relative FILE resolved against it)."""
    work = ctx.path("elsewhere")
    work.mkdir()
    (work / "rel.txt").write_bytes(b"relative path relative\n")
    r = ctx.subject.run(["rel.txt"], cwd=work)
    expect_exit(r, 0, "relative FILE with cwd != subject dir")
    compare_counts(parse_text(r), oracle(b"relative path relative\n"), "relative FILE")


@test("robust.read_only_input_file", requirements=["FR-1"], tags=["robustness"])
def _(ctx):
    f = ctx.write("ro.txt", "read only file only\n")
    os.chmod(f, 0o444)
    r = ctx.run([f])
    expect_exit(r, 0, "read-only FILE")
    compare_counts(parse_text(r), oracle(b"read only file only\n"), "read-only FILE")


@test("robust.input_not_modified", requirements=["FR-1"], tags=["robustness"])
def _(ctx):
    data = random_corpus(77, words=3000)
    f = ctx.write("keep.txt", data)
    before = os.stat(f)
    r = ctx.run([f])
    expect_exit(r, 0)
    assert f.read_bytes() == data, "the input FILE was modified"
    assert os.stat(f).st_mtime_ns == before.st_mtime_ns, "the input FILE's mtime changed"


@test("robust.c_locale", requirements=["FR-2", "NFR-2"], tags=["robustness"])
def _(ctx):
    """LANG=C / LC_ALL=C (no UTF-8 locale) with non-ASCII and invalid UTF-8 input: same output."""
    data = "Env check caf\u00e9 env CHECK \u6771\u4eac\n".encode() + b"\xff\xfe tail\n"
    r = ctx.run([], stdin=data, env={"LANG": "C", "LC_ALL": "C", "LC_CTYPE": None})
    expect_exit(r, 0, "LANG=C")
    compare_counts(parse_text(r), oracle(data), "LANG=C")
