"""Adapter of the log-analyzer reference fixture (tests/fixtures/subjects/loganalyzer_ref).

CLI: `summary|top [--by ip|path|status] [--limit N] [--format text|json] [FILE...]`, as its README says.
"""
import json as _json

from adapter_api import Unsupported  # noqa: F401  (the template's import, kept for symmetry)


class Adapter:
    def summary(self, files, json=False):
        return ["summary", *(["--format", "json"] if json else []), *files]

    def top(self, by, limit, files, json=False):
        return ["top", "--by", by, "--limit", str(limit), *(["--format", "json"] if json else []), *files]

    def read_summary(self, stdout, json=False):
        if json:
            d = _json.loads(stdout)
            return {"requests": d["requests"], "malformed": d["malformed"], "unique_ips": d["unique_ips"],
                    "total_bytes": d["total_bytes"], "status": d["status"],
                    "p50": d["p50_ms"], "p90": d["p90_ms"], "p99": d["p99_ms"]}
        kv = {}
        for ln in stdout.splitlines():
            k, _, v = ln.partition(":")
            v = v.strip()
            kv[k.strip()] = None if v == "-" else int(v)
        return {"requests": kv["requests"], "malformed": kv["malformed"], "unique_ips": kv["unique_ips"],
                "total_bytes": kv["total_bytes"], "status": {f"{c}xx": kv[f"status_{c}xx"] for c in "12345"},
                "p50": kv["p50_ms"], "p90": kv["p90_ms"], "p99": kv["p99_ms"]}

    def read_top(self, stdout, json=False):
        if json:
            return [(e["key"], e["count"]) for e in _json.loads(stdout)]
        out = []
        for ln in stdout.splitlines():
            n, _, key = ln.partition("\t")
            out.append((key, int(n)))
        return out
