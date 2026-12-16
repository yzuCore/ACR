"""Shared pieces for the tests: a throwaway store and readings to feed the engine."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from resilience.store import Store


class StoreCase(unittest.TestCase):
    """Gives each test its own empty database in a temporary folder."""

    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "data" / "resilience.db")
        self.addCleanup(self.store.close)


def bot(**changes):
    return {"service": "active", "ready": True, "heartbeat_age": 1.0, "running_for": 90_000, "started": 5.0, "latency": 110, "loop_ms": 1.5,
            "db_ms": 5.0, "db_recent_ms": 5.0, "memory": 200e6, "errors": 0, "version": "1", "maintenance": False, **changes}


def reading(at=1000.0, host=None, music=None, **bots):
    return {"at": at, "reached": True, "why": "", "bots": bots or {"production": bot()}, "music": music,
            "host": {"memory_total": 4e9, "memory_free": 2e9, "disk_total": 40e9, "disk_free": 30e9, **(host or {})}}


def lost(at=1000.0, **more):
    return {"at": at, "reached": False, "why": "couldn't reach the server over SSH", "host": {}, "bots": {}, "music": None, **more}
