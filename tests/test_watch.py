"""Taking readings: the probe, the SSH source, the watcher, its lock and its history."""

import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

from resilience import probe
from resilience.sources import LocalSource, ServerSource
from resilience.store import Store
from resilience.watcher import Lock, Watcher
from tests.support import StoreCase, reading


class ProbeTests(StoreCase):
    def bot(self, status=None, log=""):
        folder = self.folder / "bot"
        (folder / "runtime").mkdir(parents=True, exist_ok=True)
        (folder / "config").mkdir(exist_ok=True)
        (folder / "config" / "release_notes.json").write_text(json.dumps({"version": "2026.1.1"}), "utf-8")
        if status is not None:
            (folder / "runtime" / "status.json").write_text(json.dumps(status), "utf-8")
        (folder / "runtime" / "console.log").write_text(log, "utf-8")
        return folder

    def test_only_listed_fields_leave_the_bot(self):
        folder = self.bot({"pid": os.getpid(), "updated": time.time(), "ready": True, "servers": 3, "latency": 90, "bot_id": "bot-id-here",
                           "server_list": [{"name": "Private server", "owner": "owner-id"}], "maintenance_reason": "secret plan", "metrics": {}})
        said = json.dumps(probe.bot(folder))
        for private in ("Private server", "owner-id", "bot-id-here", "secret plan"):
            self.assertNotIn(private, said)

    def test_stopped_jobs_are_passed_on_only_by_their_name_in_the_code(self):
        folder = self.bot({"pid": 1, "slash_synced": False, "jobs": {"down": {"community.birthdays.daily": "ValueError", "A secret: x": "Y"}}})
        found = probe.bot(folder)
        self.assertEqual((found["jobs_down"], found["slash_synced"]), (["community.birthdays.daily"], False))
        self.assertEqual(probe.bot(self.bot({"pid": 1}))["jobs_down"], [])

    def test_errors_are_counted_from_the_last_ten_minutes(self):
        def line(ago, level):
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - ago)) + f",000 {level} Something\n"

        found = probe.bot(self.bot({"pid": 1}, line(3000, "ERROR") + line(60, "ERROR") + "a traceback line\n" + line(30, "INFO")))
        self.assertEqual((found["errors"], len(found["log"])), (1, 3))

    def test_a_missing_or_broken_status_is_just_a_stopped_bot(self):
        self.assertEqual(probe.bot(self.folder / "nowhere")["service"], "inactive")
        folder = self.bot()
        (folder / "runtime" / "status.json").write_text("{half", "utf-8")
        self.assertEqual(probe.bot(folder)["service"], "inactive")

    def test_the_probe_runs_alone_with_nothing_installed(self):
        folder = self.bot({"pid": os.getpid(), "updated": time.time(), "ready": True})
        code = base64.b64encode(Path(probe.__file__).read_bytes()).decode()
        done = subprocess.run([sys.executable, "-I", "-B", "-c", f"import base64;exec(base64.b64decode('{code}'))", str(folder), "", "", ""],
                              capture_output=True, check=True)
        self.assertTrue(json.loads(done.stdout)["bot"]["ready"])


class ServerTests(StoreCase):
    def source(self, code=0, lines=(), online=True):
        self.call = Mock(return_value=SimpleNamespace(returncode=code, stdout="\n".join(lines).encode()))
        return ServerSource(["-o", "x", "host"], run=self.call, online=lambda: online)

    def test_both_bots_come_back_in_one_connection(self):
        def one(name):
            return json.dumps({"bot": {"service": "active", "version": name}, "host": {"cpus": 2}, "music": {"answers": True}})

        found = self.source(lines=["a login banner", one("p"), one("b")]).read()
        self.assertEqual([found["bots"][n]["version"] for n in ("production", "beta")], ["p", "b"])
        self.assertEqual(self.call.call_count, 1)

    def test_a_lost_connection_says_whose_it_is(self):
        self.assertNotIn("ours", self.source(code=255).read())
        self.assertTrue(self.source(code=255, online=False).read()["ours"])

    def test_one_unreadable_bot_does_not_hide_the_other(self):
        found = self.source(lines=["null", json.dumps({"bot": {"service": "active"}, "host": {}, "music": None})]).read()
        self.assertEqual((found["reached"], list(found["bots"])), (True, ["beta"]))

    def test_unit_names_cannot_carry_commands(self):
        with self.assertRaises(ValueError):
            ServerSource([], bots={"production": "x; reboot"})


class WatcherTests(StoreCase):
    def test_a_source_that_breaks_is_a_lost_view_not_a_crash(self):
        watcher = Watcher(self.store, Mock(read=Mock(side_effect=RuntimeError("secret detail"))))
        watcher.once()
        self.assertFalse(watcher.reading["reached"])
        self.assertNotIn("secret detail", json.dumps(watcher.reading))

    def test_the_watch_outlives_a_broken_database(self):
        watcher = Watcher(self.store, Mock(read=Mock(return_value=reading())), every=0)
        self.store.add_reading = Mock(side_effect=[OSError("disk full"), None])
        watcher.on_reading = lambda *_: watcher.stopped.set()
        watcher.start().thread.join(8)
        self.assertEqual(self.store.add_reading.call_count, 2)

    def test_only_one_watcher_holds_a_folder(self):
        first = Lock(self.folder).take()
        code = ("import sys; from pathlib import Path; from resilience.watcher import Lock, Busy\n"
                "try: Lock(Path(sys.argv[1])).take()\nexcept Busy: sys.exit(7)")

        def another():
            return subprocess.run([sys.executable, "-B", "-c", code, str(self.folder)], cwd=Path(__file__).parents[1]).returncode

        self.assertEqual(another(), 7)
        first.release()
        self.assertEqual(another(), 0)

    def test_a_computer_with_no_bots_still_reads(self):
        found = LocalSource({}).read()
        self.assertEqual((found["reached"], found["bots"]), (True, {}))


class HistoryTests(StoreCase):
    def test_history_is_thinned_but_keeps_the_newest(self):
        for at in range(100):
            self.store.add_reading(reading(float(at)))
        found = self.store.readings(most=7)
        self.assertEqual((len(found), found[-1]["at"]), (7, 99.0))

    def test_old_readings_go_but_incident_readings_stay(self):
        self.store.add_reading(reading(1000.0))
        self.store.open_incident("production", 1000.0, "down", "Stopped")
        self.store.prune(now=1000 + 30 * 86_400)
        self.assertEqual(self.store.readings(), [])
        self.assertEqual(len(self.store.incident(1)["blackbox"]), 1)

    def test_incidents_from_the_server_arrive_once(self):
        other = Store(self.folder / "other.db")
        self.addCleanup(other.close)
        other.add_reading(reading(1000.0))
        other.open_incident("production", 1000.0, "down", "Stopped")
        sent = [other.incident(1)]
        self.assertEqual((self.store.adopt("server", sent), self.store.adopt("server", sent)), (1, 0))
        self.assertEqual(len(self.store.incident(1)["timeline"]), 1)
        self.assertEqual(self.store.open_incidents(), [])
