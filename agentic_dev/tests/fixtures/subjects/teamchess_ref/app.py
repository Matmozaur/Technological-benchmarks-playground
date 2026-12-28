"""team-chess reference implementation (stdlib only).

The board is a list of 24x24 cells: the 20x20 grid with a border of two walls, the missing
corners being walls too. A cell is WALL, None (empty) or (kind letter, player 0..7).
"""
import hmac
import json
import os
import re
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

MAX_BODY = 1 << 16
W = 24
WALL = "#"
KINDS = {"R": "rook", "N": "knight", "B": "bishop", "Q": "queen", "K": "king", "P": "pawn"}
TEAM_NAMES = ["South", "West", "North", "East"]
AHEAD = [W, 1, -W, -1]                    # index step of a pawn, by team
ROOK = [1, -1, W, -W]
BISHOP = [W + 1, W - 1, -W + 1, -W - 1]
KNIGHT = [2 * W + 1, 2 * W - 1, -2 * W + 1, -2 * W - 1, W + 2, W - 2, -W + 2, -W - 2]
SQUARE_RE = re.compile(r"([a-t])([1-9]|1[0-9]|20)")


def cell(col, row):                       # both 1..20
    return (row + 1) * W + col + 1


def missing(col, row):
    return (col < 3 or col > 18) and (row < 3 or row > 18)


NAMES = {cell(c, r): f"{chr(96 + c)}{r}" for c in range(1, 21) for r in range(1, 21) if not missing(c, r)}
CELLS = {n: i for i, n in NAMES.items()}


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Position:
    def __init__(self):
        self.b = [None if i in NAMES else WALL for i in range(W * W)]
        self.start = {}                   # start cell of a pawn -> team
        self.turn = 0
        self.out = [False] * 8
        self.winner = None
        for player in range(8):
            t, second = player % 4, player >= 4
            for k, kind in enumerate("RNBQKBNR"):
                n = k + (8 if second else 0)
                line = [cell(3 + n, 1), cell(1, 18 - n), cell(18 - n, 20), cell(20, 3 + n)][t]
                self.b[line] = (kind, player)
                self.b[line + AHEAD[t]] = ("P", player)
                self.start[line + AHEAD[t]] = t

    def reach(self, i):
        b = self.b
        kind, player = b[i]
        t = player % 4
        if kind == "P":
            step = AHEAD[t]
            if b[i + step] is None:
                yield i + step
                if self.start.get(i) == t and b[i + 2 * step] is None:
                    yield i + 2 * step
            side = 1 if step in (W, -W) else W
            for j in (i + step + side, i + step - side):
                if b[j] is not None and b[j] is not WALL and b[j][1] % 4 != t:
                    yield j
            return
        steps = {"N": KNIGHT, "R": ROOK, "B": BISHOP}.get(kind) or ROOK + BISHOP
        far = kind in "RBQ"
        for step in steps:
            j = i + step
            while b[j] is None:
                yield j
                if not far:
                    break
                j += step
            else:
                if b[j] is not WALL and b[j][1] % 4 != t:
                    yield j

    def legal(self, player):
        for i in NAMES:
            if self.b[i] is not None and self.b[i][1] == player:
                for j in self.reach(i):
                    yield i, j

    def apply(self, i, j):
        kind, player = self.b[i]
        taken = self.b[j]
        self.b[i] = None
        if kind == "P" and self.b[j + AHEAD[player % 4]] is WALL:
            kind = "Q"
        self.b[j] = (kind, player)
        if taken and taken[0] == "K":
            self.eliminate(taken[1])
        if self.winner is None:
            self.advance()

    def eliminate(self, victim):
        self.out[victim] = True
        mate = (victim + 4) % 8
        heir = None if self.out[mate] else mate
        for i in NAMES:
            if self.b[i] is not None and self.b[i][1] == victim:
                self.b[i] = None if heir is None else (self.b[i][0], heir)
        alive = {p % 4 for p in range(8) if not self.out[p]}
        if len(alive) == 1:
            self.winner = alive.pop()

    def advance(self):
        for _ in range(8):
            self.turn = (self.turn + 1) % 8
            if not self.out[self.turn] and next(self.legal(self.turn), None):
                return


