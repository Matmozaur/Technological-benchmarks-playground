"""Process-tree measurement and process-group control (Linux, stdlib only).

* :class:`TreeSampler` polls ``/proc`` every ~20 ms and records the peak resident
  set size of a process *and all of its descendants* (sum of ``VmRSS`` over the
  tree at each sample; also the per-process ``VmHWM`` high-water marks, which
  catch spikes that happen between two samples).
* :func:`kill_group` / :func:`terminate_group` signal a whole process group
  (subjects are always started with ``start_new_session=True``, so the group id
  equals the pid of the started process).
"""
from __future__ import annotations

import os
import resource
import signal
import threading
import time
from typing import Iterable

__all__ = [
    "TreeSampler", "tree_pids", "proc_mem_kb", "kill_group", "terminate_group",
    "pid_alive", "children_maxrss_kb",
]

_PROC = "/proc"


def _read_stat(pid: int) -> tuple[int, int, int, str] | None:
    """(ppid, pgrp, session, state) of ``pid`` or None if it is gone."""
    try:
        with open(f"{_PROC}/{pid}/stat", "rb") as f:
            data = f.read()
    except OSError:
        return None
    # comm may contain spaces/parentheses: everything after the LAST ')' is fixed.
    rpar = data.rfind(b")")
    if rpar < 0:
        return None
    fields = data[rpar + 2:].split()
    try:
        return int(fields[1]), int(fields[2]), int(fields[3]), fields[0].decode("ascii", "replace")
    except (IndexError, ValueError):
        return None


def tree_pids(root: int) -> set[int]:
    """Pids of ``root`` and every live process related to it.

    A process belongs to the tree when it is in ``root``'s session or process
    group (subjects get their own session, so orphans re-parented to init are
    still found) or descends from a member via the parent-pid chain (catches
    children that called ``setsid`` themselves).
    """
    members: set[int] = set()
    parent: dict[int, int] = {}
    try:
        entries = os.listdir(_PROC)
    except OSError:
        return {root}
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        st = _read_stat(pid)
        if st is None:
            continue
        ppid, pgrp, sid, state = st
        if state in ("Z", "X"):
            continue
        parent[pid] = ppid
        if pid == root or sid == root or pgrp == root:
            members.add(pid)
    # descendants by ppid chain (bounded fixed-point iteration)
    changed = True
    while changed:
        changed = False
        for pid, ppid in parent.items():
            if pid not in members and ppid in members:
                members.add(pid)
                changed = True
    return members


def proc_mem_kb(pid: int) -> tuple[int, int]:
    """(VmRSS, VmHWM) of ``pid`` in kB; (0, 0) when unavailable (gone / kernel thread)."""
    rss = hwm = 0
    try:
        with open(f"{_PROC}/{pid}/status", "rb") as f:
            for line in f:
                if line.startswith(b"VmRSS:"):
                    rss = int(line.split()[1])
                elif line.startswith(b"VmHWM:"):
                    hwm = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return rss, hwm


def children_maxrss_kb() -> int:
    """``ru_maxrss`` of all waited-for descendants of this process (kB on Linux)."""
    try:
        return int(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
    except (OSError, ValueError):
        return 0


class TreeSampler:
    """Background thread measuring the peak RSS of a process tree.

    >>> s = TreeSampler(proc.pid).start(); proc.wait(); peak_kb = s.stop()
    """

    def __init__(self, root_pid: int, interval: float = 0.02):
        self.root = root_pid
        self.interval = interval
        self._peak_sum = 0
        self._hwm: dict[int, int] = {}
        self._current = 0
        self._samples = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._rusage_before = children_maxrss_kb()

    # -- control ---------------------------------------------------------
    def start(self) -> "TreeSampler":
        try:  # synchronous first sample: catches processes that live only a few ms
            self.sample_once()
        except Exception:
            pass
        self._thread = threading.Thread(target=self._loop, name=f"rss-sampler-{self.root}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> int:
        """Stop sampling and return the peak in kB (0 if nothing could be measured)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        return self.peak_kb()

    # -- results ---------------------------------------------------------
    def sample_once(self) -> int:
        total = 0
        pids = tree_pids(self.root)
        with self._lock:
            for pid in pids:
                rss, hwm = proc_mem_kb(pid)
                total += rss
                if hwm > self._hwm.get(pid, 0):
                    self._hwm[pid] = hwm
            self._current = total
            self._samples += 1
            if total > self._peak_sum:
                self._peak_sum = total
        return total

    def current_kb(self) -> int:
        """RSS of the tree at the last sample (kB)."""
        with self._lock:
            return self._current

    def peak_kb(self) -> int:
        """max(peak of the summed tree RSS, largest single-process high-water mark).

        Falls back to the ``RUSAGE_CHILDREN`` maxrss increase only when /proc gave
        nothing (it is a running maximum that also counts the pre-exec copy of the
        forking harness process, so it would inflate small subjects otherwise).
        """
        with self._lock:
            peak = max(self._peak_sum, max(self._hwm.values(), default=0))
        if peak == 0:
            after = children_maxrss_kb()
            if after > self._rusage_before:
                peak = after
        return peak

    @property
    def samples(self) -> int:
        return self._samples

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception:  # measurement must never break a run
                pass
            self._stop.wait(self.interval)
        try:  # final sample right before returning (process may already be gone)
            self.sample_once()
        except Exception:
            pass


# ---------------------------------------------------------------- signalling
def kill_group(pgid: int, sig: int = signal.SIGKILL) -> bool:
    """Send ``sig`` to process group ``pgid``. True if the group existed."""
    try:
        os.killpg(pgid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return False


def pid_alive(pid: int) -> bool:
    """True when ``pid`` exists and is not a zombie."""
    st = _read_stat(pid)
    if st is None:
        return False
    return st[3] not in ("Z", "X")


def terminate_group(proc, grace_s: float = 5.0, extra_pids: Iterable[int] = ()) -> dict:
    """SIGTERM the process group of ``proc`` (a Popen started in its own session),
    wait up to ``grace_s`` for the leader to exit, then SIGKILL the group.

    Returns ``{"returncode", "graceful", "duration_s"}`` where ``graceful`` means
    the leader exited on SIGTERM within the grace period.
    """
    t0 = time.monotonic()
    pgid = proc.pid
    graceful = False
    if proc.poll() is None:
        kill_group(pgid, signal.SIGTERM)
        try:
            proc.wait(timeout=grace_s)
            graceful = True
        except Exception:
            graceful = False
    else:
        graceful = True
    # Whatever is left in the group (stragglers, ignored SIGTERM) is killed.
    kill_group(pgid, signal.SIGKILL)
    for pid in extra_pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    return {"returncode": proc.returncode, "graceful": graceful,
            "duration_s": round(time.monotonic() - t0, 3)}
