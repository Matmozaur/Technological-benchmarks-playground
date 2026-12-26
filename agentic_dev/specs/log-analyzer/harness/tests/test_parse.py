"""FR-2: which lines are requests. Every case is checked through summary counts."""
from harness_lib import test

from _common import check_summary, line

VALID = [
    line(ts="2024-02-29T23:59:59Z"), line(ts="2000-02-29T00:00:00Z"), line(ts="1970-01-01T00:00:00Z"),
    line(ts="9999-12-31T23:59:59Z"), line(ip="::1"), line(ip="FE80::aB:1"), line(ip="1.2.3.4.5"),
    line(method="PURGE"), line(method="X"), line(path="/"), line(path="/a?b=c&d=%20#x"),
    line(path="/~!$'()*+,;=:@[]{}|\\^`\"<>"), line(status=100), line(status=599), line(nbytes="0"),
    line(nbytes="999999999999"), line(ms="0"), line(ms="999999999"), line(nbytes="007", ms="0042"),
]
INVALID_TIME = [
    line(ts="2026-02-29T09:00:00Z"), line(ts="2100-02-29T09:00:00Z"), line(ts="1969-12-31T23:59:59Z"),
    line(ts="2026-13-01T09:00:00Z"), line(ts="2026-00-10T09:00:00Z"), line(ts="2026-04-31T09:00:00Z"),
    line(ts="2026-01-00T09:00:00Z"), line(ts="2026-01-01T24:00:00Z"), line(ts="2026-01-01T09:60:00Z"),
    line(ts="2026-01-01T09:00:60Z"), line(ts="2026-01-01T09:00:00"), line(ts="2026-01-01T09:00:00z"),
    line(ts="2026-01-01 09:00:00Z"), line(ts="2026-1-01T09:00:00Z"), line(ts="10000-01-01T09:00:00Z"),
    line(ts="2026-01-01T09:00:00+00:00"),
]
INVALID_FIELDS = [
    line(ip=""), line(ip="10.0.0.x"), line(ip="host"), line(method="get"), line(method="GE1"),
    line(path="index.html"), line(path="*"), line(status=99), line(status=600), line(status="2000"),
    line(status="20"), line(status="2x0"), line(nbytes="-"), line(nbytes="1000000000000"), line(nbytes="-5"),
    line(ms="1000000000"), line(ms="1.5"), line(ms=""),
]
INVALID_SHAPE = [
    "garbage\n", " " + line(), line()[:-1] + " \n", line().replace(" ", "  ", 1), line().replace(" ", "\t", 1),
    line()[:-1] + " 7\n", " ".join(line().split(" ")[:6]) + "\n", line()[:-1] + "\r\r\n", "-\n", " \n",
]
NON_ASCII = [
    line(path="/caf\u00e9"), line(path="/a\u00a0b"), line(ip="10.0.0.1\u200b"),
]


def mixed(bad):
    return line(ip="10.1.1.1") + "".join(bad) + line(ip="10.1.1.2", ms=30)


@test("parse.valid_edge_values", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], "".join(VALID), keys=["requests", "malformed", "unique_ips", "total_bytes"])


@test("parse.invalid_timestamps", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], mixed(INVALID_TIME), keys=["requests", "malformed"])


@test("parse.invalid_field_values", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], mixed(INVALID_FIELDS), keys=["requests", "malformed"])


@test("parse.invalid_line_shape", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], mixed(INVALID_SHAPE), keys=["requests", "malformed"])


@test("parse.non_ascii_is_malformed", requirements=["FR-2"], tags=["functional"])
def _(ctx):
    check_summary(ctx, [], mixed(NON_ASCII), keys=["requests", "malformed"])


@test("parse.invalid_utf8_and_nul", requirements=["FR-2"], tags=["robustness"])
def _(ctx):
    data = (line().encode() + b"2026-03-14T09:00:00Z 10.0.0.1 GET /\xff\xfe 200 1 1\n" + b"\x00\x01\x02\n"
            + line(ip="10.0.0.3").replace("GET", "G\x00T").encode() + line(ip="10.0.0.4").encode())
    check_summary(ctx, [], data, keys=["requests", "malformed", "unique_ips"])
