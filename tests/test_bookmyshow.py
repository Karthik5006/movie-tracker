import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from bookmyshow import parse_schedule, valid_schedule
from telegram_alerts import deliver_snapshot
from watch import database, provider_batches
from widget import IST, SITES, widget_url

MOVIE = "Dune: Part Three"
URL = ("https://in.bookmyshow.com/movies/hyderabad/dune-part-three/buytickets/"
       "ET123/20991217?etCodes=*&language=esperanto&refEventCode=ET123")
NOW = datetime(2099, 12, 16, 8, tzinfo=IST)


def card(code, name, session, screen):
    return dict(type="venue-card", additionalData=dict(venueCode=code, venueName=name),
                showtimesSections=[dict(additionalData={"eventCode": "ET456"},
                    text=[dict(components=[dict(text="Esperanto New XL")])],
                    showtimes=[dict(title="06:30 PM", screenAttr=screen, additionalData=dict(
                        sessionId=session, showDateCode="20991217", showDateTime="209912171830"))])])


def listing(*cards):
    return dict(header=dict(title=dict(text=MOVIE)), additionalData=dict(
        language="Esperanto", dateCode="20991217", refEventCode="ET123", eventCode="*"),
        topStickyWidgets=[dict(data=[dict(id=day, cta=dict(type="dateSelector"))
                                     for day in ("20991217", "20991218")])],
        showtimeWidgets=[dict(type="groupList", data=[dict(type="venueGroup", data=cards)])])


def read(data, url=URL, city="HYD"):
    query = dict(isSuccess=True, originalArgs=dict(regionCode=city), data={"data": data})
    state = dict(showtimesFunctionalApi=dict(queries={"list": query}))
    html = "<script>window.__INITIAL_STATE__ = " + json.dumps(state) + ";</script>"
    return parse_schedule(html, url, MOVIE, "Esperanto")


def city(*cards, complete=True):
    rows = read(listing(*cards))[0] if cards else []
    return dict(source="BookMyShow", scope="city", rows=rows, movie=MOVIE, complete=complete)


