import threading
import time

from harness_lib import expect, expect_eq, test

from _common import (at, body, cancel, check_booking, expect_error, expect_status, gone, kill9, list_bookings,
                     make_booking, post_booking, service, start_server)
from directory_mock import Directory


def _dir():
    return Directory(latency=0.02, rate=50, burst=50).start()


@test("persist.restart_keeps_bookings", requirements=["FR-2"], tags=["functional"], timeout=180)
def restart(ctx):
    d = _dir()
    try:
        with service(ctx, d) as (srv, _, data):
            a = make_booking(srv, "r-aquarium", at("09:00"), at("10:00"), 3)
            b = make_booking(srv, "r-hall", at("12:00"), at("14:00"), 20)
            c = make_booking(srv, "r-booth", at("10:00"), at("11:00"), 2)
            cancel(srv, c["id"])
            expect(srv.stop(grace_s=10.0)["graceful"], "SIGTERM")
        with start_server(ctx, d, data) as srv:
            expect_eq([str(x["id"]) for x in list_bookings(srv)], [str(a["id"]), str(b["id"])], "bookings after restart")
            r = srv.get(f"/bookings/{b['id']}")
            expect_status(r, 200, "GET after restart")
            check_booking(body(r), "r-hall", at("12:00"), at("14:00"), 20, "booking after restart")
            expect(gone(srv, c["id"]), "the cancellation survived the restart")
            make_booking(srv, "r-booth", at("10:00"), at("11:00"), 2)
    finally:
        d.stop()


@test("persist.crash_during_writes", requirements=["FR-2"], tags=["robustness"], timeout=180)
def crash_during_writes(ctx):
    d = _dir()
    confirmed: list[tuple[str, str, str]] = []
    try:
        with service(ctx, d) as (srv, _, data):
            stop = threading.Event()

            def writer(w: int) -> None:
                k = 0
                while not stop.is_set() and k < 400:
                    day = f"2027-{4 + w:02d}-{1 + k // 14:02d}"
                    start = at(f"{7 + k % 14:02d}:00", day)
                    end = at(f"{8 + k % 14:02d}:00", day)
                    try:
                        r = post_booking(srv, "r-hall", start, end, 1, timeout=5)
                    except Exception:  # noqa: BLE001
                        return
                    if r.status == 201:
                        try:
                            confirmed.append((str(r.json()["id"]), start, end))
                        except Exception:  # noqa: BLE001
                            pass
                    elif r.status == 0:
                        return
                    k += 1

            threads = [threading.Thread(target=writer, args=(w,), daemon=True) for w in range(4)]
            for t in threads:
                t.start()
            time.sleep(1.5)
            kill9(srv)
            stop.set()
            for t in threads:
                t.join(10)
        expect(len(confirmed) >= 4, f"too few bookings confirmed before the crash: {len(confirmed)}")
        with start_server(ctx, d, data) as srv:
            listed = {str(b["id"]) for b in list_bookings(srv, "?room=r-hall")}
            lost = [i for i, _, _ in confirmed if i not in listed]
            expect(not lost, f"{len(lost)} of {len(confirmed)} confirmed bookings lost in a crash, e.g. {lost[:5]}")
            _, start, end = confirmed[0]
            expect_error(post_booking(srv, "r-hall", start, end), 409, "a confirmed slot is still taken after the crash")
    finally:
        d.stop()


@test("persist.crash_after_cancel", requirements=["FR-2"], tags=["robustness"], timeout=180)
def crash_after_cancel(ctx):
    d = _dir()
    try:
        with service(ctx, d) as (srv, _, data):
            b = make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
            cancel(srv, b["id"])
            kill9(srv)
        with start_server(ctx, d, data) as srv:
            expect(gone(srv, b["id"]), "a cancellation confirmed before the crash was lost")
            make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
    finally:
        d.stop()


@test("persist.ids_never_reused", requirements=["FR-2"], tags=["edge_case"], timeout=180)
def ids_never_reused(ctx):
    d = _dir()
    try:
        with service(ctx, d) as (srv, _, data):
            old = [make_booking(srv, "r-aquarium", at(f"{h:02d}:00"), at(f"{h + 1:02d}:00")) for h in (9, 10, 11)]
            cancel(srv, old[-1]["id"])
            again = make_booking(srv, "r-aquarium", at("12:00"), at("13:00"))
            expect(str(again["id"]) not in {str(b["id"]) for b in old}, f"id {again['id']} reused after a cancel")
            old.append(again)
            cancel(srv, again["id"])
            kill9(srv)
        with start_server(ctx, d, data) as srv:
            new = make_booking(srv, "r-aquarium", at("11:00"), at("12:00"))
            expect(str(new["id"]) not in {str(b["id"]) for b in old}, f"id {new['id']} was used before the restart")
    finally:
        d.stop()


@test("persist.data_dir_created_and_isolated", requirements=["FR-2", "IR-1"], tags=["edge_case"], timeout=180)
def data_dir(ctx):
    d = _dir()
    try:
        nested = ctx.path("deep") / "a" / "b"
        with service(ctx, d, nested) as (srv, _, _data):
            make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
        expect(nested.is_dir(), "DATA_DIR was not created")
        with start_server(ctx, d, ctx.path("other")) as srv:
            expect_eq(list_bookings(srv), [], "a different DATA_DIR starts empty")
            make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
    finally:
        d.stop()
