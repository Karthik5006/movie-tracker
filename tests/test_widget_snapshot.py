"""Exercise the same widget-only command that feeds the GitHub workflow."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from telegram_alerts import deliver_snapshot
from watch import database, main
from widget import IST, SITES, widget_url


class WidgetSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.movie = "Dune: Part Three"
        self.other = "Avengers: Doomsday"
        self.now = datetime.now(IST)
        self.show = dict(movie=self.movie, venue="allu", url=widget_url(SITES["allu"]),
                         at=(self.now + timedelta(days=1)).isoformat(), event="ET123", session="71",
                         format="Dynamic format", language="English")

    def inspect(self, rows, errors, status):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "providers.json"
            args = ["watch.py", "inspect", "--bookmyshow-widgets", "--snapshot", str(path)]
            with (patch("sys.argv", args), patch("builtins.print"),
                  patch("playwright.sync_api.sync_playwright"),
                  patch("watch.config", return_value=[self.movie, self.other]),
                  patch("watch.scan_city") as city, patch("watch.scan_movie") as district,
                  patch("watch.scan_direct_widgets", return_value=(rows, errors)) as scan):
                self.assertEqual(main(), status)
                city.assert_not_called()
                district.assert_not_called()
                scan.assert_called_once()
            return json.loads(path.read_text())

    def test_new_show_and_replay(self):
        initial = self.inspect([self.show], [], 0)
        self.assertEqual([b["movie"] for b in initial], [self.movie, self.other])
        self.assertEqual(initial[1]["rows"], [])
        for batch in initial:
            self.assertTrue(batch["complete"])
            self.assertEqual((batch["source"], batch["scope"]), ("BookMyShow", "widgets"))
            self.assertIsNotNone(datetime.fromisoformat(batch["checked_at"]).tzinfo)
        db = database(":memory:")
        self.addCleanup(db.close)
        sent = []
        self.assertEqual(deliver_snapshot(db, initial, sent.append), 0)
        new = dict(self.show, movie=self.other, event="ET456", session="72")
        changed = self.inspect([self.show, new], [], 0)
        self.assertEqual(deliver_snapshot(db, changed, sent.append), 1)
        self.assertEqual(deliver_snapshot(db, changed, sent.append), 0)
        self.assertEqual(len(sent), 1)
        self.assertIn("/seat-layout/ET456/ALUC/72/", sent[0])
        self.assertIn("Seats unverified", sent[0])
        self.assertNotIn("iframe", sent[0])

    def test_incomplete_widget_scan_fails_closed(self):
        batches = self.inspect([self.show], ["prasads unavailable"], 1)
        self.assertTrue(all(not b["complete"] for b in batches))
        self.assertEqual(batches[0]["errors"], ["prasads unavailable"])
