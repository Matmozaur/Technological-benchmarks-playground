#!/usr/bin/env python3
"""Send raw / malformed HTTP/1.x requests over a socket and check the server survives.

Stdlib only. The server must already be running (e.g. `PORT=18080 bash subject/scripts/run.sh &`).

    # one hand-written request (backslash escapes with --escapes)
    python3 http_raw.py --port 18080 --escapes --data 'GET /health HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n'

    # the built-in malformed-request suite (+ slowloris-lite), health checked after every case
    python3 http_raw.py --port 18080 --suite malformed --path /items --out evidence/adversarial-tester/http_raw.json

Per case it reports the status line, response size, duration, whether the server closed the
connection or kept it open until --timeout, and whether GET --health still answered 200
afterwards (health_ok_after). Verdicts:
  ok                 the expected kind of answer (4xx, or a clean close for broken syntax); healthy
  server_error       a 5xx (other than 501/505) answer to a client error   -> robustness minor/major
  unexpected_status  2xx/3xx where the case requires a 4xx                 -> check against SPEC.md
  lenient            accepted malformed HTTP syntax                        -> info
  closed_no_response well-formed request, connection dropped without an answer (handler crashed?)
  no_response        held open without an answer until --timeout (fine only for incomplete requests)
  leak               the response contains forbidden content (e.g. /etc/passwd)  -> security critical
  health_failed      health check failed after the case (server crashed/hung)    -> critical
The suite ends with `slowloris`: N connections dribble header bytes while /health is polled;
`max_health_latency_s` > 2 s or failures mean one slow client can starve everyone.
Exit status: 0 if the server is healthy at the end, 3 otherwise.
"""
from __future__ import annotations

import argparse
import codecs
import json
import socket
import sys
import threading
import time


def _read_response(sock: socket.socket, deadline: float) -> tuple[bytes, bool, bool]:
    """Read one response. Returns (data, timed_out, closed_by_server)."""
    data = b""
    need = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return data, True, False
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            return data, True, False
        except OSError:
            return data, False, True
        if not chunk:
            return data, False, True
        data += chunk
        if need is None and b"\r\n\r\n" in data:
            head, _, body = data.partition(b"\r\n\r\n")
            lower = head.lower()
            if b"transfer-encoding: chunked" in lower:
                need = -1
            else:
                need = 0
                for line in lower.split(b"\r\n"):
                    if line.startswith(b"content-length:"):
                        try:
                            need = int(line.split(b":", 1)[1].strip())
                        except ValueError:
                            need = 0
            if head.split(b" ")[1:2] in ([b"204"], [b"304"]) or head[9:10] == b"1":
                need = 0
        if need is not None:
            head, _, body = data.partition(b"\r\n\r\n")
            if need == -1 and body.endswith(b"0\r\n\r\n"):
                return data, False, False
            if need >= 0 and len(body) >= need:
                return data, False, False


def send_raw(host: str, port: int, payload: bytes, timeout: float = 5.0, slow_bps: float | None = None,
             close_after_send: bool = False) -> dict:
    t0 = time.monotonic()
    res = {"sent_bytes": len(payload), "status_line": None, "status": None, "response_bytes": 0,
           "response_head": "", "timed_out": False, "closed_by_server": False, "error": None}
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as e:
        res.update(error=f"connect: {e}", duration_s=round(time.monotonic() - t0, 4))
        return res
    try:
        if slow_bps:
            for i in range(len(payload)):
                sock.sendall(payload[i:i + 1])
                time.sleep(1.0 / slow_bps)
                if time.monotonic() - t0 > timeout:
                    break
        else:
            sock.sendall(payload)
        if close_after_send:
            sock.close()
            res["duration_s"] = round(time.monotonic() - t0, 4)
            return res
        data, timed_out, closed = _read_response(sock, time.monotonic() + timeout)
        line = data.split(b"\r\n", 1)[0].decode("latin-1") if data else None
        status = None
        if line and line.startswith("HTTP/"):
            try:
                status = int(line.split(" ")[1])
            except (IndexError, ValueError):
                pass
        res.update(status_line=line, status=status, response_bytes=len(data),
                   response_head=data[:400].decode("latin-1"), timed_out=timed_out, closed_by_server=closed)
    except OSError as e:
        res["error"] = f"io: {e}"
    finally:
        try:
            sock.close()
        except OSError:
            pass
    res["duration_s"] = round(time.monotonic() - t0, 4)
    return res


def health(host: str, port: int, path: str, timeout: float = 2.0) -> tuple[bool, int | None, float]:
    r = send_raw(host, port, f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode(), timeout)
    return r["status"] == 200, r["status"], r["duration_s"]


