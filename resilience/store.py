"""Resilience's own database. It shares nothing with Actualic, so either can fail without the other."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from . import redact

KEEP_READINGS = 7 * 86_400
KEEP_HISTORY = 180 * 86_400
BEFORE = 600  # seconds the black box keeps from before an incident

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (at REAL PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY, component TEXT NOT NULL, opened REAL NOT NULL, closed REAL, state TEXT NOT NULL,
    title TEXT NOT NULL, cause TEXT NOT NULL DEFAULT '', advice TEXT NOT NULL DEFAULT '', simulated INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT 'here', origin_id INTEGER, UNIQUE (origin, origin_id));
CREATE TABLE IF NOT EXISTS blackbox (
    incident INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE, at REAL NOT NULL, data TEXT NOT NULL, PRIMARY KEY (incident, at));
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at REAL NOT NULL, incident INTEGER, kind TEXT NOT NULL, words TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_at ON events(at);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, folded TEXT NOT NULL UNIQUE, role TEXT NOT NULL, password TEXT,
    discord TEXT UNIQUE, created REAL NOT NULL, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS recovery_codes (account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, code TEXT NOT NULL, used REAL);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, created REAL NOT NULL, seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS throttle (subject TEXT PRIMARY KEY, failures INTEGER NOT NULL, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at REAL NOT NULL, account TEXT NOT NULL, action TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, at REAL NOT NULL, account TEXT NOT NULL, data TEXT NOT NULL);
"""


def data_folder():
    """Where Resilience keeps its files: a folder git ignores, or wherever ACTUALIC_RESILIENCE_DATA says."""
    named = os.environ.get("ACTUALIC_RESILIENCE_DATA")
    return Path(named) if named else Path(__file__).resolve().parents[1] / "data"


