"""The engine: what counts as a fault, when it becomes an incident and what it predicts."""

import unittest

from resilience import engine, recovery
from resilience.sources import SimulatedSource
from tests.support import StoreCase, bot, lost, reading


class HealthTests(unittest.TestCase):
    def state(self, **changes):
        health = engine.bot_health(bot(**changes))
        return health.state, [f.key for f in health.findings]

    def test_a_working_bot_is_healthy(self):
        self.assertEqual(self.state(), ("ok", []))

    def test_each_fault_is_told_apart(self):
        self.assertEqual(self.state(service="failed"), ("down", ["stopped"]))
        self.assertEqual(self.state(heartbeat_age=45), ("down", ["frozen"]))
        self.assertEqual(self.state(ready=False), ("down", ["disconnected"]))
        self.assertEqual(self.state(latency=900), ("degraded", ["latency"]))
        self.assertEqual(self.state(loop_ms=400), ("degraded", ["loop"]))
        self.assertEqual(self.state(db_recent_ms=400), ("degraded", ["database"]))
        self.assertEqual(self.state(errors=5), ("degraded", ["errors"]))
        self.assertEqual(self.state(jobs_down=["community.birthdays.daily"]), ("degraded", ["jobs"]))
        self.assertEqual(self.state(slash_synced=False), ("degraded", ["slash"]))
        self.assertEqual(self.state(slash_synced=False, running_for=300), ("ok", []))

    def test_a_starting_bot_is_given_time(self):
        self.assertEqual(self.state(running_for=20, ready=False, heartbeat_age=None), ("ok", []))
        self.assertEqual(self.state(running_for=200, ready=False, heartbeat_age=None)[0], "down")

    def test_old_slow_database_timings_are_ignored(self):
        self.assertEqual(self.state(db_ms=30_000, db_recent_ms=None), ("ok", []))

    def test_maintenance_is_not_a_fault(self):
        self.assertEqual(self.state(maintenance=True)[0], "paused")

    def test_an_unreachable_server_never_blames_the_bots(self):
        health = engine.assess(lost())
        self.assertEqual(list(health), ["server"])
        self.assertEqual(health["server"].state, "unknown")

    def test_disk_and_memory_limits(self):
        self.assertEqual(engine.host_health(reading(host={"disk_free": 3e9})).state, "degraded")
        self.assertEqual(engine.host_health(reading(host={"disk_free": 5e8})).state, "down")
        self.assertEqual(engine.host_health(reading(host={"memory_free": 1e8})).state, "degraded")

    def test_a_stalled_disk_is_named_as_the_cause_of_a_slow_database(self):
        health = engine.assess(reading(host={"disk_wait": 61.0}, production=bot(db_recent_ms=9000)))
        self.assertIn("disk is stalling", engine.cause("production", health))

    def test_bots_cut_off_together_share_a_cause(self):
        both = engine.assess(reading(production=bot(ready=False), beta=bot(ready=False)))
        self.assertIn("Discord", engine.cause("production", both))
        one = engine.assess(reading(production=bot(ready=False), beta=bot()))
        self.assertEqual(engine.cause("production", one), "")


class IncidentTests(StoreCase):
    def feed(self, *readings):
        tracker = getattr(self, "tracker", None) or engine.Tracker(self.store)
        self.tracker, kinds = tracker, []
        for one in readings:
            self.store.add_reading(one)
            kinds += [kind for kind, _ in tracker.step(one, engine.assess(one))]
        return kinds

    def test_one_bad_reading_raises_nothing(self):
        self.assertEqual(self.feed(reading(0), reading(30, production=bot(ready=False)), reading(60), reading(90)), [])
        self.assertEqual(self.store.incidents(), [])

    def test_an_incident_opens_worsens_and_closes_once(self):
        slow, dead = bot(latency=900), bot(service="failed")
        kinds = self.feed(reading(0), reading(30, production=slow), reading(60, production=slow), reading(90, production=dead),
                          reading(120), reading(150, production=dead), reading(180), reading(210))
        self.assertEqual(kinds, ["opened", "changed", "closed"])
        found = self.store.incident(1)
        self.assertEqual((found["state"], found["closed"]), ("down", 210))

    def test_the_black_box_keeps_what_came_before(self):
        self.feed(*(reading(t) for t in range(0, 900, 30)), reading(900, production=bot(ready=False)), reading(930, production=bot(ready=False)))
        times = [r["at"] for r in self.store.incident(1)["blackbox"]]
        self.assertEqual((times[0], times[-1]), (330, 930))

    def test_an_open_incident_survives_a_restart(self):
        self.feed(reading(0, production=bot(ready=False)), reading(30, production=bot(ready=False)))
        self.tracker = engine.Tracker(self.store)
        self.assertEqual(self.feed(reading(60), reading(90)), ["closed"])
        self.assertEqual(len(self.store.incidents()), 1)


class TrendTests(unittest.TestCase):
    def climb(self, rate, count=90, **changes):
        return [reading(i * 60.0, production=bot(memory=200e6 + rate * i, running_for=7200 + i * 60, **changes)) for i in range(count)]

    def test_memory_that_only_climbs_is_predicted(self):
        found = engine.forecast(self.climb(2e6))
        self.assertEqual([w["component"] for w in found], ["production"])
        self.assertAlmostEqual(found[0]["seconds"], 2e9 / (2e6 / 60), delta=60)

    def test_steady_or_brief_readings_predict_nothing(self):
        self.assertEqual(engine.forecast(self.climb(0)), [])
        self.assertEqual(engine.forecast(self.climb(2e6, count=20)), [])

    def test_memory_from_before_a_restart_is_not_mixed_in(self):
        before = self.climb(5e6)
        after = [reading(6000 + i * 60.0, production=bot(started=9.0, running_for=i * 60)) for i in range(40)]
        self.assertEqual(engine.forecast(before + after), [])

    def test_releases_are_compared_by_their_medians(self):
        rows = [reading(i, production=bot(version="1" if i < 5 else "2", latency=100 if i < 5 else 300)) for i in range(10)]
        found = engine.compare_releases(rows, "production")
        self.assertEqual((found["1"]["latency"], found["2"]["latency"]), (100, 300))


class DrillTests(unittest.TestCase):
    def test_every_drill_is_noticed_and_closed(self):
        for name in SimulatedSource.DRILLS:
            with self.subTest(name):
                kinds = [kind for _, kind, _ in recovery.drill(name)]
                self.assertIn("opened", kinds)
                self.assertEqual(kinds.count("opened"), kinds.count("closed"))