class Game:
    def __init__(self, gid, path):
        self.id, self.path = gid, path
        self.lock = threading.Lock()
        self.tokens = [None] * 8
        self.moves = []                   # [player 1..8, from, to]
        self.pos = Position()
        self.f = None

    def log(self, rec):
        if self.f is None:
            self.f = open(self.path, "a", encoding="utf-8")
        self.f.write(json.dumps(rec) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())
        if len(self.moves) >= 1 and self.pos.winner is not None:
            self.f.close()
            self.f = None

    def load(self):
        with open(self.path, "rb") as f:
            data = f.read()
        good = data.rfind(b"\n") + 1      # a torn last line was never confirmed
        if good != len(data):
            with open(self.path, "r+b") as f:
                f.truncate(good)
        for line in data[:good].splitlines():
            rec = json.loads(line)
            if "seat" in rec:
                self.tokens[rec["seat"] - 1] = rec["token"]
            elif "from" in rec:
                self.moves.append([self.pos.turn + 1, rec["from"], rec["to"]])
                self.pos.apply(CELLS[rec["from"]], CELLS[rec["to"]])

    def started(self):
        return all(self.tokens)

    def sit(self, seat):
        with self.lock:
            if self.tokens[seat - 1]:
                raise ApiError(409, "seat_taken", f"seat {seat} is taken")
            token = secrets.token_urlsafe(18)
            self.log({"seat": seat, "token": token})
            self.tokens[seat - 1] = token
            return {"game": self.id, "player": seat, "token": token}

    def move(self, token, frm, to):
        with self.lock:
            player = next((p for p, t in enumerate(self.tokens) if t and hmac.compare_digest(t.encode(), token)), None)
            if player is None:
                raise ApiError(401, "not_your_seat", "this token holds no seat in this game")
            if not self.started():
                raise ApiError(409, "not_started", "some seats are still free")
            if self.pos.winner is not None:
                raise ApiError(409, "game_over", "the game is over")
            if self.pos.turn != player:
                raise ApiError(409, "not_your_turn", f"it is player {self.pos.turn + 1}'s turn")
            i, j = CELLS[frm], CELLS[to]
            if not self.pos.b[i] or self.pos.b[i][1] != player or j not in self.pos.reach(i):
                raise ApiError(422, "illegal_move", f"{frm} to {to} is not a legal move")
            self.log({"from": frm, "to": to})
            self.moves.append([player + 1, frm, to])
            self.pos.apply(i, j)
            return self.state()

    def state(self):
        pos = self.pos
        return {"id": self.id, "status": "over" if pos.winner is not None else "playing" if self.started() else "waiting",
                "freeSeats": [p + 1 for p in range(8) if not self.tokens[p]],
                "turn": pos.turn + 1 if self.started() and pos.winner is None else None,
                "out": [p + 1 for p in range(8) if pos.out[p]],
                "winner": None if pos.winner is None else TEAM_NAMES[pos.winner],
                "moves": len(self.moves),
                "pieces": [{"square": NAMES[i], "kind": KINDS[pos.b[i][0]], "player": pos.b[i][1] + 1}
                           for i in NAMES if pos.b[i] is not None]}


class Store:
    def __init__(self, data_dir):
        self.dir = os.path.join(data_dir, "games")
        os.makedirs(self.dir, exist_ok=True)
        self.games = {}
        for name in os.listdir(self.dir):
            g = Game(name.removesuffix(".jsonl"), os.path.join(self.dir, name))
            g.load()
            self.games[g.id] = g

    def create(self):
        gid = secrets.token_hex(8)
        g = Game(gid, os.path.join(self.dir, gid + ".jsonl"))
        g.log({"game": gid})
        fd = os.open(self.dir, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        self.games[gid] = g
        return g

    def get(self, gid):
        g = self.games.get(gid)
        if g is None:
            raise ApiError(404, "no_such_game", "no such game")
        return g


STORE = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *a):
        pass

    def answer(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            raise ApiError(413 if n > 0 else 400, "bad_request", "bad or too large body")
        return self.rfile.read(n)

    def dispatch(self, method):
        try:
            raw = self.body()
            u = urlsplit(self.path)
            self.answer(*self.route(method, u.path.strip("/").split("/"), parse_qs(u.query), raw))
        except ApiError as e:
            self.answer(e.status, {"code": e.code, "message": e.message})
        except Exception as e:  # noqa: BLE001
            self.answer(500, {"code": "internal", "message": str(e)})

    def route(self, method, parts, q, raw):
        if parts == ["health"] and method == "GET":
            return 200, {"status": "ok"}
        if parts[0] != "games" or len(parts) > 4:
            raise ApiError(404, "not_found", "no such path")
        if len(parts) == 1 and method == "POST":
            return 201, {"id": STORE.create().id}
        if len(parts) >= 2:
            g = STORE.get(parts[1])
            rest = parts[2:]
            if not rest and method == "GET":
                with g.lock:
                    return 200, g.state()
            if len(rest) == 2 and rest[0] == "seats" and method == "POST":
                if not re.fullmatch(r"[1-8]", rest[1]):
                    raise ApiError(400, "bad_request", "seats are 1 to 8")
                return 201, g.sit(int(rest[1]))
            if rest == ["legal-moves"] and method == "GET":
                with g.lock:
                    p = g.pos
                    ms = [] if p.winner is not None or not g.started() else p.legal(p.turn)
                    return 200, {"player": p.turn + 1, "moves": [{"from": NAMES[i], "to": NAMES[j]} for i, j in ms]}
            if rest == ["moves"] and method == "GET":
                since = (q.get("since") or ["0"])[-1]
                if not re.fullmatch(r"[0-9]{1,9}", since):
                    raise ApiError(400, "bad_request", "since is a number of moves")
                with g.lock:
                    return 200, [{"player": p, "from": a, "to": b} for p, a, b in g.moves[int(since):]]
            if rest == ["moves"] and method == "POST":
                try:
                    m = json.loads(raw.decode("utf-8"))
                except (ValueError, RecursionError):
                    raise ApiError(400, "bad_request", "the body is not JSON") from None
                if not isinstance(m, dict):
                    raise ApiError(400, "bad_request", "the body must be an object")
                for k in ("from", "to"):
                    if not isinstance(m.get(k), str) or not SQUARE_RE.fullmatch(m[k]) or m[k] not in CELLS:
                        raise ApiError(400, "bad_request", f"{k} must be a square of the board, such as \"e2\"")
                token = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
                return 200, g.move(token.encode("utf-8", "replace"), m["from"], m["to"])
        raise ApiError(404, "not_found", "no such path")

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


def main():
    global STORE
    STORE = Store(os.environ.get("DATA_DIR", "data"))
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.request_queue_size = 128
    srv = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler)
    signal.signal(signal.SIGTERM, lambda *a: (srv.server_close(), sys.exit(0)))
    srv.serve_forever()


if __name__ == "__main__":
    main()
