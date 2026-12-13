import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from district import parse_cards, valid_page
from telegram_alerts import deliver_snapshot
from watch import database, provider_batches
from widget import IST, SITES, widget_url

MOVIE = "Dune: Part Three"
DISTRICT = "https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV207332?fromdate=2099-01-02"
NOW = datetime(2099, 1, 1, 10, tzinfo=IST)


def batch(provider, *rows, complete=True):
    return dict(source=provider, movie=MOVIE, complete=complete, rows=list(rows))


def bms(hour):
    return dict(movie=MOVIE, venue="prasads", url=widget_url(SITES["prasads"]),
                format="Dynamic HDR", language="English", at=NOW.replace(day=2, hour=hour).isoformat())


def district(hour):
    cards = [dict(cinema="A & B Cinema, Hyderabad", times=[
        dict(clock=f"{hour:02d}:00 PM", format="4D", detail="Laser")])]
    return parse_cards(cards, MOVIE, date(2099, 1, 2), DISTRICT, "తెలుగు")[0]


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.db = database(":memory:")
        self.addCleanup(self.db.close)
        self.sent = []

    def deliver(self, *batches, minutes=0):
        return deliver_snapshot(self.db, batches, self.sent.append, NOW + timedelta(minutes=minutes))

    def test_legacy_history_is_untouched_and_never_delivered(self):
        self.db.execute("INSERT INTO queue(key,day,message) VALUES('old','2099-01-02','Old cinema alert')")
        self.assertEqual(self.deliver(batch("BookMyShow", bms(9)), batch("District", district(2))), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(9)), batch("District", district(2))), 0)
        self.assertEqual(self.db.execute("SELECT sent FROM queue WHERE key='old'").fetchone(), (0,))
        self.assertEqual(self.sent, [])

    def test_cinema_sites_and_non_movie_links_are_rejected(self):
        for venue in SITES.values():
            with self.assertRaises(ValueError):
                self.deliver(batch("BookMyShow", dict(bms(9), url=venue["url"])))
        for link in ("https://www.district.in/movies/seat-layout", "https://district.in.example.com/"):
            self.assertFalse(valid_page(link))

    def test_new_slots_from_both_providers_one_format_digest(self):
        self.deliver(batch("BookMyShow", bms(9)), batch("District", district(2)))
        a = batch("BookMyShow", bms(9), bms(15))
        d = batch("District", district(2), district(3))
        self.assertEqual(self.deliver(a, d), 2)
        self.assertEqual(self.deliver(d, a, minutes=35), 0)
        self.assertEqual(len(self.sent), 1)
        body = self.sent[0]
        self.assertIn("4D · Laser · తెలుగు", body)
        self.assertIn("A &amp; B Cinema", body)
        self.assertIn("Dynamic HDR · English", body)
        self.assertIn(">District</a>", body)
        self.assertIn(">BookMyShow</a>", body)
        self.assertLess(body.index("4D"), body.index("Dynamic HDR"))
        self.assertNotIn("09:00 AM", body)

    def test_late_provider_is_silent_on_first_verified_read(self):
        failed = batch("District", complete=False)
        self.deliver(batch("BookMyShow", bms(9)), failed)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(10)), failed), 1)
        self.assertEqual(self.deliver(batch("District", district(2)), minutes=40), 0)
        self.assertEqual(self.deliver(batch("District", district(3)), minutes=45), 1)

    def test_cooldown_and_retry_only_if_still_present(self):
        self.deliver(batch("BookMyShow", bms(8)))
        self.assertEqual(self.deliver(batch("BookMyShow", bms(10))), 1)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(11), bms(12)), minutes=29), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(11)), minutes=30), 1)
        self.assertNotIn("12:00 PM", self.sent[1])
        fresh = batch("BookMyShow", bms(14))
        with self.assertRaises(TimeoutError):
            deliver_snapshot(self.db, [fresh], lambda _: (_ for _ in ()).throw(TimeoutError()),
                             NOW + timedelta(hours=1))
        self.assertEqual(self.deliver(fresh, minutes=61), 1)

    def test_dependent_provider_failure_does_not_hide_verified_records(self):
        with patch("watch.scan_direct_widgets", return_value=([bms(9)], [])), \
                patch("watch.scan_movie", side_effect=RuntimeError("HTTP 403")):
            a, b = provider_batches(None, [MOVIE], {"District": {MOVIE: DISTRICT}})
        self.assertTrue(a["complete"])
        self.assertFalse(b["complete"])
        self.assertIn("403", b["errors"][0])
        self.assertEqual(b["rows"], [])
