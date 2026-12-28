"""Adapter for the teamchess_ref fixture (see specs/team-chess/harness/adapter_template.py)."""
from urllib.parse import quote

from adapter_api import Req


class Adapter:
    READY_PATH = "/health"
    UNKNOWN_GAME = "0123456789abcdef"

    def create_game(self):
        return Req("POST", "/games")

    def take_seat(self, game, player):
        return Req("POST", f"/games/{game}/seats/{quote(str(player))}")

    def view(self, game):
        return Req("GET", f"/games/{game}")

    def legal_moves(self, game, seat):
        return Req("GET", f"/games/{game}/legal-moves")

    def move(self, game, seat, frm, to):
        return Req("POST", f"/games/{game}/moves", {"from": frm, "to": to},
                   {"Authorization": f"Bearer {seat['secret']}"})

    def moves_since(self, game, seen):
        return Req("GET", f"/games/{game}/moves?since={seen}")

    def next_page(self, req, r):
        return None

    def read_game(self, r):
        return r.json()["id"]

    def read_seat(self, r, player):
        return {"player": r.json()["player"], "secret": r.json()["token"]}

    def read_view(self, r):
        d = r.json()
        return {"pieces": {p["square"]: (p["kind"], p["player"]) for p in d["pieces"]},
                "turn": d["turn"], "out": d["out"], "winner": d["winner"]}

    def read_legal_moves(self, r):
        return [(m["from"], m["to"]) for m in r.json()["moves"]]

    def read_moves_since(self, r):
        return [(m["player"], m["from"], m["to"]) for m in r.json()]

    def outcome(self, r):
        return {400: "invalid", 422: "invalid", 413: "invalid", 401: "forbidden", 404: "not_found",
                409: "conflict"}.get(r.status, "ok" if 200 <= r.status < 300 else "other")

    def reason(self, r):
        return f"{r.status} {r.json()['code']}"
