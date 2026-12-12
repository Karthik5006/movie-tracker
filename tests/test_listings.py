import os
import unittest
from datetime import date
from unittest.mock import patch
from urllib.parse import urlsplit

from listings import INDEXES, calendar_day, movie_link, rows_for, scan_source, venue_id
from watch import scan

DUNE = "Dune: Part Three"
AVENGERS = "Avengers: Doomsday"
LINKS = {
    "BookMyShow": "https://in.bookmyshow.com/movies/hyderabad/dune-part-three/ET123456",
    "District": "https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV123456",
}


class ListingTests(unittest.TestCase):
    def test_exact_film_and_city(self):
        for source, url in LINKS.items():
            links = [(url.replace("hyderabad", "mumbai"), DUNE),
                     (url.replace("dune-part-three", "dune-part-two"), "Dune Part Two"),
                     (url.replace("dune-part-three", "avengers-endgame"), "Avengers Endgame")]
            self.assertIsNone(movie_link(links, source, DUNE))
            self.assertIsNone(movie_link(links, source, AVENGERS))
            self.assertEqual(movie_link(links + [(url, "Dune 3")], source, DUNE), url)

    def test_only_requested_venues(self):
        self.assertEqual(venue_id("Allu Cinemas: Kokapet, Hyderabad"), "allu")
        self.assertEqual(venue_id("Prasad's Multiplex, Hyderabad"), "prasads")
        for venue in ("Prasad Theatre, Vijayawada", "Allu Cinemas: Another city", "PVR: Kokapet"):
            self.assertIsNone(venue_id(venue))

    def test_calendar_year_rollover(self):
        today = date(2026, 12, 31)
        for label in ("Fri 01 Jan", "20270101", "Tomorrow", "01 January 2027"):
            self.assertEqual(calendar_day(label, today), date(2027, 1, 1))
        self.assertIsNone(calendar_day("Choose date", today))

    def test_bad_data_is_not_a_negative_result(self):
        for groups in ([], [dict(name="Prasads Multiplex", times=["TBA"])]):
            with self.assertRaises(ValueError):
                rows_for(groups, DUNE, date(2026, 12, 17), LINKS["District"])

    def test_live_check_requires_each_title_on_each_provider(self):
        both = [dict(movie=title, venue="prasads", at="2099-12-17T20:00:00+05:30")
                for title in (DUNE, AVENGERS)]
        for district, expected in [(both, 0), (both[:1], 1), ([], 1)]:
            with patch("watch.scan_source", side_effect=[(both, []), (district, [])]):
                with patch("builtins.print"):
                    rows, status = scan(None, [DUNE, AVENGERS], {}, require_matches=True)
                self.assertEqual(status, expected)
                self.assertEqual(rows, both + district)

    def test_one_site_down_does_not_suppress_matches(self):
        with patch("watch.scan_source", side_effect=[RuntimeError("offline"), (["match"], [])]):
            with patch("builtins.print"):
                self.assertEqual(scan(None, [DUNE], {}), (["match"], 0))
        with patch("watch.scan_source", side_effect=RuntimeError("offline")):
            with patch("builtins.print"):
                self.assertEqual(scan(None, [DUNE], {}), ([], 1))


@unittest.skipUnless(os.getenv("RUN_BROWSER_TESTS") == "true", "Requires Chromium")
class DirectPageTests(unittest.TestCase):
    def test_both_providers_movie_to_date_to_venue(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p, p.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH")) as browser:
            for source, url in LINKS.items():
                with self.subTest(source=source):
                    visited = []
                    def respond(route):
                        address = route.request.url
                        visited.append(address)
                        if address == INDEXES[source]:
                            html = f'<a href="{url}"><img alt="Dune 3"></a>'
                        elif address == url:
                            html = """<title>Dune: Part Three | Hyderabad</title>
                                <button onclick="document.body.innerHTML=document.querySelector('template').innerHTML">Book tickets</button>
                                <template>
                                <button aria-selected="true" id="first">17 Dec 2099</button>
                                <button aria-selected="false" onclick="first.ariaSelected='false';this.ariaSelected='true';
                                    setTimeout(()=>{slot.innerText='10:30 PM'},200)">18 Dec 2099</button>
                                <section><h3>Allu Cinemas: Kokapet</h3><button id="slot">09:15 AM</button></section>
                                <section><h3>PVR: Another cinema</h3><a>06:30 PM</a></section>
                                <section><a href="/cinemas/hyderabad/prasads/PRHN">Prasads Multiplex</a>
                                <div><span>12:00 PM</span></div></section>
                                </template>"""
                        else:
                            return route.abort()
                        route.fulfill(content_type="text/html", body=html)

                    class FixtureBrowser:
                        def new_context(inner, **options):
                            context = browser.new_context(**options)
                            # The scanner installs an asset filter at context level.
                            context.on("page", lambda page: page.route("**/*", respond))
                            return context

                    rows, failures = scan_source(FixtureBrowser(), source, [DUNE], {})
                    self.assertEqual(failures, [])
                    self.assertEqual({(r["venue"], r["at"]) for r in rows}, {
                        ("allu", "2099-12-17T09:15:00+05:30"), ("allu", "2099-12-18T22:30:00+05:30"),
                        ("prasads", "2099-12-17T12:00:00+05:30"), ("prasads", "2099-12-18T12:00:00+05:30")})
                    self.assertEqual({urlsplit(v).hostname for v in visited}, {urlsplit(url).hostname})

    def test_stale_times_are_not_reused_on_next_day(self):
        from playwright.sync_api import sync_playwright
        from listings import read_movie
        with sync_playwright() as p, p.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH")) as browser:
            page = browser.new_page()
            page.set_default_timeout(1500)
            page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""
                <title>Dune 3</title>
                <button aria-selected="true" id="first">17 Dec 2099</button>
                <button onclick="first.ariaSelected='false';this.ariaSelected='true'">18 Dec 2099</button>
                <section><h3>Prasads Multiplex, Hyderabad</h3><button>08:00 PM</button></section>
            """))
            rows, errors = read_movie(page, "District", DUNE, LINKS["District"], date(2099, 12, 17))
            self.assertEqual([r["at"] for r in rows], ["2099-12-17T20:00:00+05:30"])
            self.assertEqual(len(errors), 1)
            self.assertIn("2099-12-18", errors[0])

    def test_blocked_provider_is_not_retried_and_other_provider_can_alert(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p, p.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH")) as browser:
            requests = []
            def respond(route):
                address = route.request.url
                requests.append(address)
                if address == LINKS["BookMyShow"]:
                    return route.fulfill(status=403, body="Access denied")
                route.fulfill(content_type="text/html", body="""
                    <h1>Dune: Part Three</h1><button aria-selected="true">2099-12-18</button>
                    <section><h3>Allu Cinemas: Kokapet</h3><button>04:30 PM</button></section>
                """)

            class FixtureBrowser:
                def new_context(inner, **options):
                    context = browser.new_context(**options)
                    context.on("page", lambda page: page.route("**/*", respond))
                    return context

            with patch("builtins.print") as log:
                rows, status = scan(FixtureBrowser(), [DUNE], {k: {DUNE: v} for k, v in LINKS.items()})
            self.assertEqual(status, 0)
            self.assertIn("HTTP 403", str(log.call_args_list))
            self.assertEqual(requests, list(LINKS.values()))
            self.assertEqual([r["url"] for r in rows], [LINKS["District"]])
