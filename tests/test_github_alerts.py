import unittest
from datetime import datetime, timedelta

from github_alerts import BOT, publish
from listings import IST

NOW = datetime(2026, 12, 16, 10, tzinfo=IST)
BMS = "https://in.bookmyshow.com/movies/hyderabad/dune-part-three/ET123"
DISTRICT = "https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV123"


def show(url=BMS, hour=19, venue="allu"):
    return dict(movie="Dune: Part Three", venue=venue, url=url,
                at=NOW.replace(hour=hour).isoformat())


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.posts = []
        self.now = NOW

    def api(self, path, body=None):
        if body is None:
            if path.startswith("issues?"):
                return self.posts[:1]
            self.assertEqual(path, "issues/7/comments?per_page=100")
            return self.posts[1:]
        self.assertEqual(path, "issues/7/comments" if self.posts else "issues")
        self.posts.append(dict(body, number=7, user={"login": BOT}, created_at=self.now.isoformat(),
                               html_url="https://github.com/owner/repo/issues/7"))
        return self.posts[-1]

    def test_one_digest_and_dedupe_across_sites_and_runs(self):
        listings = [show(), show(DISTRICT), show(hour=21), show(venue="prasads")]
        publish(listings, self.api, self.now)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0]["body"].count("<!-- show:"), 3)
        self.assertIn("BookMyShow", self.posts[0]["body"])
        self.assertIn("District", self.posts[0]["body"])
        self.assertIn("09:00 PM", self.posts[0]["body"])
        self.now += timedelta(hours=1)
        publish(listings[::-1], self.api, self.now)
        self.assertEqual(len(self.posts), 1)

    def test_late_run_cooldown_then_only_new_still_listed_shows(self):
        publish([show()], self.api, self.now)
        self.now += timedelta(minutes=29, seconds=59)
        publish([show(), show(hour=20), show(hour=21)], self.api, self.now)
        self.assertEqual(len(self.posts), 1)
        self.now += timedelta(seconds=1)
        publish([show(DISTRICT), show(hour=20)], self.api, self.now)
        self.assertEqual(len(self.posts), 2)
        self.assertNotIn("title", self.posts[1])
        self.assertIn("08:00 PM", self.posts[1]["body"])
        self.assertNotIn("07:00 PM", self.posts[1]["body"])
        self.assertNotIn("09:00 PM", self.posts[1]["body"])
        publish([show(hour=21)], self.api, self.now)
        self.assertEqual(len(self.posts), 2)

    def test_ambiguous_delivery_does_not_repost(self):
        def interrupted(path, body=None):
            result = self.api(path, body)
            if body:
                raise TimeoutError()
            return result
        with self.assertRaises(TimeoutError):
            publish([show()], interrupted, self.now)
        publish([show()], self.api, self.now + timedelta(hours=1))
        self.assertEqual(len(self.posts), 1)

    def test_history_error_stops_publication(self):
        def broken(path, body=None):
            self.assertIsNone(body)
            raise RuntimeError("No access")
        with self.assertRaises(RuntimeError):
            publish([show()], broken, self.now)

    def test_empty_or_past_does_not_call_github(self):
        publish([show(hour=8)], self.fail, self.now)
        publish([], self.fail, self.now)

    def test_unknown_links_not_published(self):
        for url in ("https://www.district.in.other.example/", "https://in.bookmyshow.com/>@test"):
            with self.assertRaises(ValueError):
                publish([show(url)], self.fail, self.now)

    def test_comment_from_another_user_does_not_block_real_alert(self):
        publish([show()], self.api, self.now)
        self.now += timedelta(minutes=31)
        self.posts.append(dict(self.posts[0], user={"login": "someone"}, created_at=self.now.isoformat()))
        publish([show(hour=20)], self.api, self.now)
        self.assertEqual(len(self.posts), 3)

    def test_api_follows_history_pagination(self):
        from io import BytesIO
        from unittest.mock import patch
        from github_alerts import api
        first, second = BytesIO(b'[{"number": 1}]'), BytesIO(b'[{"number": 2}]')
        first.headers = {"Link": '<page>; rel="next"'}
        second.headers = {}
        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo"}), \
                patch("github_alerts.urlopen", side_effect=[first, second]) as call:
            self.assertEqual(api("issues?per_page=100"), [{"number": 1}, {"number": 2}])
            self.assertTrue(call.call_args.args[0].full_url.endswith("?per_page=100&page=2"))

    def test_same_time_new_format_or_language_is_a_new_show(self):
        original = dict(show(), format="Studio - Wide", language="தமிழ்")
        equivalent = dict(show(DISTRICT), format="STUDIO-wide", language="தமிழ்")
        publish([original, equivalent], self.api, self.now)
        self.assertEqual(self.posts[0]["body"].count("<!-- show:"), 1)
        self.assertIn("Studio - Wide", self.posts[0]["body"])
        self.assertIn("தமிழ்", self.posts[0]["body"])
        self.now += timedelta(minutes=31)
        variants = [dict(original, format="Aperture 9"), dict(original, language="Klingon")]
        publish([original, *variants], self.api, self.now)
        self.assertEqual(self.posts[1]["body"].count("<!-- show:"), 2)
        self.assertIn("Aperture 9", self.posts[1]["body"])
        self.assertIn("Klingon", self.posts[1]["body"])
        publish(variants, self.api, self.now + timedelta(hours=1))
        self.assertEqual(len(self.posts), 2)