class Store:
    def __init__(self, path=None):
        path = Path(path) if path else data_folder() / "resilience.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            path.parent.chmod(0o700)
        self.path, self.lock = path, threading.RLock()
        self.db = sqlite3.connect(path, timeout=10, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;" + SCHEMA)
        if os.name != "nt":
            path.chmod(0o600)

    def close(self):
        with self.lock:
            self.db.close()

    @contextmanager
    def writing(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def rows(self, query, *values):
        with self.lock:
            return [dict(row) for row in self.db.execute(query, values)]

    # Readings ------------------------------------------------------------------------------------

    def add_reading(self, reading):
        with self.writing() as db:
            db.execute("INSERT OR REPLACE INTO readings VALUES (?, ?)", (reading["at"], json.dumps(redact.clean(reading))))

    def readings(self, since=0, until=None, most=None):
        """Readings in order of time. With `most`, they are thinned evenly and the newest is always kept."""
        rows = self.rows("SELECT data FROM readings WHERE at >= ? AND at <= ? ORDER BY at", since, until or 1e12)
        if most and len(rows) > most:
            step = len(rows) / most
            rows = [rows[min(len(rows) - 1, int((i + 1) * step) - 1)] for i in range(most)]
        return [json.loads(row["data"]) for row in rows]

    def latest(self):
        rows = self.rows("SELECT data FROM readings ORDER BY at DESC LIMIT 1")
        return json.loads(rows[0]["data"]) if rows else None

    def prune(self, now=None):
        now = now or time.time()
        with self.writing() as db:
            db.execute("DELETE FROM readings WHERE at < ?", (now - KEEP_READINGS,))
            db.execute("DELETE FROM incidents WHERE closed IS NOT NULL AND closed < ?", (now - KEEP_HISTORY,))
            db.execute("DELETE FROM events WHERE at < ?", (now - KEEP_HISTORY,))
            db.execute("DELETE FROM sessions WHERE seen < ?", (now - 14 * 86_400,))

    # Incidents and the black box -----------------------------------------------------------------

    def open_incidents(self):
        return self.rows("SELECT * FROM incidents WHERE closed IS NULL AND origin = 'here' ORDER BY opened")

    def open_incident(self, component, at, state, title, cause="", advice="", simulated=False):
        with self.writing() as db:
            known = db.execute("INSERT INTO incidents (component, opened, state, title, cause, advice, simulated) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (component, at, state, title, cause, advice, int(simulated))).lastrowid
            # What was happening beforehand is what explains an incident, so it is copied in now.
            db.execute("INSERT OR IGNORE INTO blackbox SELECT ?, at, data FROM readings WHERE at >= ? AND at <= ?", (known, at - BEFORE, at))
            db.execute("INSERT INTO events (at, incident, kind, words) VALUES (?, ?, 'opened', ?)", (at, known, title))
        return known

    def update_incident(self, known, at, state, title, cause="", advice=""):
        """Keep the worst state seen. Returns whether this made the incident worse or explained it."""
        from .engine import RANK

        with self.writing() as db:
            row = db.execute("SELECT * FROM incidents WHERE id = ?", (known,)).fetchone()
            worse = RANK[state] > RANK[row["state"]]
            if not worse and not (cause and not row["cause"]):
                return False
            db.execute("UPDATE incidents SET state = ?, title = ?, cause = ?, advice = ? WHERE id = ?",
                       (state if worse else row["state"], title if worse else row["title"], cause or row["cause"], advice if worse else row["advice"], known))
            db.execute("INSERT INTO events (at, incident, kind, words) VALUES (?, ?, 'changed', ?)", (at, known, title if worse else cause))
        return True

    def close_incident(self, known, at):
        with self.writing() as db:
            db.execute("UPDATE incidents SET closed = ? WHERE id = ? AND closed IS NULL", (at, known))
            db.execute("INSERT INTO events (at, incident, kind, words) VALUES (?, ?, 'closed', 'Back to normal')", (at, known))

    def record(self, known, reading):
        with self.writing() as db:
            db.execute("INSERT OR IGNORE INTO blackbox VALUES (?, ?, ?)", (known, reading["at"], json.dumps(redact.clean(reading))))

    def incidents(self, limit=50):
        return self.rows("SELECT * FROM incidents ORDER BY closed IS NULL DESC, opened DESC LIMIT ?", limit)

    def incident(self, known):
        """An incident with its timeline and its black box, or None."""
        rows = self.rows("SELECT * FROM incidents WHERE id = ?", known)
        if not rows:
            return None
        timeline = self.rows("SELECT at, kind, words FROM events WHERE incident = ? ORDER BY at, id", known)
        box = [json.loads(row["data"]) for row in self.rows("SELECT data FROM blackbox WHERE incident = ? ORDER BY at", known)]
        return {**rows[0], "timeline": timeline, "blackbox": box}

    def export(self, known):
        """An incident as JSON to share, redacted again on the way out."""
        found = self.incident(known)
        return None if found is None else json.dumps(redact.clean(found), indent=2)

    def adopt(self, origin, incidents):
        """Take in incidents another watcher saw, such as the one on the server. Returns how many were new."""
        new = 0
        with self.writing() as db:
            for one in incidents:
                facts = [one.get(key) for key in ("component", "opened", "closed", "state", "title", "cause", "advice")]
                known = db.execute("SELECT id FROM incidents WHERE origin = ? AND origin_id = ?", (origin, one["id"])).fetchone()
                if known:
                    db.execute("UPDATE incidents SET component=?, opened=?, closed=?, state=?, title=?, cause=?, advice=? WHERE id=?", (*facts, known["id"]))
                    number = known["id"]
                else:
                    number = db.execute("INSERT INTO incidents (component, opened, closed, state, title, cause, advice, origin, origin_id) "
                                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (*facts, origin, one["id"])).lastrowid
                    new += 1
                db.execute("DELETE FROM events WHERE incident = ?", (number,))
                db.executemany("INSERT INTO events (at, incident, kind, words) VALUES (?, ?, ?, ?)",
                               [(e["at"], number, e["kind"], e["words"]) for e in one.get("timeline", ())])
                db.executemany("INSERT OR IGNORE INTO blackbox VALUES (?, ?, ?)",
                               [(number, r["at"], json.dumps(redact.clean(r))) for r in one.get("blackbox", ())])
        return new

    # History -------------------------------------------------------------------------------------

    def event(self, kind, words, at=None):
        with self.writing() as db:
            db.execute("INSERT INTO events (at, kind, words) VALUES (?, ?, ?)", (at or time.time(), kind, redact.words(words)))

    def events(self, limit=50):
        return self.rows("SELECT e.*, i.component FROM events e LEFT JOIN incidents i ON i.id = e.incident ORDER BY e.at DESC, e.id DESC LIMIT ?", limit)

    def audit(self, account, action):
        with self.writing() as db:
            db.execute("INSERT INTO audit (at, account, action) VALUES (?, ?, ?)", (time.time(), account, redact.words(action)))

    def audits(self, limit=100):
        return self.rows("SELECT at, account, action FROM audit ORDER BY id DESC LIMIT ?", limit)

    # Settings, with every earlier version kept ---------------------------------------------------

    def settings(self):
        rows = self.rows("SELECT data FROM settings ORDER BY id DESC LIMIT 1")
        return json.loads(rows[0]["data"]) if rows else {}

    def save_settings(self, data, account="owner"):
        if data == self.settings():
            return
        with self.writing() as db:
            db.execute("INSERT INTO settings (at, account, data) VALUES (?, ?, ?)", (time.time(), account, json.dumps(data, sort_keys=True)))

    def settings_history(self, limit=30):
        return [{**row, "data": json.loads(row["data"])} for row in self.rows("SELECT * FROM settings ORDER BY id DESC LIMIT ?", limit)]

    def restore_settings(self, known, account="owner"):
        rows = self.rows("SELECT data FROM settings WHERE id = ?", known)
        if not rows:
            raise ValueError("That version isn't in the history.")
        self.save_settings(json.loads(rows[0]["data"]), account)
        return self.settings()
