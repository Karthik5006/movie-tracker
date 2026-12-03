import io
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime

from watch import coverage_result, database, observe, deliver, scope_key
from widget import IST, matching_title, parse_groups


class TitleWatchTests(unittest.TestCase):
    def test_coverage_exit_status(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(coverage_result(["Allu", "Prasads"], []), 0)
            self.assertEqual(coverage_result(["Allu"], ["Prasads"]), 0)
            self.assertEqual(coverage_result([], ["Allu", "Prasads"]), 1)
        self.assertIn("Incomplete: Prasads", output.getvalue())

    def test_specific_requested_movies_and_title_aliases(self):
        for title in ("Dune: Part Three (IMAX 2D) - English", "Dune 3 - Hindi",
                      "DUNE PART 3 - English", "Dune Part III (2D) - English"):
            self.assertTrue(matching_title(title, "Dune: Part Three", family=True))
        self.assertTrue(matching_title("Avengers Doomsday (3D) - English", "Avengers: Doomsday", family=True))
        for title in ("Dune - English", "Dune: Part Two - English", "Dune Part Three Documentary - English"):
            self.assertFalse(matching_title(title, "Dune: Part Three", family=True))
        for title in ("Avengers Endgame - English", "Avengers - English", "Avengers: Secret Wars - English"):
            self.assertFalse(matching_title(title, "Avengers: Doomsday", family=True))

    def test_narrowing_watch_does_not_resend_old_alerts(self):
        db = database(":memory:")
        self.addCleanup(db.close)
        day, now = date(2026, 12, 17), datetime(2026, 11, 18, tzinfo=IST)
        title = "Avengers: Doomsday (3D) - English"
        rows = parse_groups([{"title": title, "times": ["08:00 PM"]}], "Avengers", day, family=True)
        observe(db, "allu", "Avengers", day, {"listed": True, "rows": rows}, now, notify_date=False)
        sent = []
        deliver(db, {scope_key("allu", "Avengers", day)}, sent.append, today=now.date())
        observe(db, "allu", "Avengers: Doomsday", day, {"listed": True, "rows": rows}, now, notify_date=False)
        deliver(db, {scope_key("allu", "Avengers: Doomsday", day)}, sent.append, today=now.date())
        self.assertEqual(len(sent), 1)
        rows = parse_groups([{"title": title, "times": ["08:00 PM", "11:00 PM"]}], "Avengers: Doomsday", day, family=True)
        observe(db, "allu", "Avengers: Doomsday", day, {"listed": True, "rows": rows}, now, notify_date=False)
        self.assertEqual(deliver(db, {scope_key("allu", "Avengers: Doomsday", day)}, sent.append, today=now.date()), 1)
        self.assertIn("11:00 PM", sent[-1])

    def test_franchise_titles_match_without_matching_other_words(self):
        for title, movie in [("Dune: Part Three (IMAX 2D) - English", "Dune"),
                             ("DUNE PART TWO - English", "Dune"),
                             ("Avengers: Doomsday (3D) - English", "Avengers"),
                             ("Avengers Endgame - Hindi", "Avengers")]:
            self.assertTrue(matching_title(title, movie, family=True))
        for title, movie in [("Dunebuggy - English", "Dune"), ("Avengersville - English", "Avengers"),
                             ("Scene - Telugu", "Dune")]:
            self.assertFalse(matching_title(title, movie, family=True))

    def test_no_alert_for_an_unrelated_date_then_movie_appears(self):
        db = database(":memory:")
        self.addCleanup(db.close)
        day = date(2026, 12, 17)
        now = datetime(2026, 11, 17, tzinfo=IST)
        observe(db, "allu", "Dune", day, {"listed": True, "rows": []}, now, notify_date=False)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 0)
        rows = parse_groups([{"title": "Dune: Part Three (2D) - English", "times": ["07:00 PM"]}], "Dune", day, family=True)
        observe(db, "allu", "Dune", day, {"listed": True, "rows": rows}, now, notify_date=False)
        sent = []
        deliver(db, {scope_key("allu", "Dune", day)}, sent.append, today=now.date())
        self.assertEqual(len(sent), 1)
        self.assertIn("Dune: Part Three", sent[0])

    def test_different_movies_and_dates_alert_once_each(self):
        db = database(":memory:")
        self.addCleanup(db.close)
        now = datetime(2026, 11, 17, tzinfo=IST)
        scopes = set()
        for _ in range(2):
            for movie, title, day in [("Dune", "Dune: Part Three - English", date(2026, 12, 17)),
                                      ("Avengers", "Avengers: Doomsday - English", date(2026, 12, 18))]:
                rows = parse_groups([{"title": title, "times": ["08:00 PM"]}], movie, day, family=True)
                observe(db, "allu", movie, day, {"listed": True, "rows": rows}, now, notify_date=False)
                scopes.add(scope_key("allu", movie, day))
        sent = []
        deliver(db, scopes, sent.append, today=now.date())
        deliver(db, scopes, sent.append, today=now.date())
        self.assertEqual(len(sent), 2)
