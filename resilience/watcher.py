"""The watcher: takes a reading every half minute, keeps it, and raises or closes incidents."""

import os
import threading
import time

from . import engine
from .store import data_folder

EVERY = 30


class Busy(Exception):
    """Another watcher is already using this data folder."""


class Lock:
    """One watcher per data folder. The system lets go of the lock if the process dies."""

    def __init__(self, folder=None):
        self.path = (folder or data_folder()) / "watcher.lock"
        self.file = None

    def take(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise Busy("Resilience is already watching from this folder.") from None
        self.file = stream
        return self

    def release(self):
        if self.file:
            self.file.close()
            self.file = None


class Watcher:
    def __init__(self, store, source, every=EVERY, limits=None, on_reading=None, on_change=None, clock=time.time):
        self.store, self.source, self.every, self.clock = store, source, every, clock
        self.limits = {**engine.LIMITS, **(limits or {})}
        self.tracker = engine.Tracker(store, self.limits)
        self.on_reading, self.on_change = on_reading, on_change
        self.reading, self.health, self.failures = None, {}, 0
        self.stopped, self.wake = threading.Event(), threading.Event()
        self.pruned = 0.0

    def once(self):
        """Take one reading and act on it. A source that breaks counts as a server we can't see."""
        try:
            reading = self.source.read()
        except Exception as error:  # the watcher must outlive anything a source does
            reading = {"at": self.clock(), "reached": False, "why": f"the reading failed ({type(error).__name__})",
                       "host": {}, "bots": {}, "music": None}
        health = engine.assess(reading, self.limits)
        self.reading, self.health = reading, health
        if not reading.get("simulated"):
            self.store.add_reading(reading)
        changes = self.tracker.step(reading, health)
        if self.clock() - self.pruned > 3600:
            self.store.prune(self.clock())
            self.pruned = self.clock()
        if self.on_reading:
            self.on_reading(reading, health)
        for change in changes:
            if self.on_change:
                self.on_change(*change)
        return changes

    def run(self):
        while not self.stopped.is_set():
            started = time.monotonic()
            try:
                self.once()
                self.failures = 0
            except Exception:  # a full disk or a locked database must not end the watch
                self.failures += 1
            self.wake.wait(max(1.0, self.every - (time.monotonic() - started)))
            self.wake.clear()

    def start(self):
        self.thread = threading.Thread(target=self.run, name="resilience-watcher", daemon=True)
        self.thread.start()
        return self

    def now(self):
        """Take the next reading straight away."""
        self.wake.set()

    def stop(self, wait=3):
        self.stopped.set()
        self.wake.set()
        if getattr(self, "thread", None):
            self.thread.join(wait)
