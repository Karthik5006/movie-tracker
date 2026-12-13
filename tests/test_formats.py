import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from listings import screening_key
from watch import write_report
from widget import IST, listing_details, widget_url, SITES


class FormatTests(unittest.TestCase):
    def test_live_title_patterns(self):
        for title, fmt, language in [
            ("Dune: Part Three (HDR By Barco) - English", "HDR By Barco", "English"),
            ("Avengers: Doomsday (MS - Infinity Vision 2D)(Telugu) - Telugu",
             "MS - Infinity Vision 2D", "Telugu"),
            ("Avengers: Doomsday (MS-Infinity Vsn 3D) - English", "MS-Infinity Vsn 3D", "English"),
            ("Dune: Part Three - English", None, "English"),
            ("Dune: Part Three", None, None),
        ]:
            with self.subTest(title=title):
                self.assertEqual(listing_details(title), {"format": fmt, "language": language})

    def test_unseen_formats_and_languages(self):
        self.assertEqual(listing_details("Film (Aurora - XL)(Laser 7)(తెలుగు) – తెలుగు"),
                         {"format": "Aurora - XL · Laser 7", "language": "తెలుగు"})
        self.assertEqual(listing_details("Film (North - Star)"),
                         {"format": "North - Star", "language": None})
        self.assertEqual(listing_details("Film (Fictional 12K) - New Language"),
                         {"format": "Fictional 12K", "language": "New Language"})

    def test_unlabeled_key_preserved(self):
        row = dict(movie="A", at="2099-03-04T11:15:00+05:30", venue="allu")
        self.assertEqual(screening_key(row), ("a", "allu", row["at"]))
        self.assertNotEqual(screening_key(row), screening_key(dict(row, format="Wide")))

    @unittest.skipUnless(os.getenv("RUN_BROWSER_TESTS") == "true", "Requires Chromium")
    def test_generated_report_filters_and_sorts_the_actual_labels(self):
        from playwright.sync_api import sync_playwright
        now = datetime(2099, 3, 4, 9, tzinfo=IST)
        base = dict(movie="Film", at=now.replace(hour=11).isoformat(), venue="allu",
                    url=widget_url(SITES["allu"]))
        rows = [dict(base, format="Custom Widescreen", language="తెలుగు"),
                dict(base, format="Aurora", language="New Language"),
                dict(base, format=None, language="English"),
                dict(base, format="</script><script>window.injected=true</script>", language="English")]
        with tempfile.TemporaryDirectory() as folder, sync_playwright() as p, p.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH")) as browser:
            path = Path(folder) / "schedule.html"
            write_report(path, rows + [rows[0]], now)
            page = browser.new_page()
            page.set_content(path.read_text())
            self.assertFalse(page.evaluate("Boolean(window.injected)"))
            self.assertEqual(page.locator(".time").count(), 4)
            page.select_option("#format", label="Custom Widescreen")
            self.assertEqual(page.locator(".time").count(), 1)
            self.assertIn("తెలుగు", page.locator("article").inner_text())
            page.select_option("#language", label="English")
            self.assertTrue(page.locator("#empty").is_visible())
            page.click("#clear")
            page.select_option("#order", value="language")
            self.assertIn("English", page.locator("article").first.inner_text())
            page.select_option("#format", label="Not listed")
            self.assertEqual(page.locator(".time").count(), 1)
