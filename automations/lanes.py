"""The daemon's two lanes: the main loop (polling, cards, urgent alerts) and one worker
thread for the slow assistant calls (the secretary's triage, the group round-up), so a
call that takes a minute or more never holds up an urgent alert.

Only one lane runs Python at a time: each holds LOCK while it works, and the worker lets
go of it only while it waits for the assistant (claude.ask runs inside released()). So
the files and state they share are never written by both at once. What the worker read
before such a wait and writes after it, it reads again first (secretary.triage's queue,
groups.digest's messages)."""

from __future__ import annotations

import functools
import logging
import queue
import threading
from contextlib import contextmanager
from typing import Callable

log = logging.getLogger("automations")

LOCK = threading.Lock()
_local = threading.local()              # .holding: this thread is a worker holding LOCK


@contextmanager
def released():
    """While a worker waits (for the assistant, say), let the main loop run. Does
    nothing on the main loop, or when the worker has already let go."""
    if not getattr(_local, "holding", False):
        yield
        return
    _local.holding = False
    LOCK.release()
    try:
        yield
    finally:
        LOCK.acquire()
        _local.holding = True


def unlocked(fn: Callable) -> Callable:
    """Run fn inside released(): for calls that only wait (an assistant run)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with released():
            return fn(*args, **kwargs)
    return wrapper


class Worker:
    """One background thread that runs jobs one after another, each under LOCK.
    A job whose key is already queued or running isn't queued again."""

    def __init__(self, name: str = "slow-lane"):
        self._jobs: queue.Queue = queue.Queue()
        self._busy: set[str] = set()
        self._guard = threading.Lock()
        threading.Thread(target=self._loop, name=name, daemon=True).start()

    def submit(self, key: str, job: Callable[[], None]) -> bool:
        """Queue job; False if one with this key is still queued or running."""
        with self._guard:
            if key in self._busy:
                return False
            self._busy.add(key)
        self._jobs.put((key, job))
        return True

    def busy(self, key: str) -> bool:
        with self._guard:
            return key in self._busy

    def wait(self) -> None:
        """Until every queued job has run (for tests)."""
        self._jobs.join()

    def _loop(self) -> None:
        while True:
            key, job = self._jobs.get()
            try:
                with LOCK:
                    _local.holding = True
                    try:
                        job()
                    except Exception:
                        log.exception("slow lane: %s failed", key)
                    finally:
                        _local.holding = False
            finally:
                with self._guard:
                    self._busy.discard(key)
                self._jobs.task_done()