class BookMyShowTests(unittest.TestCase):
    def setUp(self):
        self.db = database(":memory:")
        self.addCleanup(self.db.close)
        self.sent = []
        self.first = card("NEWA", "A & B, Gachibowli", "100", "Aurora 7")
        self.second = card("NEWB", "Hyderabad Cinema", "100", "Sky Dome")

    def deliver(self, batch, minutes=0):
        return deliver_snapshot(self.db, [batch], self.sent.append, NOW + timedelta(minutes=minutes))

    def test_all_cinemas_and_details_from_page(self):
        rows, days = read(listing(self.first, self.second))
        self.assertEqual(days, {"20991217", "20991218"})
        self.assertEqual([r["venue"] for r in rows], ["bms/NEWA", "bms/NEWB"])
        self.assertEqual(rows[1]["format"], "New XL")
        self.assertEqual(rows[1]["screen"], "Sky Dome")
        self.assertEqual(rows[1]["language"], "Esperanto")
        self.assertEqual(rows[1]["at"], "2099-12-17T18:30:00+05:30")

    def test_single_format_from_selected_filter(self):
        self.first["showtimesSections"][0].pop("text")
        data = listing(self.first)
        with self.assertRaises(ValueError):
            read(data)
        data["additionalData"]["eventCode"] = "ET123"
        data["topStickyWidgets"].append(dict(data=[dict(styleId="format-style", leftText=dict(
            data=[dict(components=[dict(text="Esperanto • Light & Sound")])]))]))
        rows, _ = read(data, URL.replace("etCodes=*", "etCodes=ET123"))
        self.assertEqual(rows[0]["format"], "Light & Sound")

    def test_ignore_unverified_identity_and_incomplete_page(self):
        for wrong in (URL.replace("hyderabad", "mumbai"), URL.replace("buytickets", "seat-layout"),
                      URL.replace("in.bookmyshow.com", "www.example.com")):
            self.assertFalse(valid_schedule(wrong))
        for wrong in (URL.replace("20991217", "20991218"), URL.replace("esperanto", "other")):
            with self.assertRaises(ValueError):
                read(listing(self.first), wrong)
        with self.assertRaises(ValueError):
            read(listing(self.first), city="BOM")
        with self.assertRaises(ValueError):
            read(listing())
        changed = listing(self.first)
        changed["header"]["title"]["text"] = "Dune: Part Two"
        with self.assertRaises(ValueError):
            read(changed)

    def test_one_theatre_adds_a_show_and_another_joins(self):
        self.assertEqual(self.deliver(city(self.first, complete=False)), 0)
        self.assertEqual(self.deliver(city(self.first, self.second)), 0)
        extra = card("NEWA", "A & B, Gachibowli", "101", "Immersive & Laser")
        slot = extra["showtimesSections"][0]["showtimes"][0]
        slot["title"] = "09:15 PM"
        slot["additionalData"]["showDateTime"] = "209912172115"
        same = city(self.first, self.second, extra)
        self.assertEqual(self.deliver(same), 1)
        self.assertEqual(self.deliver(same, 31), 0)
        body, = self.sent
        for value in ("New XL · Esperanto", "A &amp; B", "Immersive &amp; Laser",
                      "09:15 PM", ">BookMyShow</a>"):
            self.assertIn(value, body)
        self.assertIn("/movies/hyd/seat-layout/ET456/NEWA/101/20991217", body)
        self.assertNotIn("06:30 PM", body)
        self.assertNotIn("Hyderabad Cinema", body)
        added = card("NEWC", "Third cinema", "100", "Horizon")
        self.assertEqual(self.deliver(city(self.first, extra, self.second, added), 33), 1)
        self.assertIn("Third cinema", self.sent[-1])

    def test_same_time_different_screen_and_label_correction(self):
        self.deliver(city(self.first))
        simultaneous = card("NEWA", "A & B, Gachibowli", "102", "Sky Dome")
        self.assertEqual(self.deliver(city(self.first, simultaneous)), 1)
        simultaneous["showtimesSections"][0]["showtimes"][0]["screenAttr"] = "SKY DOME XL"
        self.assertEqual(self.deliver(city(simultaneous, self.first), 31), 0)
        self.assertIn("Sky Dome", self.sent[0])

    def test_rotated_id_and_second_provider_are_silent(self):
        self.deliver(city(self.first))
        renamed = card("NEWA", "A & B, Gachibowli", "200", "Laser")
        self.assertEqual(self.deliver(city(renamed), 30), 0)
        row = dict(city(renamed)["rows"][0], cinema="A & B: Gachibowli, Hyderabad",
                   venue="district/a b gachibowli", session=None, format="Other label",
                   url="https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV123")
        district = dict(source="District", movie=MOVIE, complete=True, rows=[])
        self.deliver(district, 30)
        self.assertEqual(self.deliver(dict(district, rows=[row]), 60), 0)
        self.assertEqual(self.sent, [])

    def test_preserve_widget_history_and_do_not_repeat_when_feeds_switch(self):
        def widget(at):
            row = dict(movie=MOVIE, venue="prasads", at=at, event="ET123", session="44", format=None, language="Esperanto",
                       url=widget_url(SITES["prasads"]))
            return dict(source="BookMyShow", movie=MOVIE, complete=True, rows=[row])

        known = card("PRHN", "Prasads Multiplex", "42", "Laser")
        self.deliver(widget("2099-12-17T18:30:00+05:30"))
        self.assertEqual(self.deliver(city(self.first, known)), 0)
        self.assertEqual(self.deliver(widget("2099-12-17T19:30:00+05:30")), 1)
        new = city(known)
        new["rows"][0].update(at="2099-12-17T19:30:00+05:30", session="43")
        self.assertEqual(self.deliver(new, 31), 0)
        new["rows"][0].update(at="2099-12-17T20:30:00+05:30", session="44")
        self.assertEqual(self.deliver(new, 32), 1)
        self.assertEqual(self.deliver(widget("2099-12-17T20:30:00+05:30"), 64), 0)

    def test_fallback_only_when_city_is_unavailable(self):
        pages = {"BookMyShow": {MOVIE: URL}}
        with patch("watch.scan_city", return_value=(city(self.first)["rows"], [])), \
                patch("watch.scan_direct_widgets") as widgets:
            full, district = provider_batches(None, [MOVIE], pages)
            self.assertTrue(full["complete"])
            widgets.assert_not_called()
        with patch("watch.scan_city", side_effect=RuntimeError("HTTP 403")), \
                patch("watch.scan_direct_widgets", return_value=([], [])):
            failed, backup, district = provider_batches(None, [MOVIE], pages)
            self.assertFalse(failed["complete"])
            self.assertIn("403", failed["errors"][0])
            self.assertEqual(backup["scope"], "widgets")
