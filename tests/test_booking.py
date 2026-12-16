import os
import time
import unittest
from datetime import datetime, timedelta

from booking import availability, direct_link, seat_label
from city_watch import pack, unpack
from district import session_details
from seats import read_grid
from telegram_alerts import deliver_snapshot
from watch import database
from widget import IST, SITES, widget_url

NOW = datetime(2099, 12, 16, 11, tzinfo=IST)
MOVIE = "Dune: Part Three"
ROW = dict(movie=MOVIE, venue="allu", url=widget_url(SITES["allu"]), event="ET10", session="7997",
           format="Dolby Cinema 2D", language="English", at="2099-12-16T23:25:00+05:30")
DISTRICT = ("https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV207332"
            "?frmtid=abc&fromdate=2099-12-16")


class BookingTests(unittest.TestCase):
    def test_class_labels_and_unknown(self):
        def status(*labels):
            widgets = [dict(variableData=dict(seatType="Gold", seatAvalibility=s)) for s in labels]
            return availability(dict(customGestureCTA=dict(additionalData=dict(bottomSheetData=dict(widgets=widgets)))))
        self.assertIsNone(status())
        self.assertIsNone(status("SOLD OUT", "unknown"))
        self.assertEqual(status("SOLD OUT", "SOLD OUT"), "SOLD OUT")
        self.assertEqual(status("SOLD OUT", "FILLING FAST", "ALMOST FULL"), "FILLING FAST")

    def test_sold_out_zero_and_unlinked_recorded_without_reopening(self):
        db = database(":memory:")
        self.addCleanup(db.close)
        messages = []

        def scan(minutes, *rows):
            return deliver_snapshot(db, [dict(source="BookMyShow", movie=MOVIE, complete=True, rows=rows)],
                                    messages.append, NOW + timedelta(minutes=minutes))

        scan(0)
        scan(5, dict(ROW, availability="SOLD OUT"))
        scan(10, dict(ROW, availability="AVAILABLE"))
        another = dict(ROW, at="2099-12-16T22:25:00+05:30")
        scan(15, dict(another, available_seats=0))
        scan(20, dict(another, available_seats=200))
        scan(25, dict(ROW, at="2099-12-16T21:25:00+05:30", event="*"))
        self.assertEqual(messages, [])

    def test_check_only_new_seats_and_immediate_delivery(self):
        db = database(":memory:")
        self.addCleanup(db.close)
        messages, checked = [], []

        def check(rows):
            checked.extend(rows)
            rows[0]["available_seats"] = 23 if len(checked) == 1 else 0

        def scan(minutes, *rows):
            return deliver_snapshot(db, [dict(source="BookMyShow", movie=MOVIE, complete=True, rows=rows)],
                                    messages.append, NOW + timedelta(minutes=minutes), inspect_seats=check)

        scan(0)
        scan(5, ROW.copy())
        scan(10, ROW.copy(), dict(ROW, session="7998"))
        self.assertEqual(len(checked), 2)
        self.assertEqual(len(messages), 1)
        self.assertIn("Scan started 16 Dec, 11:05 AM", messages[0])
        self.assertIn("23 available seats shown", messages[0])
        self.assertIn("https://in.bookmyshow.com/movies/hyd/seat-layout/ET10/ALUC/7997/20991216", messages[0])
        self.assertNotIn("iframe", messages[0])

    def test_district_counts_and_links(self):
        slot = dict(encSessionId="1-ab-2", sType=0, seatStatus="Available", avail=60, total=100,
                    areas=[dict(sAvail=20, sTotal=30), dict(sAvail=40, sTotal=70)])
        details = session_details(slot, DISTRICT, "2099-12-16")
        row = dict(ROW, url=DISTRICT, cinema="Allu", **details)
        self.assertIn("60 of 100", seat_label(row))
        self.assertIn("/movies/seat-layout/abc?", direct_link(row))
        self.assertEqual(unpack(pack([row], NOW), [MOVIE], NOW)[0]["rows"], [row])
        for link in (row["booking_url"].replace("district.in", "district.in.example.com"),
                     row["booking_url"].replace("207332", "123"),
                     row["booking_url"].replace("2099-12-16", "2099-12-15")):
            self.assertIsNone(direct_link(dict(row, booking_url=link)))
        self.assertNotIn("available_seats", session_details(dict(slot, avail=61), DISTRICT, "2099-12-16"))

    @unittest.skipUnless(os.getenv("RUN_BROWSER_TESTS") == "true", "Requires Chromium")
    def test_count_grid_across_rows_without_clicking_seats(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p, p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH")) as browser:
            page = browser.new_page()
            page.set_default_timeout(1500)
            page.set_content("""
              <select aria-label="Select number of tickets, required"><option>1</option></select>
              <select aria-label="Select seat category"><option>Gold</option></select>
              <select aria-label="Select row" onchange="grid.setAttribute('aria-label','Seats for Row '+this.value)">
                <option>Gold-A</option><option>Gold-B</option></select>
              <table role="grid" id="grid"><tbody>
              <tr><td>1</td><td>Available</td><td><button onclick="window.clicked=true">Select</button></td></tr>
              <tr><td>2</td><td>Booked</td><td>Booked</td></tr></tbody></table>""")
            self.assertEqual(read_grid(page, time.monotonic()+5), 2)
            self.assertFalse(page.evaluate("Boolean(window.clicked)"))
            page.locator("tr").first.locator("td").nth(1).evaluate("el=>el.textContent='unknown'")
            with self.assertRaises(ValueError):
                read_grid(page, time.monotonic()+5)
