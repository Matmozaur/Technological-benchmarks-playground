"""Adapter for the meetingrooms_ref fixture (see specs/meeting-rooms/harness/adapter_template.py)."""
from urllib.parse import quote, urlencode

from adapter_api import Req


class Adapter:
    READY_PATH = "/health"
    UNKNOWN_BOOKING_ID = "999999"

    def list_rooms(self):
        return Req("GET", "/rooms")

    def free_time(self, room, day):
        return Req("GET", f"/rooms/{quote(room)}/free?{urlencode({'date': day})}")

    def book(self, room, start, end, attendees, key=None):
        return Req("POST", "/bookings", {"room": room, "start": start, "end": end, "attendees": attendees},
                   {"Idempotency-Key": key} if key else None)

    def get_booking(self, booking):
        return Req("GET", f"/bookings/{booking['id']}")

    def cancel(self, booking):
        return Req("DELETE", f"/bookings/{booking['id']}")

    def find_bookings(self, start, end, room=None):
        q = {"from": start, "to": end, **({"room": room} if room else {})}
        return Req("GET", f"/bookings?{urlencode(q)}")

    def next_page(self, req, r):
        return None

    def read_rooms(self, r):
        return r.json()

    def read_free_time(self, r):
        return [(f["start"], f["end"]) for f in r.json()["free"]]

    def read_booking(self, r):
        return r.json()

    def read_bookings(self, r):
        return r.json()

    def is_cancelled(self, booking):
        return False

    def outcome(self, r):
        return {400: "invalid", 413: "invalid", 404: "not_found", 409: "conflict",
                503: "unavailable"}.get(r.status, "ok" if 200 <= r.status < 300 else "other")
