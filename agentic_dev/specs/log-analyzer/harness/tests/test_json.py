"""FR-5: --format json for both subcommands."""
from harness_lib import expect_exit, test

from _common import expect_json_doc, line, oracle_summary, oracle_top, random_log

LOG = random_log(21, 1500)


def summary_doc(s):
    return {"requests": s["requests"], "malformed": s["malformed"], "unique_ips": s["unique_ips"],
            "total_bytes": s["total_bytes"], "status": {f"{c}xx": s[f"status_{c}xx"] for c in "12345"},
            "p50_ms": s["p50_ms"], "p90_ms": s["p90_ms"], "p99_ms": s["p99_ms"]}


@test("json.summary", requirements=["FR-5", "FR-3"], tags=["functional"])
def _(ctx):
    r = ctx.run(["summary", "--format", "json"], stdin=LOG.encode())
    expect_exit(r, 0)
    doc, exp = expect_json_doc(r, "summary json"), summary_doc(oracle_summary(LOG))
    assert doc == exp, f"summary json: expected {exp}, got {str(doc)[:600]}"


@test("json.summary_empty_has_nulls", requirements=["FR-5", "FR-3"], tags=["functional"])
def _(ctx):
    r = ctx.run(["summary", "--format=json"], stdin=b"")
    expect_exit(r, 0)
    doc, exp = expect_json_doc(r, "summary json"), summary_doc(oracle_summary(""))
    assert doc == exp, f"summary json of empty input: expected {exp}, got {str(doc)[:600]}"


@test("json.top", requirements=["FR-5", "FR-4"], tags=["functional"])
def _(ctx):
    r = ctx.run(["top", "--format", "json", "--by", "ip", "--limit", "5"], stdin=LOG.encode())
    expect_exit(r, 0)
    doc = expect_json_doc(r, "top json")
    exp = [{"key": k, "count": n} for n, k in oracle_top(LOG, "ip", 5)]
    assert doc == exp, f"top json: expected {exp}, got {str(doc)[:600]}"


@test("json.top_status_keys_are_strings", requirements=["FR-5", "FR-4"], tags=["functional"])
def _(ctx):
    r = ctx.run(["top", "--by", "status", "--format", "json"], stdin=(line(status=404) * 2 + line()).encode())
    expect_exit(r, 0)
    doc = expect_json_doc(r, "top json")
    assert doc == [{"key": "404", "count": 2}, {"key": "200", "count": 1}], f"got {str(doc)[:300]}"


@test("json.top_empty_is_empty_array", requirements=["FR-5", "FR-4"], tags=["functional"])
def _(ctx):
    r = ctx.run(["top", "--format", "json"], stdin=b"")
    expect_exit(r, 0)
    assert expect_json_doc(r, "top json") == [], f"expected [], got {r.stdout[:200]!r}"