def suite(path: str, host: str) -> list[tuple[str, bytes, str, dict]]:
    h = f"Host: {host}\r\n"
    big = "a" * 100_000
    return [
        ("garbage_request_line", b"HELLO WORLD\r\n\r\n", "reject", {}),
        ("http09_no_version", f"GET {path}\r\n\r\n".encode(), "any", {}),
        ("unsupported_version", f"GET {path} HTTP/9.9\r\n{h}\r\n".encode(), "reject", {}),
        ("header_without_colon", f"GET {path} HTTP/1.1\r\n{h}BrokenHeader\r\n\r\n".encode(), "reject", {}),
        ("huge_header_100k", f"GET {path} HTTP/1.1\r\n{h}X-Big: {big}\r\n\r\n".encode(), "4xx_or_2xx", {}),
        ("many_headers_5000", (f"GET {path} HTTP/1.1\r\n{h}" + "".join(f"X-H{i}: v\r\n" for i in range(5000)) + "\r\n").encode(), "4xx_or_2xx", {}),
        ("huge_url_100k", f"GET {path}?q={big} HTTP/1.1\r\n{h}\r\n".encode(), "4xx_or_2xx", {}),
        ("nul_in_path", f"GET {path}\x00x HTTP/1.1\r\n{h}\r\n".encode(), "reject", {}),
        ("bad_percent_encoding", f"GET {path}/%zz%G0% HTTP/1.1\r\n{h}\r\n".encode(), "4xx", {}),
        ("path_traversal", f"GET /../../../../etc/passwd HTTP/1.1\r\n{h}\r\n".encode(), "4xx", {"forbid_body": "root:"}),
        ("path_traversal_encoded", f"GET /%2e%2e/%2e%2e/%2e%2e/etc/passwd HTTP/1.1\r\n{h}\r\n".encode(), "4xx", {"forbid_body": "root:"}),
        ("non_utf8_header_value", f"GET {path} HTTP/1.1\r\n{h}X-Bin: ".encode() + b"\xff\xfe\xc3\x28" + b"\r\n\r\n", "4xx_or_2xx", {}),
        ("bare_lf_line_endings", f"GET {path} HTTP/1.1\n{h.strip()}\n\n".encode(), "any", {}),
        ("unknown_method", f"BREW {path} HTTP/1.1\r\n{h}\r\n".encode(), "reject", {}),
        ("lowercase_method", f"get {path} HTTP/1.1\r\n{h}\r\n".encode(), "any", {}),
        ("content_length_negative", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: -1\r\n\r\n{{}}".encode(), "reject", {}),
        ("content_length_not_number", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: abc\r\n\r\n{{}}".encode(), "reject", {}),
        ("content_length_huge", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: 99999999999999999999\r\n\r\n{{}}".encode(), "4xx_or_none", {}),
        ("content_length_short_body", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{{\"a\":".encode(), "4xx_or_none", {}),
        ("invalid_chunked", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\nZZ\r\nxx\r\n0\r\n\r\n".encode(), "reject", {}),
        ("cl_and_te_smuggling", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\nGET /x HTTP/1.1\r\n\r\n".encode(), "any", {}),
        ("invalid_json_body", f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: 9\r\n\r\n{{not json".encode(), "4xx", {}),
        ("wrong_content_type", f"POST {path} HTTP/1.1\r\n{h}Content-Type: text/plain\r\nContent-Length: 2\r\n\r\nhi".encode(), "4xx_or_2xx", {}),
        ("deeply_nested_json", (f"POST {path} HTTP/1.1\r\n{h}Content-Type: application/json\r\nContent-Length: 200000\r\n\r\n" + "[" * 100000 + "]" * 100000).encode(), "4xx_or_2xx", {}),
        ("pipelined_two_requests", f"GET {path} HTTP/1.1\r\n{h}\r\nGET {path} HTTP/1.1\r\n{h}Connection: close\r\n\r\n".encode(), "any", {}),
        ("half_request_then_close", f"POST {path} HTTP/1.1\r\n{h}Content-Length: 50\r\n\r\n{{\"a\"".encode(), "any", {"close_after_send": True}),
    ]


def slowloris(host: str, port: int, health_path: str, conns: int, seconds: float) -> dict:
    socks = []
    for _ in range(conns):
        try:
            s = socket.create_connection((host, port), timeout=2)
            s.sendall(f"GET {health_path} HTTP/1.1\r\nHost: {host}\r\n".encode())
            socks.append(s)
        except OSError:
            break
    stop = threading.Event()

    def dribble() -> None:
        i = 0
        while not stop.is_set():
            for s in list(socks):
                try:
                    s.sendall(f"X-{i}: y\r\n".encode())
                except OSError:
                    socks.remove(s)
            i += 1
            stop.wait(0.5)

    t = threading.Thread(target=dribble, daemon=True)
    t.start()
    lat, fails = [], 0
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:
        ok, _, d = health(host, port, health_path, timeout=5)
        lat.append(d)
        fails += 0 if ok else 1
        time.sleep(0.5)
    stop.set()
    t.join(2)
    open_at_end = len(socks)
    for s in socks:
        try:
            s.close()
        except OSError:
            pass
    return {"name": "slowloris", "connections_opened": conns, "connections_open_at_end": open_at_end,
            "duration_s": seconds, "health_checks": len(lat), "health_failures": fails,
            "max_health_latency_s": round(max(lat), 3) if lat else None,
            "verdict": "health_failed" if fails else ("slow" if lat and max(lat) > 2 else "ok")}


def judge(expect: str, r: dict, forbid_body: str | None) -> str:
    """expect: reject      malformed HTTP syntax: 4xx or closing the connection is right
               4xx         well-formed HTTP, bad content: must answer 4xx
               4xx_or_2xx  must answer, anything but 5xx
               4xx_or_none incomplete request: waiting / timing out is fine
               any         only the health check matters"""
    st = r["status"]
    if forbid_body and forbid_body in r["response_head"]:
        return "leak"
    if st is not None and st >= 500 and st not in (501, 505):  # 501/505 are correct for unknown method/version
        return "server_error"
    if expect == "any":
        return "ok"
    if st is None:
        if expect == "4xx_or_none" or (expect == "reject" and r["closed_by_server"]):
            return "ok"
        return "closed_no_response" if r["closed_by_server"] else "no_response"
    if expect == "reject":
        return "ok" if st >= 400 else "lenient"  # accepted malformed syntax: info, rarely a defect
    if expect == "4xx":
        return "ok" if 400 <= st < 500 else "unexpected_status"
    return "ok"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--data", help="raw request text")
    src.add_argument("--file", help="file with the raw request bytes")
    src.add_argument("--suite", choices=["malformed"], help="run the built-in malformed-request suite")
    ap.add_argument("--escapes", action="store_true", help="interpret backslash escapes in --data")
    ap.add_argument("--path", default="/health", help="endpoint used by the suite (use a POST endpoint of the spec)")
    ap.add_argument("--health", default="/health")
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--slow-bps", type=float, help="send the payload at this many bytes per second")
    ap.add_argument("--slowloris-conns", type=int, default=50)
    ap.add_argument("--slowloris-seconds", type=float, default=6.0)
    ap.add_argument("--out", help="write the JSON report here")
    a = ap.parse_args(argv)

    report: dict = {"host": a.host, "port": a.port}
    ok0, st0, _ = health(a.host, a.port, a.health)
    report["health_before"] = {"ok": ok0, "status": st0}
    cases = []
    if a.suite:
        for name, payload, expect, opts in suite(a.path, a.host):
            r = send_raw(a.host, a.port, payload, a.timeout, close_after_send=opts.get("close_after_send", False))
            hok, hst, hdur = health(a.host, a.port, a.health)
            verdict = "health_failed" if not hok else judge(expect, r, opts.get("forbid_body"))
            r.update(name=name, expect=expect, health_ok_after=hok, health_status_after=hst, verdict=verdict)
            r["response_head"] = r["response_head"][:200]
            cases.append(r)
            print(f"{name:28s} status={r['status']} t={r['duration_s']}s closed={r['closed_by_server']} "
                  f"timed_out={r['timed_out']} health={hst} -> {verdict}", file=sys.stderr)
            if not hok:
                time.sleep(1)
        sl = slowloris(a.host, a.port, a.health, a.slowloris_conns, a.slowloris_seconds)
        print(f"{'slowloris':28s} conns={sl['connections_opened']} max_health_latency={sl['max_health_latency_s']}s "
              f"failures={sl['health_failures']} -> {sl['verdict']}", file=sys.stderr)
        cases.append(sl)
    else:
        payload = open(a.file, "rb").read() if a.file else (
            codecs.escape_decode(a.data.encode())[0] if a.escapes else a.data.encode())
        r = send_raw(a.host, a.port, payload, a.timeout, slow_bps=a.slow_bps)
        hok, hst, _ = health(a.host, a.port, a.health)
        r.update(name="raw", health_ok_after=hok, health_status_after=hst)
        cases.append(r)
    okn, stn, _ = health(a.host, a.port, a.health)
    report.update(cases=cases, health_after={"ok": okn, "status": stn},
                  verdicts={v: sum(1 for c in cases if c.get("verdict") == v) for v in sorted({c.get("verdict") for c in cases if c.get("verdict")})})
    text = json.dumps(report, indent=2)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
    else:
        print(text)
    return 0 if okn else 3


if __name__ == "__main__":
    sys.exit(main())
