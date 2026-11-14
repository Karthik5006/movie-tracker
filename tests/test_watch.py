import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import state_sync
from watch import database, deliver, health, observe, scope_key
from widget import IST, matching_title, parse_groups

DAY = date(2026, 11, 17)
NOW = datetime(2026, 11, 14, 10, tzinfo=IST)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.db = database(":memory:")
        self.addCleanup(self.db.close)

    def observation(self, listed=True, times=("08:30 AM",), title="Ramayana (DOLBY CINEMA 3D) (Telugu) - Telugu"):
        return {"listed": listed, "rows": parse_groups([{"title": title, "times": list(times)}], "Ramayana", DAY) if times else []}

    def test_unpublished_date_then_opening_then_extra_show(self):
        observe(self.db, "allu", "Ramayana", DAY, self.observation(False, ()), NOW)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 0)
        observe(self.db, "allu", "Ramayana", DAY, self.observation(), NOW)
        scope = scope_key("allu", "Ramayana", DAY)
        sent = []
        deliver(self.db, {scope}, sent.append, today=NOW.date())
        self.assertEqual(len(sent), 1)
        self.assertIn("08:30 AM", sent[0])
        observe(self.db, "allu", "Ramayana", DAY, self.observation(), NOW)
        deliver(self.db, {scope}, sent.append, today=NOW.date())
        self.assertEqual(len(sent), 1)
        observe(self.db, "allu", "Ramayana", DAY, self.observation(times=("08:30 AM", "07:25 PM")), NOW)
        deliver(self.db, {scope}, sent.append, today=NOW.date())
        self.assertEqual(len(sent), 2)
        self.assertIn("07:25 PM", sent[1])

    def test_date_opens_without_movie_then_movie_added(self):
        scope = scope_key("allu", "Ramayana", DAY)
        observe(self.db, "allu", "Ramayana", DAY, self.observation(times=()), NOW)
        sent = []
        deliver(self.db, {scope}, sent.append, today=NOW.date())
        self.assertIn("No Ramayana shows listed yet", sent[0])
        observe(self.db, "allu", "Ramayana", DAY, self.observation(), NOW)
        deliver(self.db, {scope}, sent.append, today=NOW.date())
        self.assertEqual(len(sent), 2)

    def test_failure_delivery_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"watch.sqlite3"
            db = database(path)
            observe(db, "allu", "Ramayana", DAY, self.observation(), NOW)
            with self.assertRaises(RuntimeError):
                deliver(db, {scope_key("allu", "Ramayana", DAY)}, lambda _: (_ for _ in ()).throw(RuntimeError("offline")), today=NOW.date())
            db.close()
            db = database(path)
            sent = []
            deliver(db, {scope_key("allu", "Ramayana", DAY)}, sent.append, today=NOW.date())
            db.close()
            self.assertEqual(len(sent), 1)

    def test_different_cinema_dates_are_independent(self):
        friday = date(2026, 11, 20)
        observe(self.db, "allu", "Ramayana", DAY, self.observation(), NOW)
        rows = parse_groups([{"title": "Ramayana (3D)(Hindi) - Hindi", "times": ["12:10 PM"]}], "Ramayana", friday)
        observe(self.db, "prasads", "Ramayana", friday, {"listed": True, "rows": rows}, NOW)
        sent = []
        deliver(self.db, {scope_key("allu", "Ramayana", DAY), scope_key("prasads", "Ramayana", friday)}, sent.append, today=NOW.date())
        self.assertEqual(len(sent), 2)
        self.assertIn("Tuesday, 17 November", sent[0])
        self.assertIn("Friday, 20 November", sent[1])

    def test_unknown_site_and_removed_show_do_not_deliver_stale_queue(self):
        observe(self.db, "allu", "Ramayana", DAY, self.observation(), NOW)
        sent = []
        scope = scope_key("allu", "Ramayana", DAY)
        deliver(self.db, set(), sent.append, today=NOW.date())
        deliver(self.db, {scope}, sent.append, today=NOW.date(), active_keys=set())
        self.assertEqual(sent, [])

    def test_expired_watch_does_not_send(self):
        observe(self.db, "allu", "Ramayana", DAY, self.observation(), NOW)
        sent = []
        deliver(self.db, {scope_key("allu", "Ramayana", DAY)}, sent.append, today=date(2026, 11, 18))
        self.assertEqual(sent, [])

    def test_bad_or_empty_schedule_is_unknown(self):
        for groups in ([], [{"title": "Ramayana", "times": []}], [{"title": "Ramayana", "times": ["bad"]}]):
            with self.assertRaises(ValueError):
                parse_groups(groups, "Ramayana", DAY)
        self.assertEqual(parse_groups([{"title": "DNK - Telugu", "times": ["10:00 AM"]}], "Ramayana", DAY), [])

    def test_title_match_does_not_include_sequels(self):
        self.assertTrue(matching_title("DNK - Telugu", "DNK"))
        self.assertTrue(matching_title("Ramayana (3D)(Hindi) - Hindi", "Ramayana"))
        self.assertFalse(matching_title("DNK 2 - Telugu", "DNK"))
        self.assertFalse(matching_title("Ramayana Returns - Hindi", "Ramayana"))

    def test_coverage_warning_after_three_failures_once(self):
        for _ in range(4):
            health(self.db, "allu", "Ramayana", DAY, True)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 1)

    def test_missing_state_file_on_existing_branch_is_not_reset(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(state_sync, "api", side_effect=[{"ref": "exists"}, RuntimeError("404")]):
            with self.assertRaises(RuntimeError):
                state_sync.restore(Path(folder))
            self.assertFalse((Path(folder)/"revision.json").exists())

    def test_state_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            with patch.object(state_sync, "api", return_value=None):
                state_sync.restore(directory)
            db = database(directory/"watch.sqlite3")
            observe(db, "allu", "Ramayana", DAY, self.observation(), NOW)
            db.close()
            with patch.dict("os.environ", {"GITHUB_SHA": "a"*40}), patch.object(state_sync, "api", side_effect=[None, {}, {}]) as api:
                state_sync.save(directory)
                item = api.call_args_list[-1].args[2]
            with tempfile.TemporaryDirectory() as other:
                with patch.object(state_sync, "api", side_effect=[{}, {"sha": "b"*40, "encoding": "base64", "content": item["content"]}]):
                    state_sync.restore(Path(other))
                with sqlite3.connect(Path(other)/"watch.sqlite3") as restored:
                    self.assertEqual(restored.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
