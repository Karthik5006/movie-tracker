import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import city_watch
from widget import IST

NOW = datetime(2099, 12, 15, 10, tzinfo=IST)
MOVIE = "Dune: Part Three"
URL = ("https://in.bookmyshow.com/movies/hyderabad/dune-part-three/buytickets/"
       "ET123/20991217?etCodes=*&language=esperanto&refEventCode=ET123")
ROW = dict(movie=MOVIE, venue="bms/ABCD", cinema="A & B", at="2099-12-17T19:30:00+05:30",
           url=URL, language="Esperanto", format="A & B", screen="Glow", session="100")


class CollectorTests(unittest.TestCase):
    def test_round_trip_and_receive_report(self):
        rows = [ROW, dict(ROW, session="101", screen=None), dict(ROW, venue="bms/XXXX", cinema="New")]
        payload = city_watch.pack(rows, NOW)
        batches = city_watch.unpack(payload, [MOVIE], NOW)
        self.assertEqual(batches[0]["rows"], rows)
        self.assertEqual(batches[0]["scope"], "city")
        self.assertTrue(batches[0]["complete"])
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, RUNNER_TEMP=folder, CITY_SNAPSHOT=payload), \
                patch("city_watch.datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW
            with patch("builtins.print") as notice:
                city_watch.receive()
            self.assertIn("3 listings at 2 cinemas", str(notice.call_args))
            self.assertEqual(json.loads((Path(folder) / "providers.json").read_text()), batches)
            self.assertIn('Glow', (Path(folder) / 'Hyderabad-showtimes.html').read_text())

    def test_reject_stale_invalid_and_unwatched(self):
        payload = city_watch.pack([ROW], NOW)
        with self.assertRaises(ValueError):
            city_watch.unpack(payload, [MOVIE], NOW + timedelta(minutes=31))
        with self.assertRaises(ValueError):
            city_watch.unpack(payload, [], NOW)
        for invalid in ("", "oops!", payload[:32], city_watch.pack([], NOW)):
            with self.assertRaises(ValueError):
                city_watch.unpack(invalid, [MOVIE], NOW)
        for url in (URL.replace("in.bookmyshow.com", "example.com"),
                    URL.replace("dune-part-three", "dune-part-two"),
                    URL.replace("esperanto", "another"), URL + "&checkout=true"):
            with self.assertRaises(ValueError):
                city_watch.unpack(city_watch.pack([dict(ROW, url=url)], NOW), [MOVIE], NOW)

    def test_manual_inspect_sends_only_data_and_flag_to_workflow(self):
        with patch("city_watch.subprocess.run") as run:
            city_watch.submit([ROW], datetime.now(IST), True)
        cmd, = run.call_args.args
        self.assertEqual(cmd[:4], ["gh", "workflow", "run", "date-watch.yml"])
        args = json.loads(run.call_args.kwargs["input"])
        self.assertEqual(set(args), {"inspect_only", "city_snapshot"})
        self.assertEqual(args["inspect_only"], "true")
