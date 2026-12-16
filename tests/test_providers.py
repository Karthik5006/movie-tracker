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
                event="ET123", session=str(hour), format="Dynamic HDR", language="English", at=NOW.replace(day=2, hour=hour).isoformat())


def district(hour):
    cards = [dict(cinema="A & B Cinema, Hyderabad", times=[
        dict(clock=f"{hour:02d}:00 PM", format="4D", detail="Laser",
             booking_url=f"https://www.district.in/movies/seat-layout/fmt?encsessionid=ab-{hour}&type=MOVIES&contentid=207332")])]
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

    def test_immediate_alerts_and_failed_send_never_create_a_backlog(self):
        self.deliver(batch("BookMyShow", bms(8)))
        self.assertEqual(self.deliver(batch("BookMyShow", bms(10))), 1)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(11), bms(12)), minutes=5), 2)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(11)), minutes=30), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(11), bms(12), bms(13)), minutes=30), 1)
        self.assertIn("01:00 PM", self.sent[2])
        self.assertNotIn("11:00 AM", self.sent[2])
        self.assertNotIn("12:00 PM", self.sent[2])
        fresh = batch("BookMyShow", bms(14))
        with self.assertRaises(TimeoutError):
            deliver_snapshot(self.db, [fresh], lambda _: (_ for _ in ()).throw(TimeoutError()),
                             NOW + timedelta(hours=1))
        self.assertEqual(self.deliver(fresh, minutes=91), 0)
        self.assertEqual(len(self.sent), 3)

    def test_group_times_without_queuing_overflow(self):
        self.deliver(batch("BookMyShow", bms(6)))
        grouped = batch("BookMyShow", bms(7), bms(8), bms(9))
        self.assertEqual(self.deliver(grouped), 3)
        self.assertEqual(self.sent[0].count("Prasads"), 1)
        for hour in (7, 8, 9):
            self.assertIn(f'{hour:02}:00 AM · <a href="https://in.bookmyshow.com/movies/hyd/seat-layout/ET123/PRHN/{hour}/20990102"', self.sent[0])
        self.assertNotIn("iframe", self.sent[0])
        many = [dict(bms(10), at=(NOW + timedelta(days=i)).isoformat()) for i in range(1, 81)]
        bulk = batch("BookMyShow", *many)
        count = self.deliver(bulk, minutes=30)
        self.assertGreater(count, 0)
        self.assertLess(count, len(many))
        self.assertIn("omitted", self.sent[-1])
        self.assertLess(len(self.sent[-1].encode("utf-16-le")), 8192)
        self.assertEqual(self.deliver(bulk, minutes=60), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", *many, bms(15)), minutes=90), 1)

    def test_unlisted_then_reopened_and_relabelled_are_not_new(self):
        self.deliver(batch("BookMyShow", dict(bms(8), availability="SOLD OUT")))
        self.deliver(batch("BookMyShow"), minutes=30)
        self.assertEqual(self.deliver(batch("BookMyShow", dict(bms(8), availability="AVAILABLE",
                                                               format="new spelling")), minutes=60), 0)
        self.assertEqual(self.sent, [])

    def test_gap_and_incomplete_scan_do_not_cause_catch_up(self):
        self.deliver(batch("BookMyShow", bms(8)))
        self.assertEqual(self.deliver(batch("BookMyShow", bms(9), complete=False), minutes=30), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(9), bms(10)), minutes=60), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(10), bms(11)), minutes=90), 1)
        self.assertNotIn("10:00 AM", self.sent[0])

    def test_old_and_out_of_order_snapshots_cannot_publish(self):
        self.deliver(batch("BookMyShow", bms(8)))
        stale = dict(batch("BookMyShow", bms(10)), checked_at=NOW.isoformat())
        self.assertEqual(self.deliver(stale, minutes=31), 0)
        self.deliver(batch("BookMyShow", bms(8)), minutes=32)
        stale["checked_at"] = (NOW + timedelta(minutes=18)).isoformat()
        self.assertEqual(self.deliver(stale, minutes=35), 0)
        self.assertEqual(self.sent, [])

    def test_pre_upgrade_history_is_preserved_and_old_backlog_is_silent(self):
        self.db.execute("CREATE TABLE provider_baseline (source TEXT, movie TEXT)")
        self.db.execute("INSERT INTO provider_baseline VALUES ('BookMyShow', ?)", (MOVIE,))
        backlog = batch("BookMyShow", bms(8), bms(10))
        self.assertEqual(self.deliver(backlog), 0)
        self.assertEqual(self.deliver(backlog, minutes=30), 0)
        self.assertEqual(self.deliver(batch("BookMyShow", bms(10), bms(11)), minutes=60), 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM provider_baseline").fetchone()[0], 1)
        self.assertNotIn("10:00 AM", self.sent[0])

    def test_dependent_provider_failure_does_not_hide_verified_records(self):
        with patch("watch.scan_direct_widgets", return_value=([bms(9)], [])), \
                patch("watch.scan_movie", side_effect=RuntimeError("HTTP 403")):
            a, b = provider_batches(None, [MOVIE], {"District": {MOVIE: DISTRICT}})
        self.assertTrue(a["complete"])
        self.assertFalse(b["complete"])
        self.assertIn("403", b["errors"][0])
        self.assertEqual(b["rows"], [])
